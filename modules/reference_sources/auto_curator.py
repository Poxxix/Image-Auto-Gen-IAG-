"""
2-Stage Reference Auto-Curator:
1. Mechanical Pre-Filter (`CPU-only`, zero AI cost): resolution, aspect ratio, MD5 + dHash
   deduplication against both the batch and existing DB references, sharpness & white-border check.
2. Contact-Sheet AI Curator (1 Vision call for up to 16 images!): builds a numbered 4x4 grid
   and asks Muse CDP (default, $0 API cost) or Vision API to select the cleanest solo/non-collage,
   text-free, topic-matching references. Only winning images are committed to `data/references/`.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import shutil
import uuid
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageStat
import requests

from config import REFERENCES_DIR
from database.db_manager import db, slugify_theme
from modules.image_providers import get_preferred_online_cdp_port
from modules.image_providers.cdp_worker import run_cdp_batch_text_turn_isolated
from modules.metadata_writer import _invoke_small_metadata_model
from modules.reference_sources.image_utils import dhash_distance, inspect_image_bytes
from modules.reference_sources.pinterest_cdp import _is_ad_or_ecommerce_url_or_title


def is_ad_or_text_pin_metadata(cand: Dict[str, Any]) -> bool:
    title = str(cand.get("title") or "")
    url_blob = " ".join(
        str(cand.get(k) or "")
        for k in ("source_ref", "origin_image_url", "image_url", "domain", "link")
    )
    return _is_ad_or_ecommerce_url_or_title(title=title, url_blob=url_blob)

DEFAULT_PINIMG_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "image/jpeg,image/png,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _upgrade_pinimg_resolution(url: str) -> List[str]:
    clean = str(url or "").split("?")[0].replace("\\/", "/").replace("\\u002F", "/")
    if not clean:
        return []
    upgraded_736 = re.sub(r"/(?:236x|474x|564x)/", "/736x/", clean)
    originals = re.sub(r"/(?:236x|474x|564x|736x)/", "/originals/", clean)
    out: List[str] = []
    for u in (originals, upgraded_736, clean):
        if u and u not in out:
            out.append(u)
    return out


def compute_sharpness_and_border_metrics(img: Image.Image) -> Tuple[float, float]:
    """
    Returns `(sharpness_score, white_border_fraction)`.
    - `sharpness_score`: variance-like edge energy (higher = crisper focus/detail).
    - `white_border_fraction`: fraction of outer rim pixels that are near-pure white
      (helps rank down product cutouts and white-framed collages).
    """
    gray = img.convert("L")
    gray.thumbnail((256, 256), Image.Resampling.BILINEAR)
    w, h = gray.size
    if w < 16 or h < 16:
        return 0.0, 0.0

    edges = gray.filter(ImageFilter.FIND_EDGES)
    edge_stat = ImageStat.Stat(edges)
    sharpness = float(edge_stat.stddev[0]) if edge_stat.stddev else 0.0

    px = gray.load()
    rim_total = 0
    rim_white = 0
    step = max(1, min(w, h) // 64)
    for x in range(0, w, step):
        for y in (0, 1, h - 2, h - 1):
            rim_total += 1
            if px[x, y] >= 246:
                rim_white += 1
    for y in range(2, h - 2, step):
        for x in (0, 1, w - 2, w - 1):
            rim_total += 1
            if px[x, y] >= 246:
                rim_white += 1
    white_frac = (rim_white / float(rim_total)) if rim_total > 0 else 0.0
    return round(sharpness, 2), round(white_frac, 3)


def _download_single_candidate(
    cand: Dict[str, Any],
    idx: int,
    tmp_dir: Path,
    *,
    min_side: int,
    min_ratio: float,
    max_ratio: float,
    headers: Dict[str, str],
) -> Optional[Dict[str, Any]]:
    base_url = str(cand.get("image_url") or "").strip()
    if not base_url:
        return None
    for cand_url in _upgrade_pinimg_resolution(base_url):
        try:
            resp = requests.get(cand_url, headers=headers, timeout=8)
            if resp.status_code != 200 or not resp.content:
                continue
            raw_bytes = resp.content
            info = inspect_image_bytes(raw_bytes)
            w = int(info.get("width") or 0)
            h = int(info.get("height") or 0)
            if min(w, h) < min_side:
                continue
            ratio = w / float(h) if h > 0 else 0.0
            if ratio < min_ratio or ratio > max_ratio:
                continue

            from io import BytesIO

            with Image.open(BytesIO(raw_bytes)) as im:
                sharpness, white_border = compute_sharpness_and_border_metrics(im)
            # Mildly favor crisp photos without stark white cutout borders
            res_bonus = min(1.0, (min(w, h) - min_side) / 700.0) * 12.0
            border_penalty = max(0.0, (white_border - 0.55) * 35.0)
            quality_score = round(sharpness + res_bonus - border_penalty, 2)

            ext = str(info.get("ext") or "jpg")
            tmp_file = tmp_dir / f"cand_{idx:03d}_{uuid.uuid4().hex[:6]}.{ext}"
            tmp_file.write_bytes(raw_bytes)
            return {
                "tmp_path": str(tmp_file),
                "width": w,
                "height": h,
                "ext": ext,
                "mime_type": str(info.get("mime_type") or "image/jpeg"),
                "file_size": int(info.get("file_size") or len(raw_bytes)),
                "md5": str(info.get("md5") or ""),
                "dhash": str(info.get("dhash") or ""),
                "sharpness": sharpness,
                "white_border": white_border,
                "quality_score": quality_score,
                "source_ref": str(cand.get("source_ref") or cand_url),
                "title": str(cand.get("title") or f"Pinterest #{idx + 1}"),
                "pin_id": str(cand.get("pin_id") or ""),
                "origin_image_url": cand_url,
            }
        except Exception:
            continue
    return None


def download_and_filter_candidates(
    raw_candidates: List[Dict[str, Any]],
    tmp_dir: Path,
    *,
    max_keep: int = 24,
    min_side: int = 500,
    min_ratio: float = 0.45,
    max_ratio: float = 2.2,
    dhash_threshold: int = 8,
    existing_md5s: Optional[Set[str]] = None,
    existing_dhashes: Optional[List[str]] = None,
    headers: Optional[Dict[str, str]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> List[Dict[str, Any]]:
    """
    Downloads raw Pinterest candidates into `tmp_dir` ONLY and runs mechanical quality
    + MD5/dHash deduplication filters (against both the batch and existing DB references).
    """
    if not raw_candidates:
        return []
    tmp_dir.mkdir(parents=True, exist_ok=True)
    eff_headers = headers or DEFAULT_PINIMG_HEADERS
    seen_md5: Set[str] = set(existing_md5s or set())
    seen_dhashes: List[str] = [h for h in (existing_dhashes or []) if h]

    downloaded: List[Dict[str, Any]] = []
    # Pre-filter obvious ad/promo/text-card metadata before spending network requests
    clean_raw = [c for c in raw_candidates if not is_ad_or_text_pin_metadata(c)]
    # Cap network burst to avoid over-fetching while supporting large 1:1 sets
    work_items = list(clean_raw[: max(max_keep * 2, 48)])
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [
            pool.submit(
                _download_single_candidate,
                cand,
                i,
                tmp_dir,
                min_side=min_side,
                min_ratio=min_ratio,
                max_ratio=max_ratio,
                headers=eff_headers,
            )
            for i, cand in enumerate(work_items)
        ]
        for fut in as_completed(futs):
            item = fut.result()
            if item is not None:
                downloaded.append(item)

    # Sort highest quality first so the sharpest version wins any perceptual duplicate cluster
    downloaded.sort(key=lambda x: (-float(x["quality_score"]), -int(x["width"]) * int(x["height"])))

    kept: List[Dict[str, Any]] = []
    for item in downloaded:
        if len(kept) >= max_keep:
            break
        md5_val = item["md5"]
        dh_val = item["dhash"]
        if md5_val and md5_val in seen_md5:
            continue
        if dh_val and any(dhash_distance(dh_val, prev) <= dhash_threshold for prev in seen_dhashes):
            continue
        if md5_val:
            seen_md5.add(md5_val)
        if dh_val:
            seen_dhashes.append(dh_val)
        kept.append(item)

    if log_fn:
        log_fn(
            f"Mechanical filter: {len(raw_candidates)} raw -> {len(downloaded)} valid -> {len(kept)} unique clean candidate(s)."
        )
    return kept


def _load_badge_font(font_size: int) -> ImageFont.ImageFont:
    for path in (
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/SFNSDisplay.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, font_size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=font_size)
    except TypeError:
        return ImageFont.load_default()


def build_numbered_contact_sheet(
    candidates: List[Dict[str, Any]],
    out_path: Path,
    *,
    cols: int = 3,
    cell_size: int = 480,
    max_tiles: int = 9,
) -> Path:
    """
    Renders up to `max_tiles` (default 9, 3x3 at 480px) candidate images into a dark numbered
    contact sheet (`#1 .. #N`), preserving full aspect ratio inside each tile so edge watermarks,
    small text overlays, collage borders, and AI-glossy skin stay clearly visible to Vision.
    """
    items = list(candidates[: max(1, int(max_tiles or 9))])
    n = len(items)
    if n == 0:
        raise ValueError("Cannot build contact sheet from empty candidate list.")

    eff_cols = max(1, min(cols, n))
    eff_rows = (n + eff_cols - 1) // eff_cols
    gap = 10
    canvas_w = eff_cols * cell_size + (eff_cols + 1) * gap
    canvas_h = eff_rows * cell_size + (eff_rows + 1) * gap

    canvas = Image.new("RGB", (canvas_w, canvas_h), color=(20, 20, 20))
    draw = ImageDraw.Draw(canvas)
    font = _load_badge_font(max(20, cell_size // 12))

    for idx, item in enumerate(items, start=1):
        row = (idx - 1) // eff_cols
        col = (idx - 1) % eff_cols
        x0 = gap + col * (cell_size + gap)
        y0 = gap + row * (cell_size + gap)
        draw.rectangle([x0, y0, x0 + cell_size, y0 + cell_size], fill=(32, 32, 32), outline=(58, 58, 58))

        p = Path(str(item.get("tmp_path") or ""))
        if p.exists():
            try:
                with Image.open(p) as im:
                    rgb = im.convert("RGB")
                    rgb.thumbnail((cell_size - 6, cell_size - 6), Image.Resampling.LANCZOS)
                    tw, th = rgb.size
                    tx = x0 + (cell_size - tw) // 2
                    ty = y0 + (cell_size - th) // 2
                    canvas.paste(rgb, (tx, ty))
            except Exception:
                pass

        label = f"#{idx}"
        bbox = draw.textbbox((0, 0), label, font=font)
        lw = bbox[2] - bbox[0]
        lh = bbox[3] - bbox[1]
        pad_x, pad_y = 10, 6
        draw.rounded_rectangle(
            [x0 + 8, y0 + 8, x0 + 8 + lw + pad_x * 2, y0 + 8 + lh + pad_y * 2],
            radius=8,
            fill=(220, 38, 38),
            outline=(255, 255, 255),
            width=2,
        )
        draw.text((x0 + 8 + pad_x, y0 + 8 + pad_y - bbox[1]), label, fill=(255, 255, 255), font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, format="JPEG", quality=92)
    return out_path


_SENSITIVE_CURATOR_THEME_RE = re.compile(
    r"\b(?:bikini|swimsuit|swimwear|lingerie|underwear|boudoir|shirtless|topless|beachwear|gravure)\b",
    re.IGNORECASE,
)


def _build_curator_prompt(theme: str, category: str, tile_count: int, pick_count: int) -> str:
    topic = (theme or "visual photography").strip()
    cat = (category or "Photography").strip()
    modesty_rule = (
        ""
        if _SENSITIVE_CURATOR_THEME_RE.search(topic)
        else "- Underwear, briefs, boxers, lingerie, swimwear, or shirtless torso shots (pick fully clothed subjects so image generation never triggers safety blocks).\n"
    )
    return (
        "TEXT-ONLY IMAGE CURATION. Do NOT generate or edit any image. "
        "Reply ONLY with one valid JSON object.\n\n"
        f"You are looking at a numbered contact sheet with tiles #1 to #{tile_count}.\n"
        f"Target theme: \"{topic}\" | Category: \"{cat}\"\n"
        f"Select UP TO {pick_count} clean tile numbers (ranked best first) to use as visual references.\n\n"
        "STRICT REJECTION RULES (NEVER pick tiles with ANY of these flaws):\n"
        f"{modesty_rule}"
        "- ANY visible text, typography, captions, quotes, blog headlines, Pinterest UI badges, website URLs, watermarks, stock credits (Adobe Stock, Getty, Shutterstock), magazine titles/mastheads (Vogue, Marie Claire, GQ), prompt tutorials (Before/After), or price tags.\n"
        "- ANY advertisements, shopping/product promos, e-commerce banners (COD, Fast Delivery, Sale, % off), or off-topic products (household items, packaging, gadgets).\n"
        "- Obvious AI-generated plastic or glossy-skin portraits (waxy/oily CGI skin sheen, fake luxury jets/supercars, overly airbrushed synthetic faces). Prefer authentic real-world editorial, street, or film photography with natural matte human skin.\n"
        "- Multi-panel collages, split-screens, before/after grids, or stark white-background e-commerce product cutouts (unless the theme explicitly asks for isolated products).\n"
        "- Blurry, heavily distorted, or off-topic subjects (wrong gender, wrong medium — e.g. cartoon/sketch when theme is photography).\n\n"
        "SELECTION PRIORITY:\n"
        "1. Single crisp, completely text-free, watermark-free real photograph matching the theme & era/vibe.\n"
        "2. Natural authentic human skin and lighting (no plastic/glossy AI look).\n"
        "3. Visual variety across poses, angles, and settings.\n\n"
        f"ONLY pick tiles that pass EVERY rule above. If fewer than {pick_count} tiles on this sheet are clean and on-topic, return ONLY the clean tile numbers (or {{\"selected\": []}} if NONE pass). NEVER pad your selection with ads, text overlays, watermarks, or off-topic tiles.\n\n"
        f'Reply ONLY with JSON matching: {{"selected": [1, 4, 7]}} (0 to {pick_count} integers from 1 to {tile_count}).'
    )


def parse_curator_selection_result(
    raw_text: str, *, max_tile: int, pick_count: int
) -> Tuple[List[int], bool]:
    """
    Parses curator JSON reply into `(selected_indices, parsed_ok)`.
    - Returns `([], True)` when Vision validly returned `{"selected": []}` (rejecting every tile).
    - Returns `([], False)` only when no valid selection JSON was found at all.
    """
    txt = str(raw_text or "").strip()
    if not txt:
        return [], False
    blocks: List[str] = []
    for m in re.finditer(r"```(?:json)?\s*(\{[\s\S]*?\}|\[[\s\S]*?\])\s*```", txt, flags=re.IGNORECASE):
        blocks.append(m.group(1).strip())
    first_b = txt.find("{")
    last_b = txt.rfind("}")
    if first_b != -1 and last_b > first_b:
        blocks.append(txt[first_b : last_b + 1])
    first_a = txt.find("[")
    last_a = txt.rfind("]")
    if first_a != -1 and last_a > first_a:
        blocks.append(txt[first_a : last_a + 1])

    for cand in reversed(blocks):
        parsed: Any = None
        try:
            parsed = json.loads(cand)
        except Exception:
            try:
                parsed = json.loads(re.sub(r",\s*([}\]])", r"\1", cand))
            except Exception:
                continue
        raw_list: Any = None
        if isinstance(parsed, dict):
            for key in ("selected", "picks", "indices"):
                if key in parsed:
                    raw_list = parsed.get(key)
                    break
        elif isinstance(parsed, list):
            raw_list = parsed
        if not isinstance(raw_list, list):
            continue
        out: List[int] = []
        seen: Set[int] = set()
        for el in raw_list:
            num: Optional[int] = None
            if isinstance(el, int):
                num = el
            elif isinstance(el, str):
                m_num = re.search(r"\d+", el)
                if m_num:
                    num = int(m_num.group(0))
            if num is not None and 1 <= num <= max_tile and num not in seen:
                seen.add(num)
                out.append(num)
                if len(out) >= pick_count:
                    break
        return out, True
    return [], False


def parse_curator_selection_json(raw_text: str, *, max_tile: int, pick_count: int) -> List[int]:
    return parse_curator_selection_result(raw_text, max_tile=max_tile, pick_count=pick_count)[0]


def curate_candidates_via_vision(
    candidates: List[Dict[str, Any]],
    *,
    theme: str,
    category: str = "",
    pick_count: int = 6,
    engine: str = "muse_cdp",
    settings: Optional[Dict[str, Any]] = None,
    ai_cdp_port: Optional[int] = None,
    ai_cdp_ports: Optional[List[int]] = None,
    tmp_dir: Optional[Path] = None,
    should_abort: Optional[Callable[[], bool]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Tuple[List[Dict[str, Any]], str]:
    """
    Runs 1-call contact-sheet curation across crisp 3x3 sheets (up to 9 candidates per sheet,
    480px tiles). When 2+ Muse CDP ports are provided, fans sheets out in parallel across ports.
    Default `engine='muse_cdp'` ($0 API cost) with graceful fallback to Vision API /
    mechanical ranking. NEVER re-adds tiles that Vision inspected and rejected.
    """
    safe_pick = max(1, min(len(candidates), int(pick_count or 6)))
    if not candidates:
        return [], "none"
    eff_engine = str(engine or "muse_cdp").strip().lower()
    if eff_engine not in ("muse_cdp", "vision_api", "mechanical_only"):
        eff_engine = "muse_cdp"
    if eff_engine == "mechanical_only":
        return candidates[:safe_pick], "mechanical_only"

    eff_settings = settings if settings is not None else db.get_settings(include_secrets=True)
    ports: List[int] = []
    for raw_p in list(ai_cdp_ports or []) + ([ai_cdp_port] if ai_cdp_port else []):
        try:
            pv = int(raw_p or 0)
            if pv > 0 and pv not in ports:
                ports.append(pv)
        except Exception:
            continue
    if not ports:
        fallback_p = int(get_preferred_online_cdp_port() or 0)
        if fallback_p > 0:
            ports.append(fallback_p)

    work_dir = tmp_dir or Path(str(candidates[0].get("tmp_path") or ".")).parent
    sheet_size = 9
    num_sheets = (len(candidates) + sheet_size - 1) // sheet_size
    has_vision_api_key = bool(
        str((eff_settings or {}).get("gemini_api_key") or "").strip()
        or str((eff_settings or {}).get("openai_api_key") or "").strip()
        or str((eff_settings or {}).get("metadata_api_key") or "").strip()
    )

    def _curate_one_sheet(
        s_idx: int,
        batch: List[Dict[str, Any]],
        need_here: int,
        sheet_port: Optional[int],
    ) -> Tuple[int, List[Dict[str, Any]], str, bool, List[str]]:
        sheet_path = work_dir / f"contact_sheet_{s_idx + 1}.jpg"
        build_numbered_contact_sheet(
            batch,
            sheet_path,
            cols=3,
            cell_size=480,
            max_tiles=sheet_size,
        )
        prompt = _build_curator_prompt(theme, category, len(batch), need_here)

        raw_reply = ""
        muse_exc_msg = ""
        src_used = "mechanical_fallback"
        if eff_engine == "muse_cdp" and sheet_port:
            try:
                if log_fn:
                    log_fn(
                        f"Contact-Sheet Curator: asking Muse CDP (:{sheet_port}) to pick up to {need_here}/{len(batch)} clean ref(s)..."
                    )
                raw_reply = run_cdp_batch_text_turn_isolated(
                    engine="muse",
                    batch_prompt=prompt,
                    cdp_port=sheet_port,
                    timeout_sec=38.0,
                    reference_path=str(sheet_path),
                    should_abort=should_abort,
                )
                if raw_reply:
                    src_used = "muse_cdp"
            except Exception as exc:
                muse_exc_msg = str(exc)
                if log_fn:
                    log_fn(f"Muse CDP Contact-Sheet Curator note (:{sheet_port}): {exc}")

        selected_nums, parsed_ok = parse_curator_selection_result(
            raw_reply,
            max_tile=len(batch),
            pick_count=need_here,
        )

        if not parsed_ok and has_vision_api_key and eff_engine in ("vision_api", "muse_cdp"):
            try:
                api_reply = _invoke_small_metadata_model(
                    settings=eff_settings or {},
                    prompt_text=prompt,
                    image_path=str(sheet_path),
                    use_vision=True,
                    log_fn=log_fn,
                )
                api_nums, api_ok = parse_curator_selection_result(
                    api_reply or "",
                    max_tile=len(batch),
                    pick_count=need_here,
                )
                if api_ok:
                    selected_nums = api_nums
                    parsed_ok = True
                    src_used = "vision_api"
            except Exception as exc:
                if log_fn:
                    log_fn(f"Vision API Contact-Sheet Curator note: {exc}")

        batch_paths = [str(item.get("tmp_path")) for item in batch]
        if parsed_ok:
            picked = [batch[num - 1] for num in selected_nums]
            if log_fn:
                log_fn(
                    f"Contact-Sheet {s_idx + 1}/{num_sheets} ({src_used}): approved {len(picked)}/{len(batch)} clean ref(s)."
                )
            return s_idx, picked, src_used, True, batch_paths
        if eff_engine == "muse_cdp" and sheet_port:
            if log_fn:
                reason = muse_exc_msg or "empty/unparseable reply"
                log_fn(
                    f"Contact-Sheet {s_idx + 1}/{num_sheets}: Muse unavailable ({reason}) — skipped sheet instead of importing uncurated pins."
                )
            return s_idx, [], "muse_cdp_error", False, []
        return s_idx, batch[:need_here], "mechanical_fallback", False, []

    winners: List[Dict[str, Any]] = []
    inspected_paths: Set[str] = set()
    used_sources: List[str] = []

    if eff_engine == "muse_cdp" and len(ports) >= 2 and num_sheets >= 2:
        if log_fn:
            ports_lbl = ", ".join(f":{p}" for p in ports)
            log_fn(
                f"Contact-Sheet Curator: fanning out {num_sheets} sheet(s) across {len(ports)} Muse CDP ports ({ports_lbl})..."
            )
        tasks = []
        for s_idx in range(num_sheets):
            batch = candidates[s_idx * sheet_size : (s_idx + 1) * sheet_size]
            need_here = min(len(batch), safe_pick)
            tasks.append((s_idx, batch, need_here, ports[s_idx % len(ports)]))
        sheet_results: Dict[int, Tuple[int, List[Dict[str, Any]], str, bool, List[str]]] = {}
        with ThreadPoolExecutor(max_workers=len(ports)) as pool:
            futs = [
                pool.submit(_curate_one_sheet, s_idx, batch, need_here, port)
                for s_idx, batch, need_here, port in tasks
                if not (should_abort and should_abort())
            ]
            for fut in as_completed(futs):
                res_tuple = fut.result()
                sheet_results[res_tuple[0]] = res_tuple
        for s_idx in range(num_sheets):
            res_tuple = sheet_results.get(s_idx)
            if not res_tuple:
                continue
            _, picked, src_used, parsed_ok, batch_paths = res_tuple
            used_sources.append(src_used)
            if parsed_ok:
                inspected_paths.update(batch_paths)
            winners.extend(picked)
    else:
        target_port = ports[0] if ports else None
        for s_idx in range(num_sheets):
            if should_abort and should_abort():
                break
            batch = candidates[s_idx * sheet_size : (s_idx + 1) * sheet_size]
            rem_pick = safe_pick - len(winners)
            need_here = min(len(batch), rem_pick)
            if rem_pick <= 0 or need_here <= 0:
                break
            _, picked, src_used, parsed_ok, batch_paths = _curate_one_sheet(
                s_idx, batch, need_here, target_port
            )
            used_sources.append(src_used)
            if parsed_ok:
                inspected_paths.update(batch_paths)
            winners.extend(picked)

    # Only top up from UNINSPECTED candidates when Vision never ran at all; NEVER re-add rejected or errored sheets.
    if len(winners) < safe_pick and not any(s in ("muse_cdp", "vision_api", "muse_cdp_error") for s in used_sources):
        chosen_paths = {str(w.get("tmp_path")) for w in winners}
        for c in candidates:
            if len(winners) >= safe_pick:
                break
            c_path = str(c.get("tmp_path"))
            if c_path not in chosen_paths and c_path not in inspected_paths:
                winners.append(c)
                chosen_paths.add(c_path)

    final_source = used_sources[0] if len(set(used_sources)) == 1 else "+".join(dict.fromkeys(used_sources))
    return winners[:safe_pick], final_source or "mechanical_fallback"


def commit_curated_candidates_to_db(
    winners: List[Dict[str, Any]],
    *,
    query_or_url: str,
    input_kind: str,
    query_norm: str,
    discovery_via: str,
    curator_engine: str,
    api_authorized: bool = False,
) -> List[Dict[str, Any]]:
    """
    Atomically copies ONLY winning curated images from temp storage into `REFERENCES_DIR`
    and records them in SQLite `references` table.
    """
    REFERENCES_DIR.mkdir(parents=True, exist_ok=True)
    saved: List[Dict[str, Any]] = []
    slug_part = slugify_theme(query_norm or "pin", max_len=24)

    for cand in winners:
        src_path = Path(str(cand.get("tmp_path") or ""))
        if not src_path.exists():
            continue
        ext = str(cand.get("ext") or "jpg")
        short_uid = uuid.uuid4().hex[:8]
        filename = f"pin_cur_{slug_part}_{short_uid}.{ext}"
        final_path = REFERENCES_DIR / filename
        tmp_dest = REFERENCES_DIR / f".{filename}.tmp"

        try:
            shutil.copyfile(src_path, tmp_dest)
            os.replace(tmp_dest, final_path)
            ref_record = db.add_reference(
                source_type="pinterest",
                source_ref=str(cand.get("source_ref") or query_or_url),
                title=str(cand.get("title") or query_or_url),
                file_path=str(final_path),
                filename=filename,
                mime_type=str(cand.get("mime_type") or "image/jpeg"),
                width=int(cand.get("width") or 0),
                height=int(cand.get("height") or 0),
                file_size=int(cand.get("file_size") or final_path.stat().st_size),
                md5=str(cand.get("md5") or ""),
                dhash=str(cand.get("dhash") or ""),
                usage_rights="inspiration_reference_only",
                metadata={
                    "input_kind": input_kind,
                    "query_or_url": query_or_url,
                    "query_norm": query_norm,
                    "pin_id": str(cand.get("pin_id") or ""),
                    "origin_image_url": str(cand.get("origin_image_url") or ""),
                    "api_authorized": bool(api_authorized),
                    "discovery_via": discovery_via,
                    "curated": True,
                    "curator_engine": curator_engine,
                    "quality_score": float(cand.get("quality_score") or 0.0),
                },
            )
            saved.append(ref_record)
        finally:
            if tmp_dest.exists():
                try:
                    tmp_dest.unlink(missing_ok=True)
                except Exception:
                    pass
    return saved
