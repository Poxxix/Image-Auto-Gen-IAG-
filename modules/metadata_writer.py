import base64
from io import BytesIO
from pathlib import Path
import threading
import time
from typing import Any, Callable, Dict, List, Optional
from PIL import Image
import requests

from config import (
    AI_ENGINES,
    CDP_PORT,
    DEFAULT_CAPTION_PROMPT,
    DEFAULT_PICASSY_CATEGORIES,
    format_picassy_keyword,
    format_picassy_keyword_prose,
    split_api_keys,
)
from database.db_manager import db
from modules.app_logging import logger
from modules.image_providers.browser_cdp_provider import (
    _collect_metadata_on_open_page,
    _find_or_open_engine_page,
    check_cdp_status,
    get_preferred_online_cdp_port,
)
from modules.metadata_parser import (
    build_batch_metadata_prompt,
    build_metadata_prompt,
    build_picassy_repair_prompt,
    fit_picassy_metadata,
    parse_batch_metadata_json,
    parse_metadata_json,
    validate_picassy_metadata,
)
from modules.reference_sources.image_utils import inspect_image_bytes

_KEY_ROTATION_LOCK = threading.Lock()
_KEY_ROTATION_IDX = 0


def _next_rotated_key(keys: List[str]) -> List[str]:
    """Returns keys ordered starting from a round-robin offset for concurrent safety."""
    global _KEY_ROTATION_IDX
    if not keys:
        return []
    with _KEY_ROTATION_LOCK:
        start = _KEY_ROTATION_IDX % len(keys)
        _KEY_ROTATION_IDX += 1
    return keys[start:] + keys[:start]


def _prepare_vision_thumbnail(
    image_path: str,
    max_edge: int = 512,
    quality: int = 78,
) -> Optional[tuple[str, str]]:
    """
    Encodes a lightweight <=512px JPEG thumbnail in memory (~25-45 KB) for Small Vision Models
    instead of uploading full 2-5 MB PNGs. Returns (mime_type, base64_ascii).
    """
    path_obj = Path(image_path) if image_path else None
    if not path_obj or not path_obj.exists():
        return None
    raw_bytes = path_obj.read_bytes()
    try:
        with Image.open(BytesIO(raw_bytes)) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            buf = BytesIO()
            rgb.save(buf, format="JPEG", quality=quality, optimize=True)
            thumb_bytes = buf.getvalue()
            return "image/jpeg", base64.b64encode(thumb_bytes).decode("ascii")
    except Exception:
        info = inspect_image_bytes(raw_bytes)
        return info["mime_type"], base64.b64encode(raw_bytes).decode("ascii")


def _resolve_gemini_model_candidates(model: str) -> List[str]:
    clean = (model or "gemini-3.1-flash-lite-preview").strip()
    if clean.startswith("models/"):
        clean = clean.split("/", 1)[1]
    if clean in ("gemini-2.0-flash", "gemini-2.0-flash-lite", ""):
        clean = "gemini-3.1-flash-lite-preview"

    candidates = [clean]
    if "3.1-flash-lite" in clean:
        for alt in ("gemini-3.1-flash-lite-preview", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite"):
            if alt not in candidates:
                candidates.append(alt)
    elif "3-flash" in clean:
        for alt in ("gemini-3-flash-preview", "gemini-3.0-flash", "gemini-3.1-flash-lite-preview", "gemini-2.5-flash"):
            if alt not in candidates:
                candidates.append(alt)
    elif "flash" in clean:
        for alt in ("gemini-3.1-flash-lite-preview", "gemini-2.5-flash-lite"):
            if alt not in candidates:
                candidates.append(alt)
    return candidates


def _call_gemini_rest(
    keys: List[str],
    model: str,
    prompt_text: str,
    thumb: Optional[tuple[str, str]] = None,
    temperature: float = 0.85,
) -> Optional[str]:
    model_candidates = _resolve_gemini_model_candidates(model)
    parts: List[Dict[str, Any]] = []
    if thumb:
        parts.append({"inline_data": {"mime_type": thumb[0], "data": thumb[1]}})
    parts.append({"text": prompt_text})

    for key in _next_rotated_key(keys):
        for cand_model in model_candidates:
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{cand_model}:generateContent?key={key}"
            )
            supports_thinking_cfg = any(
                ver in cand_model for ver in ("gemini-2.5", "gemini-3")
            )
            gen_cfg_variants: List[Dict[str, Any]] = []
            if supports_thinking_cfg:
                gen_cfg_variants.append(
                    {
                        "temperature": temperature,
                        "responseMimeType": "application/json",
                        "thinkingConfig": {"thinkingBudget": 0},
                    }
                )
            gen_cfg_variants.append(
                {
                    "temperature": temperature,
                    "responseMimeType": "application/json",
                }
            )

            next_key = False
            for gen_cfg in gen_cfg_variants:
                try:
                    resp = requests.post(
                        url,
                        json={
                            "contents": [{"parts": parts}],
                            "generationConfig": gen_cfg,
                        },
                        timeout=26,
                    )
                    if resp.status_code in (401, 403, 429):
                        next_key = True
                        break
                    if resp.status_code == 404:
                        # Model slug not available (e.g. preview -> stable transition); try next candidate
                        break
                    if resp.status_code == 400 and "thinkingConfig" in gen_cfg:
                        # Retry once without thinkingConfig
                        continue
                    if resp.status_code != 200:
                        break
                    data = resp.json()
                    candidates = data.get("candidates") or []
                    if not candidates:
                        break
                    out_parts = ((candidates[0].get("content") or {}).get("parts")) or []
                    text = "\n".join(
                        str(p.get("text") or "")
                        for p in out_parts
                        if not p.get("thought")
                    ).strip()
                    if text:
                        return text
                except Exception:
                    break
            if next_key:
                break
    return None


def _call_openai_compat_rest(
    *,
    base_url: str,
    keys: List[str],
    model: str,
    prompt_text: str,
    thumb: Optional[tuple[str, str]] = None,
) -> Optional[str]:
    clean_base = (base_url or "https://api.openai.com/v1").strip().rstrip("/")
    url = (
        clean_base
        if clean_base.endswith("/chat/completions")
        else f"{clean_base}/chat/completions"
    )
    content: List[Dict[str, Any]] = []
    if thumb:
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:{thumb[0]};base64,{thumb[1]}"},
            }
        )
    content.append({"type": "text", "text": prompt_text})

    auth_candidates = _next_rotated_key(keys) if keys else [""]
    for key in auth_candidates:
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        try:
            resp = requests.post(
                url,
                headers=headers,
                json={
                    "model": (model or "gpt-4o-mini").strip(),
                    "messages": [{"role": "user", "content": content}],
                    "temperature": 0.4,
                },
                timeout=24,
            )
            if resp.status_code in (401, 403, 429):
                continue
            if resp.status_code != 200:
                continue
            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                continue
            text = str((choices[0].get("message") or {}).get("content") or "").strip()
            if text:
                return text
        except Exception:
            continue
    return None


def _invoke_small_metadata_model(
    *,
    settings: Dict[str, Any],
    prompt_text: str,
    image_path: str = "",
    use_vision: bool = True,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Optional[str]:
    """
    Unified Small Metadata Model Router (Option 1A):
    Supports Google Gemini (Flash/Flash-Lite + multi-key rotation), OpenAI Mini/Nano,
    and OpenAI-Compatible endpoints (OpenRouter, Groq, Ollama, LM Studio).
    """
    provider = str(settings.get("metadata_provider") or "auto").strip().lower()
    if provider in ("template", "browser_cdp"):
        return None

    meta_model = str(settings.get("metadata_model") or "").strip()
    meta_base_url = str(settings.get("metadata_api_base_url") or "").strip()
    meta_keys = split_api_keys(settings.get("metadata_api_key"))
    gemini_keys = split_api_keys(settings.get("gemini_api_key"))
    openai_keys = split_api_keys(settings.get("openai_api_key"))

    thumb = (
        _prepare_vision_thumbnail(image_path, max_edge=512, quality=78)
        if use_vision and image_path
        else None
    )

    if provider == "openai_compatible" or (provider == "auto" and meta_base_url):
        if meta_base_url or meta_keys:
            if log_fn:
                log_fn(f"Metadata AI (OpenAI-compat · {meta_model or 'custom'})...")
            return _call_openai_compat_rest(
                base_url=meta_base_url or "https://api.openai.com/v1",
                keys=meta_keys or openai_keys,
                model=meta_model or "gpt-4o-mini",
                prompt_text=prompt_text,
                thumb=thumb,
            )
        return None

    if provider == "gemini" or (provider == "auto" and (meta_keys or gemini_keys)):
        all_g_keys = meta_keys or gemini_keys
        if provider == "auto" and meta_keys and meta_keys[0].startswith("sk-"):
            # User pasted an OpenAI-style sk- key into metadata_api_key under auto mode
            pass
        elif all_g_keys:
            g_model = meta_model or "gemini-3.1-flash-lite-preview"
            if g_model.startswith("gpt-"):
                g_model = "gemini-3.1-flash-lite-preview"
            if log_fn:
                log_fn(f"Metadata AI (Gemini · {g_model})...")
            return _call_gemini_rest(
                keys=all_g_keys,
                model=g_model,
                prompt_text=prompt_text,
                thumb=thumb,
            )

    if provider == "openai" or (provider == "auto" and (openai_keys or (meta_keys and meta_keys[0].startswith("sk-")))):
        all_o_keys = (meta_keys if meta_keys and meta_keys[0].startswith("sk-") else []) or openai_keys
        if all_o_keys:
            o_model = meta_model if (meta_model and not meta_model.startswith("gemini")) else "gpt-4o-mini"
            if log_fn:
                log_fn(f"Metadata AI (OpenAI · {o_model})...")
            return _call_openai_compat_rest(
                base_url="https://api.openai.com/v1",
                keys=all_o_keys,
                model=o_model,
                prompt_text=prompt_text,
                thumb=thumb,
            )

    return None


def _generate_via_cdp_turn(
    engine: str,
    theme: str,
    prompt_final: str,
    metadata_language: str,
    index_num: int,
    caption_prompt: str = "",
    timeout_sec: float = 12.0,
    should_abort: Optional[Callable[[], bool]] = None,
    heartbeat_fn: Optional[Callable[[], None]] = None,
    cdp_port: Optional[int] = None,
    primary_tag: str = "",
    category: str = "",
    available_categories: Optional[List[str]] = None,
) -> Optional[Dict[str, str]]:
    from playwright.sync_api import sync_playwright

    target_port = int(cdp_port or get_preferred_online_cdp_port() or CDP_PORT)
    if not check_cdp_status(cdp_port=target_port).get("connected"):
        return None
    if heartbeat_fn:
        heartbeat_fn()

    endpoint = f"http://127.0.0.1:{target_port}"
    with sync_playwright() as p:
        if heartbeat_fn:
            heartbeat_fn()
        browser = p.chromium.connect_over_cdp(endpoint, timeout=8000)
        if heartbeat_fn:
            heartbeat_fn()
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = _find_or_open_engine_page(context, engine)
        try:
            page.set_default_timeout(10000)
        except Exception:
            pass
        return _collect_metadata_on_open_page(
            page,
            theme=theme,
            prompt_final=prompt_final,
            metadata_language=metadata_language,
            index_num=index_num,
            caption_prompt=caption_prompt,
            primary_tag=primary_tag,
            category=category,
            available_categories=available_categories,
            include_visual_context=False,
            timeout_sec=timeout_sec,
            should_abort=should_abort,
            heartbeat_fn=heartbeat_fn,
        )


def _run_batch_text_via_cdp_turn(
    engine: str,
    batch_prompt: str,
    timeout_sec: float = 45.0,
    should_abort: Optional[Callable[[], bool]] = None,
    heartbeat_fn: Optional[Callable[[], None]] = None,
    cdp_port: Optional[int] = None,
) -> str:
    """
    Runs a single fresh-chat CDP text prompt turn on `engine` (muse/chatgpt/gemini)
    and returns the raw assistant text response once streaming finishes or stabilizes.
    """
    from playwright.sync_api import sync_playwright
    from modules.image_providers.browser_cdp_provider import (
        _clear_composer_attachments,
        _ensure_authenticated,
        _inspect_generation_dom,
        _send_chat_message,
        _start_fresh_chat,
    )

    target_port = int(cdp_port or get_preferred_online_cdp_port() or CDP_PORT)
    if not check_cdp_status(cdp_port=target_port).get("connected"):
        return ""
    if heartbeat_fn:
        heartbeat_fn()

    endpoint = f"http://127.0.0.1:{target_port}"
    with sync_playwright() as p:
        if heartbeat_fn:
            heartbeat_fn()
        browser = p.chromium.connect_over_cdp(endpoint, timeout=8000)
        if heartbeat_fn:
            heartbeat_fn()
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = _find_or_open_engine_page(context, engine)
        try:
            page.set_default_timeout(12000)
        except Exception:
            pass
        page = _ensure_authenticated(
            page,
            engine,
            cdp_port=target_port,
            context=context,
            heartbeat_fn=heartbeat_fn,
        )
        page = _start_fresh_chat(page, engine, lambda _m: None, heartbeat_fn=heartbeat_fn)
        _clear_composer_attachments(page)
        before = _inspect_generation_dom(page)
        prev_count = int(before.get("assistantCount") or 0)
        prev_text = str(before.get("latestText") or "").strip()

        _send_chat_message(page, batch_prompt)
        if heartbeat_fn:
            heartbeat_fn()

        start = time.time()
        saw_new_turn = False
        last_seen_text = ""
        stable_ticks = 0
        while time.time() - start < timeout_sec:
            if should_abort and should_abort():
                return ""
            time.sleep(0.5)
            if heartbeat_fn:
                heartbeat_fn()
            state = _inspect_generation_dom(page)
            if state.get("domError"):
                return ""
            streaming = bool(state.get("streaming"))
            curr_count = int(state.get("assistantCount") or 0)
            latest_text = str(state.get("latestText") or "").strip()
            if curr_count > prev_count or (latest_text and latest_text != prev_text):
                saw_new_turn = True
            if saw_new_turn and latest_text and latest_text != prev_text:
                if latest_text == last_seen_text:
                    stable_ticks += 1
                else:
                    last_seen_text = latest_text
                    stable_ticks = 0
                if (not streaming or stable_ticks >= 2) and ("{" in latest_text or "[" in latest_text):
                    return latest_text
    return ""


def _generate_batch_via_cdp_turn(
    engine: str,
    batch_prompt: str,
    timeout_sec: float = 35.0,
    should_abort: Optional[Callable[[], bool]] = None,
    heartbeat_fn: Optional[Callable[[], None]] = None,
    cdp_port: Optional[int] = None,
) -> Dict[int, Dict[str, str]]:
    raw_text = _run_batch_text_via_cdp_turn(
        engine=engine,
        batch_prompt=batch_prompt,
        timeout_sec=timeout_sec,
        should_abort=should_abort,
        heartbeat_fn=heartbeat_fn,
        cdp_port=cdp_port,
    )
    return parse_batch_metadata_json(raw_text) if raw_text else {}


# Diverse grammatical synthesis templates complying strictly with Picassy Title (<=60, starts with keyword),
# Description (<=160, Sentence case, varied openings & keyword positions), and Alt Text (100..125 literal visual).
_EN_TITLE_SUFFIXES = [
    "with Crisp Texture Detail",
    "in Balanced Natural Daylight",
    "Styled for Effortless Appeal",
    "with Refined Line and Form",
    "Captured from a Clean Angle",
    "with Subtle Tonal Contrast",
    "Featuring Clean Proportions",
    "in Soft Window Illumination",
    "with Authentic Craft Detail",
    "Arranged with Calm Balance",
    "Highlighting Rich Materiality",
    "in Everyday Candid Framing",
    "with Smooth Shadow Depth",
    "Focused on Clean Contours",
    "Set Against a Quiet Backdrop",
    "with Tactile Surface Finish",
    "Framed with Breathing Space",
    "in Warm Directional Light",
]

_EN_DESC_TEMPLATES = [
    "Soft {lighting} brings out tactile detail across this {kw} study set against {atmos}.",
    "Clean proportions define {kw}, captured via {angle} with natural tonal balance.",
    "Subtle surface texture and {comp} give this {kw} inspiration an unforced, authentic feel.",
    "Set within {atmos}, {kw} stands out with crisp edges and gentle shadow depth.",
    "Natural {lighting} pairs with {comp} to highlight every contour of {kw}.",
    "Crafted for everyday inspiration, {kw} combines {detail} with calm visual clarity.",
    "From {angle}, {kw} reveals fine material character against {atmos}.",
    "Balanced negative space and {lighting} keep the focus squarely on {kw}.",
    "Tactile detail meets {comp} in a fresh {kw} look grounded by {atmos}.",
    "Gentle highlights trace {kw}, pairing {detail} with clean framing.",
    "Anchored by {atmos}, this {kw} variation emphasizes {comp} and true-to-life tone.",
    "Crisp linework and {lighting} lend {kw} a quiet, wearable visual presence.",
    "Viewed through {angle}, {kw} balances {detail} with understated warmth.",
    "Uncluttered {atmos} lets {kw} take center stage under {lighting}.",
    "Organic rhythm and {comp} shape this {kw} concept with crisp detail.",
    "Warmth from {lighting} softens {atmos} while keeping {kw} sharp and clear.",
    "Fine artisanal nuance defines {kw}, framed in {comp} without visual clutter.",
    "Everyday poise and {detail} come together naturally in this {kw} frame.",
]

_EN_ALT_TEMPLATES = [
    "Close-up of {kw} seen from {angle}, lit by {lighting} against {atmos} with crisp surface texture.",
    "Detailed frame showing {kw} arranged in {comp} under {lighting}, set cleanly within {atmos}.",
    "Natural view of {kw} featuring {detail}, illuminated by {lighting} across {atmos}.",
    "Clear photograph of {kw} captured from {angle}, highlighting {comp} and gentle shadows in {atmos}.",
    "Focused composition of {kw} resting against {atmos}, where {lighting} reveals fine material detail.",
    "Balanced shot of {kw} styled with {detail}, framed via {angle} in {atmos}.",
    "Visual study of {kw} in {comp}, pairing {lighting} with calm tonal separation across {atmos}.",
    "Direct perspective on {kw} under {lighting}, showing {detail} and clean edges against {atmos}.",
    "Mid-shot of {kw} positioned in {comp} within {atmos}, lit evenly by {lighting}.",
    "Crisp depiction of {kw} from {angle}, combining {detail} with natural depth across {atmos}.",
    "Uncluttered view of {kw} bathed in {lighting}, emphasizing {comp} against {atmos}.",
    "Tactile close view of {kw} with {detail}, captured naturally under {lighting} in {atmos}.",
]

_VI_TITLE_SUFFIXES = [
    "với chi tiết bề mặt sắc nét",
    "dưới ánh sáng tự nhiên dịu nhẹ",
    "trong bố cục cân đối hài hòa",
    "tôn đường nét thủ công tinh tế",
    "với phom dáng gọn gàng hiện đại",
    "nổi bật trên nền tối giản",
    "cùng sắc độ trầm ấm tự nhiên",
    "ở góc chụp cận cảnh chân thực",
    "kết hợp chất liệu giàu chiều sâu",
    "mang phong cách đời thường cuốn hút",
    "với khoảng thở thị giác thoáng đãng",
    "tạo điểm nhấn thanh lịch rõ nét",
]

_VI_DESC_TEMPLATES = [
    "Ánh sáng từ {lighting} làm nổi bật từng đường nét của {kw} giữa không gian {atmos}.",
    "Phom dáng {kw} trở nên rõ nét qua {angle}, giữ trọn chất liệu chân thực và hài hòa.",
    "Sự kết hợp giữa {comp} và {detail} mang đến gợi ý {kw} tự nhiên, dễ ứng dụng.",
    "Đặt trên nền {atmos}, {kw} thu hút ánh nhìn nhờ chi tiết gọn sạch và độ tương phản êm dịu.",
    "Từng chi tiết {detail} giúp mẫu {kw} thêm chiều sâu dưới {lighting}.",
    "Góc nhìn {angle} tôn lên cấu trúc {kw} thanh thoát mà không hề rối mắt.",
    "Không gian {atmos} tối giản nhường trọn tâm điểm cho {kw} tỏa sáng tự nhiên.",
    "Nhịp điệu thị giác từ {comp} mang lại diện mạo mới mẻ cho ý tưởng {kw} này.",
]

_VI_ALT_TEMPLATES = [
    "Hình ảnh cận cảnh {kw} nhìn từ {angle}, được chiếu sáng bởi {lighting} trên nền {atmos} rõ nét.",
    "Khung hình thể hiện {kw} sắp đặt theo {comp} dưới {lighting}, nổi bật chi tiết trong {atmos}.",
    "Góc chụp tự nhiên ghi lại {kw} cùng {detail}, ánh sáng {lighting} làm rõ bề mặt giữa {atmos}.",
    "Bức ảnh mô tả rõ {kw} từ {angle}, kết hợp {comp} và độ chuyển sáng tối hài hòa nơi {atmos}.",
    " Khung cảnh {kw} đặt trên nền {atmos}, nơi {lighting} tôn lên chất liệu và đường nét chân thực.",
    " Góc nhìn trực diện vào {kw} với {detail}, được cân bằng nhẹ nhàng dưới {lighting} tại {atmos}.",
]


def _clean_axis_phrase(raw_axis: str, fallback: str = "balanced natural framing") -> str:
    import re as _re

    s_ax = _re.sub(r"\([^)]*\)", " ", str(raw_axis or "")).strip()
    # Replace adjective-list commas ("Warm, rustic workshop") with spaces instead of chopping at comma 1!
    s_ax = s_ax.split(";")[0].split("—")[0].split(" - ")[0]
    s_ax = _re.sub(r",\s*(?:while|where|with|never|avoiding|ensuring)\b.*$", "", s_ax, flags=_re.IGNORECASE)
    s_ax = s_ax.replace(",", " ")
    s_ax = _re.sub(
        r"^(?:shoot\s+from\s+|capture\s+from\s+|captured\s+from\s+|frame\s+|let\s+|show\s+|create\s+|use\s+|invent\s+|replace\s+|preserve\s+|maintain\s+)",
        "",
        s_ax,
        flags=_re.IGNORECASE,
    )
    s_ax = " ".join(s_ax.split()).strip(" .,:;-").lower()
    if not s_ax:
        return fallback
    words = s_ax.split()
    if len(words) > 7:
        words = words[:7]
    dangling = {
        "a", "an", "the", "and", "or", "with", "in", "on", "of", "to", "for",
        "from", "by", "at", "into", "against", "under", "across", "warm",
        "soft", "clean", "dark", "subtle", "completely", "fresh", "new",
    }
    while len(words) > 2 and words[-1] in dangling:
        words.pop()
    if len(words) == 1 and words[0] in dangling:
        return fallback
    return " ".join(words) or fallback


def _synthesize_structured_metadata(
    theme: str,
    prompt_final: str,
    variation_axes: Dict[str, Any],
    fixed_elements: Dict[str, Any],
    metadata_language: str,
    index_num: int,
    image_path: str,
    caption_prompt: str = "",
    known_width: int = 0,
    known_height: int = 0,
    primary_tag: str = "",
    category: str = "",
    available_categories: Optional[List[str]] = None,
) -> Dict[str, str]:
    """
    Zero-token grammatical metadata synthesizer conforming to Picassy's SEO rules
    with 18+ distinct sentence skeletons when no external Small Model API key is configured.
    """
    del prompt_final, fixed_elements, caption_prompt
    path_obj = Path(image_path) if image_path else None
    if not image_path or (known_width <= 0 and known_height <= 0 and (not path_obj or not path_obj.exists())):
        raise FileNotFoundError(f"Generated image file not found at {image_path}")

    if (known_width <= 0 or known_height <= 0) and path_obj and path_obj.exists():
        inspect_image_bytes(path_obj.read_bytes())

    raw_kw = (primary_tag or theme or "Artwork").strip()
    kw = format_picassy_keyword(raw_kw) or raw_kw
    kw_prose = format_picassy_keyword_prose(raw_kw) or kw.lower()

    angle_short = _clean_axis_phrase(
        str(variation_axes.get("camera_angle") or ""), "a clear eye-level angle"
    )
    lighting_short = _clean_axis_phrase(
        str(variation_axes.get("lighting") or ""), "soft natural daylight"
    )
    comp_short = _clean_axis_phrase(
        str(variation_axes.get("composition") or ""), "balanced focal framing"
    )
    atmos_short = _clean_axis_phrase(
        str(variation_axes.get("atmosphere") or ""), "an uncluttered neutral backdrop"
    )
    detail_short = _clean_axis_phrase(
        str(variation_axes.get("custom_axis") or ""), "refined surface detail"
    )

    lang = (metadata_language or "English").strip().lower()
    idx_zero = max(0, int(index_num) - 1)
    # Prime-stepped offsets so title, description, and alt_text never cycle in lockstep
    t_idx = (idx_zero * 5 + 1) % len(_EN_TITLE_SUFFIXES)
    d_idx = (idx_zero * 7 + 3) % len(_EN_DESC_TEMPLATES)
    a_idx = (idx_zero * 5 + 2) % len(_EN_ALT_TEMPLATES)

    if lang in ("vietnamese", "tiếng việt", "vi"):
        title_raw = f"{kw} {_VI_TITLE_SUFFIXES[idx_zero % len(_VI_TITLE_SUFFIXES)]}"
        desc_raw = _VI_DESC_TEMPLATES[(idx_zero * 3 + 1) % len(_VI_DESC_TEMPLATES)].format(
            kw=kw_prose,
            angle=angle_short,
            lighting=lighting_short,
            comp=comp_short,
            atmos=atmos_short,
            detail=detail_short,
        ).strip()
        alt_raw = _VI_ALT_TEMPLATES[(idx_zero * 5 + 2) % len(_VI_ALT_TEMPLATES)].format(
            kw=kw_prose,
            angle=angle_short,
            lighting=lighting_short,
            comp=comp_short,
            atmos=atmos_short,
            detail=detail_short,
        ).strip()
    else:
        title_raw = f"{kw} {_EN_TITLE_SUFFIXES[t_idx]}"
        desc_raw = _EN_DESC_TEMPLATES[d_idx].format(
            kw=kw_prose,
            angle=angle_short,
            lighting=lighting_short,
            comp=comp_short,
            atmos=atmos_short,
            detail=detail_short,
        ).strip()
        alt_raw = _EN_ALT_TEMPLATES[a_idx].format(
            kw=kw_prose,
            angle=angle_short,
            lighting=lighting_short,
            comp=comp_short,
            atmos=atmos_short,
            detail=detail_short,
        ).strip()

    return fit_picassy_metadata(
        {"title": title_raw, "description": desc_raw, "alt_text": alt_raw},
        primary_tag=kw,
        theme=theme,
        metadata_language=metadata_language,
        visual_hints={
            "camera_angle": angle_short,
            "lighting": lighting_short,
            "composition": comp_short,
            "atmosphere": atmos_short,
        },
        category=category,
        available_categories=available_categories,
    )


def _extract_recent_sibling_examples(
    job: Dict[str, Any],
    exclude_gen_id: Optional[int] = None,
    limit: int = 8,
) -> List[Dict[str, str]]:
    examples: List[Dict[str, str]] = []
    for g in job.get("generations") or []:
        if exclude_gen_id is not None and g.get("id") == exclude_gen_id:
            continue
        t = str(g.get("title") or "").strip()
        d = str(g.get("description") or "").strip()
        a = str(g.get("alt_text") or "").strip()
        if t and d:
            examples.append({"title": t, "description": d, "alt_text": a})
    return examples[-limit:]


def write_generation_metadata(
    job: Dict[str, Any],
    generation: Dict[str, Any],
    use_browser_turn: Optional[bool] = None,
    log_fn: Optional[Callable[[str], None]] = None,
    should_abort: Optional[Callable[[], bool]] = None,
    inline_meta: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """
    Generates Picassy SEO metadata (`title`, `description`, `alt_text`, `category`)
    prioritizing Gemini 3.1 Flash-Lite / Small Model API with sliding anti-repetition memory,
    optional self-correction for strict char bounds, and diverse grammatical synthesis fallback.
    """
    theme = job["theme"]
    raw_pt = (job.get("primary_tag") or theme).strip()
    primary_tag = format_picassy_keyword(raw_pt) or raw_pt
    category = (job.get("category") or "").strip()
    metadata_language = job.get("metadata_language") or "English"
    caption_prompt = job.get("caption_prompt") or DEFAULT_CAPTION_PROMPT
    prompt_final = generation.get("prompt_final") or ""
    index_num = int(generation.get("index_num") or 1)
    image_path = str(generation.get("image_path") or "")
    variation_axes = generation.get("variation_axes") or {}
    fixed_elements = generation.get("fixed_elements") or job.get("fixed_elements") or {}

    settings = db.get_settings(include_secrets=True)
    available_categories = settings.get("picassy_categories") or list(DEFAULT_PICASSY_CATEGORIES)
    visual_hints = {
        "camera_angle": _clean_axis_phrase(str(variation_axes.get("camera_angle") or ""), "clear framing"),
        "lighting": _clean_axis_phrase(str(variation_axes.get("lighting") or ""), "soft natural light"),
        "composition": _clean_axis_phrase(str(variation_axes.get("composition") or ""), "balanced layout"),
        "atmosphere": _clean_axis_phrase(str(variation_axes.get("atmosphere") or ""), "calm backdrop"),
    }

    if isinstance(inline_meta, dict) and inline_meta.get("title"):
        return fit_picassy_metadata(
            inline_meta,
            primary_tag=primary_tag,
            theme=theme,
            metadata_language=metadata_language,
            visual_hints=visual_hints,
            category=category,
            available_categories=available_categories,
        )

    provider_pref = str(settings.get("metadata_provider") or "auto").strip().lower()
    use_ai_flag = bool(job.get("use_ai_caption_prompt", True))
    use_vision = str(settings.get("metadata_vision_mode") or "thumbnail_512") != "text_only"

    # Option 1A: Try Gemini 3.1 Flash-Lite / Small Model API first with sliding anti-repeat memory
    if use_ai_flag and provider_pref not in ("template", "browser_cdp"):
        recent_examples = _extract_recent_sibling_examples(
            job, exclude_gen_id=generation.get("id"), limit=8
        )
        prompt_text = build_metadata_prompt(
            theme=theme,
            prompt_final=prompt_final,
            metadata_language=metadata_language,
            index_num=index_num,
            caption_prompt=caption_prompt,
            primary_tag=primary_tag,
            category=category,
            available_categories=None if category else available_categories,
            include_visual_context=True,
            recent_examples=recent_examples,
        )
        raw_reply = _invoke_small_metadata_model(
            settings=settings,
            prompt_text=prompt_text,
            image_path=image_path,
            use_vision=use_vision,
            log_fn=log_fn,
        )
        parsed = parse_metadata_json(raw_reply or "", theme=theme)
        if parsed:
            issues = validate_picassy_metadata(parsed, primary_tag)
            if issues:
                repair_prompt = build_picassy_repair_prompt(
                    primary_tag=primary_tag,
                    metadata_language=metadata_language,
                    title=parsed.get("title") or "",
                    description=parsed.get("description") or "",
                    alt_text=parsed.get("alt_text") or "",
                    issues=issues,
                )
                repair_reply = _invoke_small_metadata_model(
                    settings=settings,
                    prompt_text=repair_prompt,
                    image_path="",
                    use_vision=False,
                    log_fn=None,
                )
                repaired = parse_metadata_json(repair_reply or "", theme=theme)
                if repaired:
                    parsed = repaired

            return fit_picassy_metadata(
                parsed,
                primary_tag=primary_tag,
                theme=theme,
                metadata_language=metadata_language,
                visual_hints=visual_hints,
                category=category,
                available_categories=available_categories,
            )

    # Browser CDP turn #2 ONLY runs when explicitly requested by operator or `metadata_provider == "browser_cdp"`
    should_cdp = bool(use_browser_turn) if use_browser_turn is not None else (
        use_ai_flag and provider_pref == "browser_cdp"
    )
    if should_cdp:
        model_id = generation.get("model") or job.get("model") or "chrome-cdp/gemini"
        engine = model_id.split("/")[-1] if "/" in model_id else "gemini"
        if engine in AI_ENGINES:
            try:
                from modules.image_providers.cdp_worker import run_cdp_metadata_turn_isolated

                slot_id = int(job.get("active_cdp_slot") or job.get("preferred_cdp_slot") or 0)
                cdp_port = get_preferred_online_cdp_port(preferred_slot=slot_id)
                if cdp_port:
                    if log_fn:
                        log_fn(f"Sending caption prompt (#{index_num:03d}) to {engine.capitalize()} browser (:{cdp_port})...")
                    res = run_cdp_metadata_turn_isolated(
                        engine=engine,
                        theme=theme,
                        prompt_final=prompt_final,
                        metadata_language=metadata_language,
                        index_num=index_num,
                        caption_prompt=caption_prompt,
                        primary_tag=primary_tag,
                        category=category,
                        available_categories=None if category else available_categories,
                        cdp_port=cdp_port,
                        should_abort=should_abort,
                    )
                    if res:
                        return fit_picassy_metadata(
                            res,
                            primary_tag=primary_tag,
                            theme=theme,
                            metadata_language=metadata_language,
                            visual_hints=visual_hints,
                            category=category,
                            available_categories=available_categories,
                        )
            except Exception as exc:
                logger.warning("CDP metadata turn fallback: %s", exc)

    return _synthesize_structured_metadata(
        theme=theme,
        prompt_final=prompt_final,
        variation_axes=variation_axes,
        fixed_elements=fixed_elements,
        metadata_language=metadata_language,
        index_num=index_num,
        image_path=image_path,
        caption_prompt=caption_prompt,
        known_width=int(generation.get("width") or 0),
        known_height=int(generation.get("height") or 0),
        primary_tag=primary_tag,
        category=category,
        available_categories=available_categories,
    )


def write_batch_job_metadata(
    job: Dict[str, Any],
    generations: List[Dict[str, Any]],
    log_fn: Optional[Callable[[str], None]] = None,
) -> Dict[int, Dict[str, str]]:
    """
    Rewrites Picassy SEO metadata across an entire set in multi-row chunks (up to 16 shots
    per single Gemini 3.1 Flash-Lite call) so every row in `pin-import.csv` gets a distinct
    sentence opening, verb, and title suffix at near-zero token cost.
    """
    if not generations:
        return {}
    settings = db.get_settings(include_secrets=True)
    provider_pref = str(settings.get("metadata_provider") or "auto").strip().lower()
    if provider_pref == "template":
        return {}

    theme = job["theme"]
    raw_pt = (job.get("primary_tag") or theme).strip()
    primary_tag = format_picassy_keyword(raw_pt) or raw_pt
    category = (job.get("category") or "").strip()
    metadata_language = job.get("metadata_language") or "English"
    caption_prompt = job.get("caption_prompt") or DEFAULT_CAPTION_PROMPT
    available_categories = settings.get("picassy_categories") or list(DEFAULT_PICASSY_CATEGORIES)
    job_model_low = str(job.get("model") or "").lower()
    cdp_engine = job_model_low.split("/")[-1] if "/" in job_model_low else "muse"
    if cdp_engine not in AI_ENGINES:
        cdp_engine = "muse"

    results: Dict[int, Dict[str, str]] = {}
    chunk_size = 16
    for start in range(0, len(generations), chunk_size):
        chunk = generations[start : start + chunk_size]
        batch_prompt = build_batch_metadata_prompt(
            theme=theme,
            primary_tag=primary_tag,
            category=category,
            metadata_language=metadata_language,
            caption_prompt=caption_prompt,
            items=chunk,
        )
        raw_reply = (
            None
            if provider_pref == "browser_cdp"
            else _invoke_small_metadata_model(
                settings=settings,
                prompt_text=batch_prompt,
                image_path="",
                use_vision=False,
                log_fn=log_fn,
            )
        )
        parsed_map = parse_batch_metadata_json(raw_reply or "")
        if not parsed_map and (provider_pref == "browser_cdp" or "muse" in job_model_low):
            try:
                from modules.image_providers.cdp_worker import run_cdp_batch_metadata_turn_isolated

                pref_slot = int(job.get("active_cdp_slot") or job.get("preferred_cdp_slot") or 0)
                cdp_port = get_preferred_online_cdp_port(preferred_slot=pref_slot)
                if cdp_port:
                    if log_fn:
                        log_fn(
                            f"Batch SEO Rewrite via {cdp_engine.capitalize()} browser (:{cdp_port}) "
                            f"for {len(chunk)} shot(s)..."
                        )
                    parsed_map = run_cdp_batch_metadata_turn_isolated(
                        engine=cdp_engine,
                        batch_prompt=batch_prompt,
                        cdp_port=cdp_port,
                        timeout_sec=35.0,
                    )
            except Exception as b_cdp_exc:
                logger.debug("Batch CDP metadata fallback note: %s", b_cdp_exc)
        for gen in chunk:
            gid = int(gen["id"])
            raw_row = parsed_map.get(gid)
            if not raw_row:
                continue
            va = gen.get("variation_axes") or {}
            vh = {
                "camera_angle": _clean_axis_phrase(str(va.get("camera_angle") or ""), "clear framing"),
                "lighting": _clean_axis_phrase(str(va.get("lighting") or ""), "soft natural light"),
                "composition": _clean_axis_phrase(str(va.get("composition") or ""), "balanced layout"),
                "atmosphere": _clean_axis_phrase(str(va.get("atmosphere") or ""), "calm backdrop"),
            }
            results[gid] = fit_picassy_metadata(
                raw_row,
                primary_tag=primary_tag,
                theme=theme,
                metadata_language=metadata_language,
                visual_hints=vh,
                category=category,
                available_categories=available_categories,
            )
    return results


def test_metadata_writer_sample(
    override_settings: Optional[Dict[str, Any]] = None,
    primary_tag: str = "Chunky Knit Sweater",
    category: str = "Fashions",
    metadata_language: str = "English",
) -> Dict[str, Any]:
    """
    Tests the configured Small Metadata Model (e.g. Gemini 3.1 Flash-Lite) on 3 sample shots
    at once so the operator can verify API key connectivity and non-repetitive Picassy phrasing.
    """
    base_settings = db.get_settings(include_secrets=True)
    merged = dict(base_settings)
    if isinstance(override_settings, dict):
        for k, v in override_settings.items():
            if v is None:
                continue
            if k in ("gemini_api_key", "openai_api_key", "metadata_api_key"):
                s_val = str(v).strip()
                if not s_val or "••••" in s_val:
                    continue
                merged[k] = s_val
            else:
                merged[k] = v

    kw = format_picassy_keyword(primary_tag) or "Chunky Knit Sweater"
    sample_items = [
        {
            "id": 1,
            "index_num": 1,
            "prompt_final": f'Candid waist-up daylight look featuring "{kw}" with ribbed wool cable texture against a pale stone café wall.',
        },
        {
            "id": 2,
            "index_num": 2,
            "prompt_final": f'Overhead flatlay of "{kw}" neatly folded on unbleached linen beside matte ceramic cup in morning window light.',
        },
        {
            "id": 3,
            "index_num": 3,
            "prompt_final": f'Three-quarter street look pairing "{kw}" with plain tailored trousers under soft overcast autumn light.',
        },
    ]

    batch_prompt = build_batch_metadata_prompt(
        theme=kw,
        primary_tag=kw,
        category=category,
        metadata_language=metadata_language,
        caption_prompt=str(merged.get("default_caption_prompt") or DEFAULT_CAPTION_PROMPT),
        items=sample_items,
    )
    raw_reply = _invoke_small_metadata_model(
        settings=merged,
        prompt_text=batch_prompt,
        image_path="",
        use_vision=False,
        log_fn=None,
    )
    parsed_map = parse_batch_metadata_json(raw_reply or "")
    used_ai = len(parsed_map) > 0
    rows: List[Dict[str, str]] = []
    for idx, it in enumerate(sample_items, start=1):
        raw_row = parsed_map.get(idx)
        if raw_row:
            fitted = fit_picassy_metadata(
                raw_row,
                primary_tag=kw,
                theme=kw,
                metadata_language=metadata_language,
                category=category,
            )
        else:
            fitted = _synthesize_structured_metadata(
                theme=kw,
                prompt_final=it["prompt_final"],
                variation_axes={
                    "camera_angle": ["waist-up candid angle", "overhead 90-degree flatlay", "three-quarter street angle"][idx - 1],
                    "lighting": ["morning window light", "soft diffused daylight", "gentle autumn overcast glow"][idx - 1],
                    "composition": ["centered hero framing", "folded textile flatlay", "relaxed street look"][idx - 1],
                    "atmosphere": ["pale limestone café wall", "raw linen tabletop", "quiet tree-lined sidewalk"][idx - 1],
                    "custom_axis": ["chunky cable-knit wool weave", "ribbed collar stitching", "relaxed dropped-shoulder drape"][idx - 1],
                },
                fixed_elements={},
                metadata_language=metadata_language,
                index_num=idx,
                image_path=__file__,
                known_width=1080,
                known_height=1350,
                primary_tag=kw,
                category=category,
            )
        rows.append(
            {
                "index_num": idx,
                "title": fitted["title"],
                "description": fitted["description"],
                "alt_text": fitted["alt_text"],
            }
        )

    return {
        "used_ai_api": used_ai,
        "active_model": str(merged.get("metadata_model") or "gemini-3.1-flash-lite-preview"),
        "provider": str(merged.get("metadata_provider") or "auto"),
        "source_label": (
            f"AI API ({merged.get('metadata_model') or 'gemini-3.1-flash-lite-preview'})"
            if used_ai
            else "Offline 18-Pattern Synthesizer (chưa điền API key hoặc key không hợp lệ)"
        ),
        "samples": rows,
    }
