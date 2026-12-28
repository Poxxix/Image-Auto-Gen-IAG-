"""
Ref -> Reverse-Prompt -> Pure-Prompt Engine (`reference_mode = "ref_to_prompt"`).

Extracts a 7-field Vibe-First Visual DNA JSON from each reference image (prioritizing
Muse CDP with automatic Vision API fallback), caches it by file MD5 + schema version in
`references.metadata_json`, and mutates each variable according to user-controlled
`lock` / `shift` / `wild` levels to synthesize faithful, non-generic photographic prompts
generated WITHOUT attaching the original reference image.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from config import get_recommended_realism_mode_for_category, normalize_realism_mode
from database.db_manager import db, now_iso
from modules.app_logging import logger
from modules.export_manager import sync_job_manifest
from modules.image_providers import get_preferred_online_cdp_port
from modules.image_providers.cdp_worker import run_cdp_batch_text_turn_isolated
from modules.metadata_writer import _invoke_small_metadata_model
from modules.prompt_planner import (
    parse_batch_prompt_rewrite_json,
    resolve_ref_matched_aspect_ratio,
    sanitize_ai_slop_terms,
)

REVERSE_MUTATION_LEVELS = ("lock", "shift", "wild")
REVERSE_ENGINES = ("muse_cdp", "vision_api", "muse_only")
REVERSE_DNA_SCHEMA_VERSION = 2
REVERSE_DNA_FIELDS = (
    "era_medium_aesthetic",
    "color_tone_optics",
    "lighting_mood",
    "framing_camera",
    "subject_cast",
    "pose_expression",
    "outfit_and_scene",
)

REVERSE_PROMPT_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "editorial_vibe_lock",
        "label": "Editorial · Vibe Lock",
        "description": "Khóa chặt chất ảnh/thập niên, màu/quang học, ánh sáng, bố cục & dáng; đổi mặt mẫu và biến nhẹ đồ/nền cùng tông sáng.",
        "mutation_levels": {
            "era_medium_aesthetic": "lock",
            "color_tone_optics": "lock",
            "lighting_mood": "lock",
            "framing_camera": "lock",
            "subject_cast": "shift",
            "pose_expression": "lock",
            "outfit_and_scene": "shift",
        },
    },
    {
        "id": "pose_study_lock",
        "label": "Pose Study · Lock Geometry",
        "description": "Khóa chặt hình học tư thế, góc máy & chất quang học; đổi mạnh người mẫu và đổi nhẹ đồ/bối cảnh.",
        "mutation_levels": {
            "era_medium_aesthetic": "lock",
            "color_tone_optics": "lock",
            "lighting_mood": "shift",
            "framing_camera": "lock",
            "subject_cast": "wild",
            "pose_expression": "lock",
            "outfit_and_scene": "shift",
        },
    },
    {
        "id": "headshot_commercial",
        "label": "Headshot · Clean Commercial",
        "description": "Khóa ánh sáng, framing & độ nét studio thương mại; thay người mẫu mới, biến nhẹ dáng mặt & trang phục công sở/nền sạch.",
        "mutation_levels": {
            "era_medium_aesthetic": "lock",
            "color_tone_optics": "lock",
            "lighting_mood": "lock",
            "framing_camera": "lock",
            "subject_cast": "wild",
            "pose_expression": "shift",
            "outfit_and_scene": "shift",
        },
    },
    {
        "id": "full_scene_remix",
        "label": "Full Scene Remix",
        "description": "Giữ nguyên chất ảnh & đường cong màu của ref; đổi mạnh người mẫu, dáng và toàn bộ trang phục/bối cảnh.",
        "mutation_levels": {
            "era_medium_aesthetic": "lock",
            "color_tone_optics": "lock",
            "lighting_mood": "shift",
            "framing_camera": "shift",
            "subject_cast": "wild",
            "pose_expression": "wild",
            "outfit_and_scene": "wild",
        },
    },
]

_PRESET_MAP: Dict[str, Dict[str, Any]] = {p["id"]: p for p in REVERSE_PROMPT_PRESETS}
_LEGACY_PRESET_MAP: Dict[str, str] = {
    "real_human_new_person": "editorial_vibe_lock",
    "same_outfit_new_model": "editorial_vibe_lock",
    "close_variation": "editorial_vibe_lock",
    "full_scene_remix": "full_scene_remix",
}

DEFAULT_REVERSE_PROMPT_CONFIG: Dict[str, Any] = {
    "engine": "muse_cdp",
    "preset": "editorial_vibe_lock",
    "mix_variation_axes": False,
    "match_ref_orientation": True,
    "unique_ref_per_shot": True,
    "auto_discover_refs": False,
    "auto_discover_query": "",
    "auto_discover_limit": 0,
    "auto_discover_curate": True,
    "auto_discover_reuse_local": False,
    "mutation_levels": dict(REVERSE_PROMPT_PRESETS[0]["mutation_levels"]),
    "extra_instruction": "",
}

_RATIO_LABELS: Dict[str, str] = {
    "1:1": "1:1 square",
    "4:5": "4:5 vertical portrait",
    "2:3": "2:3 vertical Pinterest pin portrait",
    "9:16": "9:16 vertical full-screen",
    "16:9": "16:9 widescreen",
    "3:2": "3:2 landscape",
}

# Only strip truly synthetic / AI-plastic buzzwords — NEVER strip photographic vibe terms
# such as soft focus, halation, subtle glow, studio beauty, dreamy, luminous, matte, or creamy bokeh.
_EXTRA_ANTI_GLAMOUR_TERMS = (
    (r"\b(?:glossy|shiny|oily|waxy|plastic|porcelain|flawless|airbrushed|poreless|dewy|luminous|glowing)\s+skin\b", "natural matte skin with realistic pores"),
    (r"\b(?:oily|waxy|plastic|glossy)\s+sheen\b", "natural matte finish"),
    (r"\bpolished\s+(?:campaign|commercial|studio)\s+(?:sharpness|finish|look|lighting)\b", "clean natural camera sharpness"),
    (r"\bcrisp\s+digital\s+color\b", "natural real-camera color"),
    (r"\bcrisp\s+digital\s+monochrome\b", "natural silver-tone monochrome"),
    (r"\bcrisp\s+digital\s+sharpness\b", "natural optical sharpness"),
    (r"\bbeauty\s+retouching\b", "unretouched natural finish"),
    (r"\bperfectly\s+symmetrical\s+face\b", "natural facial proportions"),
    (r"\bhyper[- ]?realistic\b", "authentic photographic"),
    (r"\b(?:8k|hdr|octane|cgi)\b", ""),
)

_LEVEL_GUIDE = {
    "lock": "LOCK (~90% faithful): preserve this dimension very closely to the reference.",
    "shift": "SHIFT (40-60% remix): keep the core vibe, luminance/color family, and category constraints, while clearly varying concrete details.",
    "wild": "WILD (100% fresh): invent a completely new, distinctly different version within the topic's invariant requirements.",
}


def normalize_reverse_prompt_config(raw: Any) -> Dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    engine = str(src.get("engine") or DEFAULT_REVERSE_PROMPT_CONFIG["engine"]).strip().lower()
    if engine not in REVERSE_ENGINES:
        engine = "muse_cdp"

    raw_preset = str(src.get("preset") or DEFAULT_REVERSE_PROMPT_CONFIG["preset"]).strip()
    preset_id = _LEGACY_PRESET_MAP.get(raw_preset, raw_preset)
    base_levels = (
        dict(_PRESET_MAP[preset_id]["mutation_levels"])
        if preset_id in _PRESET_MAP
        else dict(DEFAULT_REVERSE_PROMPT_CONFIG["mutation_levels"])
    )
    raw_levels = src.get("mutation_levels")
    if isinstance(raw_levels, dict):
        v2_only_fields = tuple(f for f in REVERSE_DNA_FIELDS if f != "pose_expression")
        has_v2_keys = any(field in raw_levels for field in v2_only_fields)
        if has_v2_keys:
            for field in REVERSE_DNA_FIELDS:
                val = str(raw_levels.get(field) or "").strip().lower()
                if val in REVERSE_MUTATION_LEVELS:
                    base_levels[field] = val
        else:
            # Map legacy 6-field V1 mutation levels cleanly to V2.1 7 fields
            def _pick(key: str, fallback: str) -> str:
                v = str(raw_levels.get(key) or "").strip().lower()
                return v if v in REVERSE_MUTATION_LEVELS else fallback

            cam = _pick("camera_realism", "lock")
            lit = _pick("lighting_color", "lock")
            base_levels["era_medium_aesthetic"] = cam
            base_levels["framing_camera"] = cam
            base_levels["color_tone_optics"] = lit
            base_levels["lighting_mood"] = lit
            base_levels["subject_cast"] = _pick("person_identity", "shift")
            base_levels["pose_expression"] = _pick("pose_expression", "lock")
            outfit = _pick("outfit_styling", "shift")
            setting = _pick("setting_environment", "shift")
            rank = {"lock": 0, "shift": 1, "wild": 2}
            base_levels["outfit_and_scene"] = outfit if rank[outfit] >= rank[setting] else setting

    try:
        auto_limit = max(0, int(src.get("auto_discover_limit") or 0))
    except Exception:
        auto_limit = 0

    return {
        "engine": engine,
        "preset": preset_id if (preset_id in _PRESET_MAP or preset_id == "custom") else "custom",
        "mix_variation_axes": bool(src.get("mix_variation_axes", False)),
        "match_ref_orientation": bool(src.get("match_ref_orientation", True)),
        "unique_ref_per_shot": bool(src.get("unique_ref_per_shot", True)),
        "auto_discover_refs": bool(src.get("auto_discover_refs", False)),
        "auto_discover_query": " ".join(str(src.get("auto_discover_query") or "").split()).strip()[:260],
        "auto_discover_limit": auto_limit,
        "auto_discover_curate": bool(src.get("auto_discover_curate", True)),
        "auto_discover_reuse_local": bool(src.get("auto_discover_reuse_local", False)),
        "mutation_levels": base_levels,
        "extra_instruction": " ".join(str(src.get("extra_instruction") or "").split()).strip()[:360],
    }


def _collect_mix_axes(turn_axes: Optional[Dict[str, Any]]) -> Dict[str, str]:
    if not isinstance(turn_axes, dict):
        return {}
    out: Dict[str, str] = {}
    for k in (
        "custom_axis",
        "custom_axis_2",
        "color_palette",
        "surface_medium",
        "lighting",
        "atmosphere",
        "composition",
        "camera_angle",
    ):
        val = str(turn_axes.get(k) or "").strip()
        if val:
            out[k] = val
    return out


def _sanitize_candid_prompt(text: str, realism_mode: str) -> str:
    s = sanitize_ai_slop_terms(str(text or "").strip(), realism_mode=realism_mode)
    if normalize_realism_mode(realism_mode, default="real_world") == "real_world":
        for pat, repl in _EXTRA_ANTI_GLAMOUR_TERMS:
            s = re.sub(pat, repl, s, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", s).strip(" ,;")


def _ensure_prompt_footer(prompt_text: str, aspect_ratio: str, index_num: int) -> str:
    clean = str(prompt_text or "").strip()
    if not clean:
        return ""
    low = clean.lower()
    if "no text" in low and "watermark" in low:
        return clean
    if not clean.endswith((".", "!", "?")):
        clean += "."
    ratio_desc = _RATIO_LABELS.get(aspect_ratio, f"{aspect_ratio} frame")
    return f"{clean} Format: {ratio_desc}; authentic photograph, no text, borders, or watermarks."


def _format_mutation_rules(levels: Dict[str, str]) -> str:
    lines: List[str] = []
    for field in REVERSE_DNA_FIELDS:
        lvl = levels.get(field, "shift")
        lines.append(f"- {field}: {lvl.upper()} — {_LEVEL_GUIDE[lvl]}")
    return "\n".join(lines)


def _vibe_faithful_grounding_rules(realism_mode: str, theme: str = "") -> str:
    rm = normalize_realism_mode(realism_mode, default="real_world")
    if rm == "creative_fantasy":
        return "Keep stylized visual coherence faithful to the reference medium, color grade, and optical rendering without naming celebrities or brands."
    topic_label = theme.strip() or "the topic context"
    return (
        "VIBE-FAITHFUL UNIVERSAL PHOTOGRAPHY RULES (CRITICAL):\n"
        "- AESTHETIC FIDELITY (ZERO FORCED BOILERPLATE): Match the EXACT visual medium and texture level of the reference! "
        "NEVER inject default buzzwords like '35mm snapshot', 'unretouched skin pores', 'stray hairs', 'fabric creasing at the waist', "
        "or 'curvy build' unless clearly visible in the reference. If the ref is soft-focus 90s editorial with halation, keep it soft and dreamy. "
        "If it is a clean modern 85mm corporate headshot, keep the optics crisp and clean while keeping human skin strictly natural and matte — never glossy, oily, waxy, or airbrushed. If it is a 1950s silver-gelatin studio print, keep its smooth studio finish.\n"
        "- NATURAL MATTE HUMAN SKIN (MANDATORY FOR PEOPLE): Whenever depicting humans in real_world mode, ALWAYS describe and preserve realistic matte-to-dry human skin with subtle natural pores, micro-texture, and soft non-specular tonal transitions — NEVER glossy, oily, sweaty, waxy, porcelain-smooth, or CGI-retouched skin (even if the reference image looks overly smooth or glossy). Avoid buzzwords like 'polished', 'crisp digital', 'flawless skin', or 'luminous skin'.\n"
        f"- TOPIC-INVARIANT TRAITS ({topic_label}): When shifting `subject_cast`, invent a brand-new anonymous face/individual (never clone the ref model), "
        "BUT STRICTLY PRESERVE every core trait implied by the topic or central to the ref: gender, ethnicity, adult age bracket (e.g., older women), "
        "body type (plus size, curvy, athletic, muscular, maternity), and signature styling traits (dreadlocks, curly/red/long hair, tattoos).\n"
        "- SUBJECT COUNT & CLOSE-UP FIDELITY: Match the exact cast count (solo person, couple, family/group of N with spacing & interaction) "
        "or detail crop (hands-only, hair back/profile, makeup close-up, socks/feet). NEVER invent faces or body parts cropped out of the ref.\n"
        "- LUMINANCE & COLOR-FAMILY ANCHOR ON `outfit_and_scene: SHIFT`: Preserve the reference's overall luminance level and color family! "
        "Dark low-key twilight stays dark low-key; seamless minimalist studio backdrop stays seamless studio backdrop; muted stays muted. "
        "Never replace a dark quiet backdrop with bright orange sunset cliffs or ornate palace walls.\n"
        "- BRAND-FREE & EDITORIAL-SAFE ADULT PHRASING: Translate any brand or show names (e.g., Zara, Calvin Klein, Abercrombie) into pure visual aesthetics "
        "with ZERO brand names/logos. For fitness, swimwear, or lingerie topics, use neutral editorial/sportswear/resortwear phrasing. "
        "ALWAYS depict clearly adult subjects (e.g., young adult college graduate for senior portraits). NEVER name celebrities or real people.\n"
        "- SYNTHETIC AI BUZZWORDS BANNED: 8k, octane, hyper-realistic, HDR, airbrushed, plastic skin, glossy skin, waxy skin, oily sheen, polished campaign, crisp digital, CGI, digital render, neon glow."
    )


def build_fused_ref_to_prompt_instruction(
    *,
    theme: str,
    category: str,
    aspect_ratio: str,
    config: Dict[str, Any],
    turn_axes: Optional[Dict[str, Any]] = None,
    variation_number: int = 1,
    realism_mode: str = "real_world",
) -> str:
    eff_cfg = normalize_reverse_prompt_config(config)
    ratio_desc = _RATIO_LABELS.get(aspect_ratio, f"{aspect_ratio} frame")
    mix_note = ""
    if eff_cfg["mix_variation_axes"]:
        active_mix = _collect_mix_axes(turn_axes)
        if active_mix:
            mix_note = (
                "\nOPTIONAL AXIS MIX-IN (weave these naturally into the final prompt prose): "
                + json.dumps(active_mix, ensure_ascii=False)
                + "\n"
            )
    extra_note = (
        f"\nUSER EXTRA DIRECTION: {eff_cfg['extra_instruction']}\n"
        if eff_cfg["extra_instruction"]
        else ""
    )

    return (
        "TEXT-ONLY PHOTOGRAPHY ANALYSIS. Do NOT generate, create, or render any image. "
        "Reply ONLY with a single valid JSON object.\n\n"
        f"Topic context: {theme.strip()} | Category: {(category or 'Photography').strip()} | Shot #{variation_number} | Target ratio: {ratio_desc}\n\n"
        "STEP 1 — Audit the attached reference image objectively into 7 Vibe-First `dna` fields (plain English, 10-26 words each):\n"
        "- `era_medium_aesthetic`: exact era, photography genre & medium/stock (e.g., 1950s silver-gelatin studio portrait, 1970s faded Kodachrome editorial, 1990s soft-focus fashion film, crisp modern 85mm corporate headshot, or casual smartphone mirror photo).\n"
        "- `color_tone_optics`: tonal curve & optical rendering — lifted matte blacks vs deep blacks, rolled-off soft highlights vs crisp highlights, low/high micro-contrast, soft focus / halation / lens bloom, saturation level, grain character, and 2-4 dominant hues.\n"
        "- `lighting_mood`: key/fill light source & direction, shadow softness/density, overall luminance key (high-key / mid-key / low-key / hazy backlit / soft studio).\n"
        "- `framing_camera`: shot distance/crop (tight close-up, waist-up, three-quarter, full-body, detail-only crop), camera height/angle, lens feel, depth of field, negative space & composition balance.\n"
        "- `subject_cast`: exact cast count (solo / couple / group of N) or detail subject (hands/hair/feet only); adult age range, gender, ethnicity, build/body type, hair, and signature traits/expression (NO celebrity or brand names).\n"
        "- `pose_expression`: concrete body geometry — weight distribution, shoulder/hip angle, exact limb & hand placement, head tilt, gaze direction, interpersonal spacing (if multiple people), and mood.\n"
        "- `outfit_and_scene`: garment silhouettes, fabric finish/weight, colors, minimal accessories, plus physical setting, background luminance/color family, and surface simplicity/texture (keep plain studio plain if ref is plain).\n\n"
        "STEP 2 — Write ONE fresh standalone image prompt (`prompt`, 85-135 words of natural photographic prose, NO labels like 'Era:' or 'Pose:') "
        "applying these EXACT mutation levels relative to the `dna` you just extracted:\n"
        f"{_format_mutation_rules(eff_cfg['mutation_levels'])}\n\n"
        "VIBE-FIRST PROMPT STRUCTURE (MANDATORY):\n"
        "- SENTENCE 1 MUST open directly with the exact `era_medium_aesthetic`, `color_tone_optics`, and `lighting_mood` (15-28 words anchoring film stock/era, tonal curve, optical softness/crispness, and color grade BEFORE introducing the person!).\n"
        "- FORBIDDEN generic openings like 'A woman in her early thirties, curvy build...'.\n"
        "- SENTENCES 2-3 describe the subject cast (preserving topic-invariant traits), exact pose geometry, garments, and scene keeping the ref's luminance & color family. When describing a human subject in real_world mode, keep skin finish explicitly natural and matte with subtle pores (never glossy, oily, waxy, or plastic).\n"
        "- Final words close naturally with framing/camera feel, target aspect ratio, and `no text, borders, or watermarks`.\n"
        f"{mix_note}{extra_note}\n"
        f"{_vibe_faithful_grounding_rules(realism_mode, theme)}\n\n"
        "Reply ONLY with valid JSON matching this exact schema:\n"
        '{"dna": {"era_medium_aesthetic": "...", "color_tone_optics": "...", "lighting_mood": "...", '
        '"framing_camera": "...", "subject_cast": "...", "pose_expression": "...", "outfit_and_scene": "..."}, '
        '"prompt": "..."}'
    )


def build_batch_dna_mutation_prompt(
    *,
    theme: str,
    category: str,
    config: Dict[str, Any],
    items: List[Dict[str, Any]],
    realism_mode: str = "real_world",
) -> str:
    eff_cfg = normalize_reverse_prompt_config(config)
    compact_items: List[Dict[str, Any]] = []
    has_prior_avoid = False
    for it in items:
        row: Dict[str, Any] = {
            "index_num": int(it.get("index_num") or 1),
            "aspect_ratio": str(it.get("aspect_ratio") or "1:1"),
            "dna": it.get("dna") or {},
        }
        if eff_cfg["mix_variation_axes"] and it.get("mix_axes"):
            row["mix_axes"] = it["mix_axes"]
        avoid_list = [
            " ".join(str(p or "").split()).strip()[:200]
            for p in (it.get("avoid_prior_prompts") or [])
            if str(p or "").strip()
        ][:3]
        if avoid_list:
            row["avoid_prior_prompts"] = avoid_list
            has_prior_avoid = True
        compact_items.append(row)

    repeat_divergence_block = ""
    if has_prior_avoid or len(compact_items) > 1:
        repeat_divergence_block = (
            "\nREPEAT-REFERENCE DIVERGENCE RULE (CRITICAL):\n"
            "- When an item includes `avoid_prior_prompts` (or multiple items share the same DNA), KEEP the locked photographic vibe "
            "(`era_medium_aesthetic`, `color_tone_optics`, `lighting_mood`, `framing_camera`, and `pose_expression` geometry), "
            "AND KEEP the overall scene luminance & color family.\n"
            "- HOWEVER, you MUST INVENT a distinctly DIFFERENT individual (`subject_cast`: clearly different ethnicity, hairstyle, hair color, and facial features within topic-invariant traits) "
            "AND a distinctly DIFFERENT hero garment silhouette, fabric/pattern, layering, footwear, and accessory!\n"
            "- STRICTLY FORBIDDEN to reuse signature garments, standout trims, props, or exact model hair/face descriptions from `avoid_prior_prompts` or from another item in this batch.\n"
        )

    extra_note = (
        f"\nUSER EXTRA DIRECTION: {eff_cfg['extra_instruction']}\n"
        if eff_cfg["extra_instruction"]
        else ""
    )

    return (
        "TEXT-ONLY VIBE-FIRST PROMPT MUTATION. Do NOT generate any image. Reply ONLY with valid JSON.\n"
        f"Topic: {theme.strip()} | Category: {(category or 'Photography').strip()}\n"
        f"{_vibe_faithful_grounding_rules(realism_mode, theme)}\n\n"
        "MUTATION LEVELS TO APPLY TO EACH ITEM'S `dna`:\n"
        f"{_format_mutation_rules(eff_cfg['mutation_levels'])}\n"
        f"{repeat_divergence_block}"
        f"{extra_note}\n"
        "VIBE-FIRST & CROSS-SHOT DIVERSITY RULES:\n"
        "- Every item MUST produce a distinctly different 85-135 word natural photographic prose prompt.\n"
        "- Sentence 1 of every item MUST anchor its own `era_medium_aesthetic`, `color_tone_optics`, and `lighting_mood` BEFORE mentioning the subject.\n"
        "- Preserve topic-invariant traits, exact cast count / detail-only crop, and background luminance/color family.\n"
        "- Vary opening phrasing, individual face/details, and micro-setting across shots; ZERO repetitive template phrasing.\n"
        "- ZERO key-value labels (`Era:`, `Pose:`), ZERO markdown, and end each prompt naturally with its aspect ratio and `no text, borders, or watermarks`.\n\n"
        "Output ONLY valid JSON:\n"
        '{"prompts": [{"index_num": 1, "prompt": "..."}]}\n\n'
        f"ITEMS ({len(compact_items)}):\n"
        + json.dumps(compact_items, ensure_ascii=False)
    )


def parse_fused_reverse_json(raw_text: str) -> Optional[Dict[str, Any]]:
    txt = str(raw_text or "").strip()
    if not txt:
        return None

    blocks: List[str] = []
    for m in re.finditer(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", txt, flags=re.IGNORECASE):
        blocks.append(m.group(1).strip())
    first_b = txt.find("{")
    last_b = txt.rfind("}")
    if first_b != -1 and last_b > first_b:
        blocks.append(txt[first_b : last_b + 1])

    for cand in reversed(blocks):
        parsed: Any = None
        try:
            parsed = json.loads(cand)
        except Exception:
            try:
                parsed = json.loads(re.sub(r",\s*([}\]])", r"\1", cand))
            except Exception:
                continue
        if not isinstance(parsed, dict):
            continue
        raw_prompt = str(parsed.get("prompt") or parsed.get("prompt_final") or "").strip()
        raw_dna = parsed.get("dna")
        clean_dna: Dict[str, str] = {}
        if isinstance(raw_dna, dict):
            for field in REVERSE_DNA_FIELDS:
                val = " ".join(str(raw_dna.get(field) or "").split()).strip()
                if val:
                    clean_dna[field] = val
        if len(raw_prompt) >= 25:
            return {
                "dna": clean_dna,
                "prompt": " ".join(raw_prompt.split()).strip(),
            }
    return None


def parse_batch_dna_mutation_json(raw_text: str) -> Dict[int, str]:
    return parse_batch_prompt_rewrite_json(raw_text)


def get_cached_reference_dna(ref_obj: Optional[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    if not isinstance(ref_obj, dict):
        return None
    meta = ref_obj.get("metadata") if isinstance(ref_obj.get("metadata"), dict) else {}
    cached = meta.get("reverse_dna")
    if not isinstance(cached, dict):
        return None
    if int(cached.get("schema_version") or 1) < REVERSE_DNA_SCHEMA_VERSION:
        return None
    ref_md5 = str(ref_obj.get("md5") or "").strip()
    cached_md5 = str(cached.get("md5") or "").strip()
    if ref_md5 and cached_md5 and ref_md5 != cached_md5:
        return None
    dna = cached.get("dna")
    if not isinstance(dna, dict) or len(dna) < 4:
        return None
    if not (
        str(dna.get("era_medium_aesthetic") or "").strip()
        or str(dna.get("color_tone_optics") or "").strip()
    ):
        return None
    return {k: str(dna[k]).strip() for k in REVERSE_DNA_FIELDS if str(dna.get(k) or "").strip()}


def _has_configured_vision_api_key(settings: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(settings, dict):
        return False
    return bool(
        str(settings.get("gemini_api_key") or "").strip()
        or str(settings.get("openai_api_key") or "").strip()
        or str(settings.get("metadata_api_key") or "").strip()
    )


def _run_llm_turn(
    *,
    engine_pref: str,
    prompt_text: str,
    image_path: Optional[str],
    settings: Dict[str, Any],
    cdp_port: Optional[int],
    timeout_sec: float,
    should_abort: Optional[Callable[[], bool]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> tuple[str, str]:
    """
    Executes a single reverse-prompt text/vision turn respecting engine preference:
    - `muse_cdp` (default): Muse CDP first -> automatic Vision/Small API fallback.
    - `muse_only`: Muse CDP strictly.
    - `vision_api`: Official Vision/Small API directly (fallback to Muse CDP only if API unavailable).
    Returns `(raw_text, source_label)`.
    """
    raw_text = ""
    source = "none"

    if engine_pref in ("muse_cdp", "muse_only") and cdp_port:
        try:
            raw_text = run_cdp_batch_text_turn_isolated(
                engine="muse",
                batch_prompt=prompt_text,
                cdp_port=cdp_port,
                timeout_sec=timeout_sec,
                reference_path=image_path,
                should_abort=should_abort,
            )
            if raw_text:
                source = "muse_cdp"
        except Exception as exc:
            logger.debug("Muse CDP reverse-prompt turn fallback: %s", exc)
            if log_fn:
                log_fn(f"Muse CDP reverse-prompt turn skipped: {exc}")

    if not raw_text and engine_pref in ("muse_cdp", "vision_api"):
        try:
            api_text = _invoke_small_metadata_model(
                settings=settings,
                prompt_text=prompt_text,
                image_path=image_path or "",
                use_vision=bool(image_path),
                log_fn=log_fn,
            )
            if api_text:
                raw_text = api_text
                source = "vision_api" if image_path else "small_model_api"
        except Exception as exc:
            logger.debug("Vision API reverse-prompt fallback error: %s", exc)
            if log_fn:
                log_fn(f"Vision API reverse-prompt error: {exc}")

    return raw_text, source


def reverse_prompt_single_turn(
    *,
    job: Dict[str, Any],
    generation: Dict[str, Any],
    ref_obj: Optional[Dict[str, Any]],
    settings: Optional[Dict[str, Any]] = None,
    cdp_port: Optional[int] = None,
    force_extract: bool = False,
    should_abort: Optional[Callable[[], bool]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    eff_settings = settings if settings is not None else db.get_settings(include_secrets=True)
    eff_cfg = normalize_reverse_prompt_config(job.get("reverse_prompt_config"))
    theme = str(job.get("theme") or "").strip()
    category = str(job.get("category") or "").strip()
    eff_rm = normalize_realism_mode(
        job.get("realism_mode"),
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )
    idx_num = int(generation.get("index_num") or 1)
    requested_ratio = str(generation.get("aspect_ratio") or job.get("aspect_ratio") or "1:1")
    shot_ratio = resolve_ref_matched_aspect_ratio(
        ref_obj,
        requested_ratio,
        match_ref_orientation=bool(eff_cfg.get("match_ref_orientation", True)),
    )
    turn_axes = generation.get("variation_axes") if isinstance(generation.get("variation_axes"), dict) else {}

    pref_slot = int(job.get("active_cdp_slot") or job.get("preferred_cdp_slot") or 0)
    target_port = int(cdp_port or get_preferred_online_cdp_port(preferred_slot=pref_slot) or 0) or None

    cached_dna = None if force_extract else get_cached_reference_dna(ref_obj)
    ref_path = str(ref_obj.get("file_path") or "") if isinstance(ref_obj, dict) else ""
    ref_id = int(ref_obj.get("id") or 0) if isinstance(ref_obj, dict) else 0
    ref_exists = bool(ref_path and Path(ref_path).exists())

    # Path A: No cached DNA -> 1 fused Vision turn extracting DNA + mutated prompt
    if cached_dna is None:
        if not ref_exists:
            return {"prompt_final": "", "dna": {}, "source": "none", "used_cache": False, "aspect_ratio": shot_ratio}
        instruction = build_fused_ref_to_prompt_instruction(
            theme=theme,
            category=category,
            aspect_ratio=shot_ratio,
            config=eff_cfg,
            turn_axes=turn_axes,
            variation_number=idx_num,
            realism_mode=eff_rm,
        )
        raw_text, source = _run_llm_turn(
            engine_pref=eff_cfg["engine"],
            prompt_text=instruction,
            image_path=ref_path,
            settings=eff_settings or {},
            cdp_port=target_port,
            timeout_sec=32.0,
            should_abort=should_abort,
            log_fn=log_fn,
        )
        parsed = parse_fused_reverse_json(raw_text)
        # Retry once on Muse CDP if attempt 1 returned empty/incomplete JSON
        if (
            not parsed
            and eff_cfg["engine"] in ("muse_cdp", "muse_only")
            and not (should_abort and should_abort())
        ):
            if log_fn:
                log_fn("Turn-0 Muse CDP returned empty/incomplete JSON (attempt 1/2) — retrying in fresh chat...")
            raw_text, source = _run_llm_turn(
                engine_pref="muse_only",
                prompt_text=instruction,
                image_path=ref_path,
                settings=eff_settings or {},
                cdp_port=target_port,
                timeout_sec=28.0,
                should_abort=should_abort,
                log_fn=log_fn,
            )
            parsed = parse_fused_reverse_json(raw_text)
        # If Muse returned unparseable output in `muse_cdp` mode, try Vision API fallback only when configured
        if (
            not parsed
            and eff_cfg["engine"] == "muse_cdp"
            and source in ("muse_cdp", "none")
            and _has_configured_vision_api_key(eff_settings)
        ):
            api_raw, api_src = _run_llm_turn(
                engine_pref="vision_api",
                prompt_text=instruction,
                image_path=ref_path,
                settings=eff_settings or {},
                cdp_port=None,
                timeout_sec=30.0,
                should_abort=should_abort,
                log_fn=log_fn,
            )
            parsed = parse_fused_reverse_json(api_raw)
            if parsed:
                source = api_src

        if not parsed:
            return {"prompt_final": "", "dna": {}, "source": "none", "used_cache": False, "aspect_ratio": shot_ratio}

        dna_out = parsed.get("dna") or {}
        if ref_id > 0 and len(dna_out) >= 4:
            db.update_reference_metadata(
                ref_id,
                {
                    "reverse_dna": {
                        "schema_version": REVERSE_DNA_SCHEMA_VERSION,
                        "md5": str(ref_obj.get("md5") or ""),
                        "dna": dna_out,
                        "source": source,
                        "extracted_at": now_iso(),
                    }
                },
            )
        clean_p = _ensure_prompt_footer(
            _sanitize_candid_prompt(parsed["prompt"], eff_rm),
            shot_ratio,
            idx_num,
        )
        return {
            "prompt_final": clean_p,
            "dna": dna_out,
            "source": source,
            "used_cache": False,
            "aspect_ratio": shot_ratio,
        }

    # Path B: Cached DNA available -> fast text-only mutation (zero image upload!)
    item_payload: Dict[str, Any] = {
        "index_num": idx_num,
        "aspect_ratio": shot_ratio,
        "dna": cached_dna,
    }
    if ref_id > 0:
        cur_gen_id = int(generation.get("id") or 0)
        prior_same_ref: List[str] = []
        for sib in job.get("generations") or []:
            if int(sib.get("id") or 0) == cur_gen_id:
                continue
            if int(sib.get("reference_id") or 0) != ref_id:
                continue
            sib_axes = sib.get("variation_axes") if isinstance(sib.get("variation_axes"), dict) else {}
            sib_p = str(sib.get("prompt_final") or "").strip()
            if sib_axes.get("reverse_prompt_ready") and sib_p and not sib_p.startswith("[Pending"):
                prior_same_ref.append(sib_p[:200])
                if len(prior_same_ref) >= 3:
                    break
        if prior_same_ref:
            item_payload["avoid_prior_prompts"] = prior_same_ref
    if eff_cfg["mix_variation_axes"]:
        item_payload["mix_axes"] = _collect_mix_axes(turn_axes)
    mutation_prompt = build_batch_dna_mutation_prompt(
        theme=theme,
        category=category,
        config=eff_cfg,
        items=[item_payload],
        realism_mode=eff_rm,
    )
    raw_text, source = _run_llm_turn(
        engine_pref=eff_cfg["engine"],
        prompt_text=mutation_prompt,
        image_path=None,
        settings=eff_settings or {},
        cdp_port=target_port,
        timeout_sec=28.0,
        should_abort=should_abort,
        log_fn=log_fn,
    )
    parsed_map = parse_batch_dna_mutation_json(raw_text)
    if (
        not parsed_map
        and eff_cfg["engine"] in ("muse_cdp", "muse_only")
        and not (should_abort and should_abort())
    ):
        if log_fn:
            log_fn("Turn-0 Muse CDP returned empty/incomplete JSON (attempt 1/2) — retrying in fresh chat...")
        raw_text, source = _run_llm_turn(
            engine_pref="muse_only",
            prompt_text=mutation_prompt,
            image_path=None,
            settings=eff_settings or {},
            cdp_port=target_port,
            timeout_sec=24.0,
            should_abort=should_abort,
            log_fn=log_fn,
        )
        parsed_map = parse_batch_dna_mutation_json(raw_text)
    if (
        not parsed_map
        and eff_cfg["engine"] == "muse_cdp"
        and source in ("muse_cdp", "none")
        and _has_configured_vision_api_key(eff_settings)
    ):
        api_raw, api_src = _run_llm_turn(
            engine_pref="vision_api",
            prompt_text=mutation_prompt,
            image_path=None,
            settings=eff_settings or {},
            cdp_port=None,
            timeout_sec=30.0,
            should_abort=should_abort,
            log_fn=log_fn,
        )
        parsed_map = parse_batch_dna_mutation_json(api_raw)
        if parsed_map:
            source = api_src

    mutated = parsed_map.get(idx_num) or (next(iter(parsed_map.values())) if parsed_map else "")
    if not mutated:
        return {"prompt_final": "", "dna": cached_dna, "source": "none", "used_cache": True, "aspect_ratio": shot_ratio}

    clean_p = _ensure_prompt_footer(
        _sanitize_candid_prompt(mutated, eff_rm),
        shot_ratio,
        idx_num,
    )
    return {
        "prompt_final": clean_p,
        "dna": cached_dna,
        "source": source,
        "used_cache": True,
        "aspect_ratio": shot_ratio,
    }


def build_job_reverse_prompts(
    *,
    job_id: int,
    force_extract: bool = False,
    re_mutate_only: bool = False,
    chunk_size: int = 12,
    cdp_port: Optional[int] = None,
    log_fn: Optional[Callable[[str], None]] = None,
    should_abort: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        return {"updated_count": 0, "total_candidates": 0, "cached_reused": 0, "errors": [f"Job #{job_id} not found"]}

    settings = db.get_settings(include_secrets=True)
    eff_cfg = normalize_reverse_prompt_config(job.get("reverse_prompt_config"))
    theme = str(job.get("theme") or "").strip()
    category = str(job.get("category") or "").strip()
    eff_rm = normalize_realism_mode(
        job.get("realism_mode"),
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )
    pref_slot = int(job.get("active_cdp_slot") or job.get("preferred_cdp_slot") or 0)
    target_port = int(cdp_port or get_preferred_online_cdp_port(preferred_slot=pref_slot) or 0) or None

    candidates = [
        g
        for g in (job.get("generations") or [])
        if str(g.get("status") or "") == "planned" and not bool(g.get("is_locked"))
    ]
    if not candidates:
        return {"updated_count": 0, "total_candidates": 0, "cached_reused": 0, "errors": []}

    needs_extract: List[Dict[str, Any]] = []
    can_batch_mutate: List[Dict[str, Any]] = []
    ref_cache_mem: Dict[int, Optional[Dict[str, Any]]] = {}

    for g in candidates:
        rid = int(g.get("reference_id") or 0)
        if rid <= 0:
            continue
        if rid not in ref_cache_mem:
            ref_cache_mem[rid] = db.get_reference(rid)
        ref_obj = ref_cache_mem[rid]
        has_dna = bool(get_cached_reference_dna(ref_obj))
        if re_mutate_only:
            if has_dna:
                can_batch_mutate.append(g)
            else:
                needs_extract.append(g)
        elif force_extract or not has_dna:
            needs_extract.append(g)
        else:
            can_batch_mutate.append(g)

    updated_count = 0
    cached_reused = 0
    errors: List[str] = []
    total_work = len(needs_extract) + len(can_batch_mutate)
    done_so_far = 0

    for g in needs_extract:
        if should_abort and should_abort():
            break
        rid = int(g.get("reference_id") or 0)
        idx_num = int(g.get("index_num") or 1)
        done_so_far += 1
        db.update_job(
            job_id,
            current_step=f"[Ref → Prompt] Extracting DNA & prompt #{idx_num} ({done_so_far}/{total_work})...",
        )
        ref_obj = db.get_reference(rid) if rid else None
        if not ref_obj:
            errors.append(f"Shot #{idx_num}: reference #{rid} missing.")
            continue
        res = reverse_prompt_single_turn(
            job=job,
            generation=g,
            ref_obj=ref_obj,
            settings=settings,
            cdp_port=target_port,
            force_extract=bool(force_extract and not re_mutate_only),
            should_abort=should_abort,
            log_fn=log_fn,
        )
        if res.get("prompt_final"):
            matched_ratio = str(res.get("aspect_ratio") or g.get("aspect_ratio") or job.get("aspect_ratio") or "1:1")
            cur_axes = dict(g.get("variation_axes") or {})
            cur_axes["reverse_prompt_ready"] = True
            cur_axes["reverse_prompt_source"] = str(res.get("source") or "muse_cdp")
            cur_axes["aspect_ratio"] = matched_ratio
            db.update_generation(
                int(g["id"]),
                prompt_final=res["prompt_final"],
                aspect_ratio=matched_ratio,
                variation_axes=cur_axes,
            )
            updated_count += 1
            if res.get("used_cache"):
                cached_reused += 1
            # Refresh in-memory ref cache so subsequent turns sharing this ref batch-mutate cleanly
            ref_cache_mem[rid] = db.get_reference(rid)
            db.log_activity(
                f"Ref → Prompt #{idx_num} (Ref #{rid}) ready via {res.get('source')}.",
                stage="PLANNER",
                job_id=job_id,
                generation_id=int(g["id"]),
            )
        else:
            errors.append(f"Shot #{idx_num} (Ref #{rid}): failed to extract prompt.")

    safe_chunk = max(1, min(20, int(chunk_size or 12)))
    for pos in range(0, len(can_batch_mutate), safe_chunk):
        if should_abort and should_abort():
            break
        chunk = can_batch_mutate[pos : pos + safe_chunk]
        payload_items: List[Dict[str, Any]] = []
        for g in chunk:
            rid = int(g.get("reference_id") or 0)
            ref_obj = ref_cache_mem.get(rid) or (db.get_reference(rid) if rid else None)
            dna = get_cached_reference_dna(ref_obj)
            if not dna:
                continue
            matched_ratio = resolve_ref_matched_aspect_ratio(
                ref_obj,
                str(g.get("aspect_ratio") or job.get("aspect_ratio") or "1:1"),
                match_ref_orientation=bool(eff_cfg.get("match_ref_orientation", True)),
            )
            item: Dict[str, Any] = {
                "index_num": int(g.get("index_num") or 1),
                "aspect_ratio": matched_ratio,
                "dna": dna,
            }
            if eff_cfg["mix_variation_axes"]:
                item["mix_axes"] = _collect_mix_axes(g.get("variation_axes"))
            payload_items.append(item)

        if not payload_items:
            continue

        done_so_far += len(chunk)
        db.update_job(
            job_id,
            current_step=f"[Ref → Prompt] Mutating cached DNA batch ({min(done_so_far, total_work)}/{total_work})...",
        )
        batch_prompt = build_batch_dna_mutation_prompt(
            theme=theme,
            category=category,
            config=eff_cfg,
            items=payload_items,
            realism_mode=eff_rm,
        )
        raw_text, source = _run_llm_turn(
            engine_pref=eff_cfg["engine"],
            prompt_text=batch_prompt,
            image_path=None,
            settings=settings or {},
            cdp_port=target_port,
            timeout_sec=45.0,
            should_abort=should_abort,
            log_fn=log_fn,
        )
        parsed_map = parse_batch_dna_mutation_json(raw_text)
        if (
            not parsed_map
            and eff_cfg["engine"] in ("muse_cdp", "muse_only")
            and not (should_abort and should_abort())
        ):
            if log_fn:
                log_fn("Turn-0 Muse CDP batch returned empty/incomplete JSON (attempt 1/2) — retrying in fresh chat...")
            raw_text, source = _run_llm_turn(
                engine_pref="muse_only",
                prompt_text=batch_prompt,
                image_path=None,
                settings=settings or {},
                cdp_port=target_port,
                timeout_sec=45.0,
                should_abort=should_abort,
                log_fn=log_fn,
            )
            parsed_map = parse_batch_dna_mutation_json(raw_text)
        if (
            not parsed_map
            and eff_cfg["engine"] == "muse_cdp"
            and source in ("muse_cdp", "none")
            and _has_configured_vision_api_key(settings)
        ):
            api_raw, api_src = _run_llm_turn(
                engine_pref="vision_api",
                prompt_text=batch_prompt,
                image_path=None,
                settings=settings or {},
                cdp_port=None,
                timeout_sec=40.0,
                should_abort=should_abort,
                log_fn=log_fn,
            )
            parsed_map = parse_batch_dna_mutation_json(api_raw)
            if parsed_map:
                source = api_src

        if not parsed_map:
            errors.append(f"Batch {pos // safe_chunk + 1}: could not obtain valid mutated JSON.")
            continue

        for g in chunk:
            idx_num = int(g.get("index_num") or 1)
            raw_p = parsed_map.get(idx_num)
            if not raw_p:
                continue
            rid = int(g.get("reference_id") or 0)
            ref_obj = ref_cache_mem.get(rid) or (db.get_reference(rid) if rid else None)
            shot_ratio = resolve_ref_matched_aspect_ratio(
                ref_obj,
                str(g.get("aspect_ratio") or job.get("aspect_ratio") or "1:1"),
                match_ref_orientation=bool(eff_cfg.get("match_ref_orientation", True)),
            )
            clean_p = _ensure_prompt_footer(
                _sanitize_candid_prompt(raw_p, eff_rm),
                shot_ratio,
                idx_num,
            )
            cur_axes = dict(g.get("variation_axes") or {})
            cur_axes["reverse_prompt_ready"] = True
            cur_axes["reverse_prompt_source"] = source
            cur_axes["aspect_ratio"] = shot_ratio
            db.update_generation(
                int(g["id"]),
                prompt_final=clean_p,
                aspect_ratio=shot_ratio,
                variation_axes=cur_axes,
            )
            updated_count += 1
            cached_reused += 1

    if updated_count > 0:
        sync_job_manifest(job_id, rewrite_all_sidecars=False)
    db.update_job(
        job_id,
        current_step=f"Ref → Prompt ready: {updated_count}/{len(candidates)} prompts updated ({cached_reused} from cached DNA).",
    )
    return {
        "updated_count": updated_count,
        "total_candidates": len(candidates),
        "cached_reused": cached_reused,
        "errors": errors,
    }


def batch_mutate_pending_cached_turns(
    *,
    job_id: int,
    cdp_port: Optional[int] = None,
    chunk_size: int = 12,
    should_abort: Optional[Callable[[], bool]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> int:
    """
    Fast Path-B batch pre-mutator called inside `JobRunner`:
    When >= 2 planned (non-locked) `ref_to_prompt` shots share references whose DNA is already
    cached, mutates all of them in 1 single text-only LLM call (with `avoid_prior_prompts` from
    earlier ready sibling shots) instead of paying 9-10s sequentially per shot.
    """
    job = db.get_job(job_id)
    if not job or str(job.get("reference_mode") or "") != "ref_to_prompt":
        return 0

    all_gens = job.get("generations") or []
    ref_cache_mem: Dict[int, Optional[Dict[str, Any]]] = {}
    dna_by_ref: Dict[int, Dict[str, str]] = {}
    prior_by_ref: Dict[int, List[str]] = {}
    pending_cached: List[Dict[str, Any]] = []

    for g in all_gens:
        rid = int(g.get("reference_id") or 0)
        if rid <= 0:
            continue
        axes = g.get("variation_axes") if isinstance(g.get("variation_axes"), dict) else {}
        p_txt = str(g.get("prompt_final") or "").strip()
        if axes.get("reverse_prompt_ready") and p_txt and not p_txt.startswith("[Pending"):
            prior_by_ref.setdefault(rid, []).append(p_txt[:200])
            continue
        if str(g.get("status") or "") != "planned" or bool(g.get("is_locked")):
            continue
        if rid not in ref_cache_mem:
            robj = db.get_reference(rid)
            ref_cache_mem[rid] = robj
            cached = get_cached_reference_dna(robj)
            if cached:
                dna_by_ref[rid] = cached
        if rid in dna_by_ref:
            pending_cached.append(g)

    if len(pending_cached) < 2:
        return 0

    settings = db.get_settings(include_secrets=True)
    eff_cfg = normalize_reverse_prompt_config(job.get("reverse_prompt_config"))
    theme = str(job.get("theme") or "").strip()
    category = str(job.get("category") or "").strip()
    eff_rm = normalize_realism_mode(
        job.get("realism_mode"),
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )
    pref_slot = int(job.get("active_cdp_slot") or job.get("preferred_cdp_slot") or 0)
    target_port = int(cdp_port or get_preferred_online_cdp_port(preferred_slot=pref_slot) or 0) or None

    updated_count = 0
    safe_chunk = max(2, min(20, int(chunk_size or 12)))
    for pos in range(0, len(pending_cached), safe_chunk):
        if should_abort and should_abort():
            break
        chunk = pending_cached[pos : pos + safe_chunk]
        payload_items: List[Dict[str, Any]] = []
        for g in chunk:
            rid = int(g.get("reference_id") or 0)
            shot_ratio = resolve_ref_matched_aspect_ratio(
                ref_cache_mem.get(rid),
                str(g.get("aspect_ratio") or job.get("aspect_ratio") or "1:1"),
                match_ref_orientation=bool(eff_cfg.get("match_ref_orientation", True)),
            )
            item: Dict[str, Any] = {
                "index_num": int(g.get("index_num") or 1),
                "aspect_ratio": shot_ratio,
                "dna": dna_by_ref[rid],
            }
            avoids = prior_by_ref.get(rid) or []
            if avoids:
                item["avoid_prior_prompts"] = avoids[:3]
            if eff_cfg["mix_variation_axes"]:
                item["mix_axes"] = _collect_mix_axes(g.get("variation_axes"))
            payload_items.append(item)

        batch_prompt = build_batch_dna_mutation_prompt(
            theme=theme,
            category=category,
            config=eff_cfg,
            items=payload_items,
            realism_mode=eff_rm,
        )
        raw_text, source = _run_llm_turn(
            engine_pref=eff_cfg["engine"],
            prompt_text=batch_prompt,
            image_path=None,
            settings=settings or {},
            cdp_port=target_port,
            timeout_sec=45.0,
            should_abort=should_abort,
            log_fn=log_fn,
        )
        parsed_map = parse_batch_dna_mutation_json(raw_text)
        if (
            not parsed_map
            and eff_cfg["engine"] in ("muse_cdp", "muse_only")
            and not (should_abort and should_abort())
        ):
            raw_text, source = _run_llm_turn(
                engine_pref="muse_only",
                prompt_text=batch_prompt,
                image_path=None,
                settings=settings or {},
                cdp_port=target_port,
                timeout_sec=45.0,
                should_abort=should_abort,
                log_fn=log_fn,
            )
            parsed_map = parse_batch_dna_mutation_json(raw_text)
        if (
            not parsed_map
            and eff_cfg["engine"] == "muse_cdp"
            and source in ("muse_cdp", "none")
            and _has_configured_vision_api_key(settings)
        ):
            api_raw, api_src = _run_llm_turn(
                engine_pref="vision_api",
                prompt_text=batch_prompt,
                image_path=None,
                settings=settings or {},
                cdp_port=None,
                timeout_sec=40.0,
                should_abort=should_abort,
                log_fn=log_fn,
            )
            parsed_map = parse_batch_dna_mutation_json(api_raw)
            if parsed_map:
                source = api_src

        if not parsed_map:
            continue

        chunk_updated = 0
        for g in chunk:
            idx_num = int(g.get("index_num") or 1)
            raw_p = parsed_map.get(idx_num)
            if not raw_p:
                continue
            rid = int(g.get("reference_id") or 0)
            shot_ratio = resolve_ref_matched_aspect_ratio(
                ref_cache_mem.get(rid),
                str(g.get("aspect_ratio") or job.get("aspect_ratio") or "1:1"),
                match_ref_orientation=bool(eff_cfg.get("match_ref_orientation", True)),
            )
            clean_p = _ensure_prompt_footer(
                _sanitize_candid_prompt(raw_p, eff_rm),
                shot_ratio,
                idx_num,
            )
            cur_axes = dict(g.get("variation_axes") or {})
            cur_axes["reverse_prompt_ready"] = True
            cur_axes["reverse_prompt_source"] = f"{source}_batch"
            cur_axes["aspect_ratio"] = shot_ratio
            db.update_generation(
                int(g["id"]),
                prompt_final=clean_p,
                aspect_ratio=shot_ratio,
                variation_axes=cur_axes,
            )
            prior_by_ref.setdefault(rid, []).append(clean_p[:200])
            updated_count += 1
            chunk_updated += 1

        if log_fn and chunk_updated > 0:
            log_fn(
                f"Batch Path-B mutated {chunk_updated} shot(s) from cached DNA in 1 call via {source}."
            )

    return updated_count
