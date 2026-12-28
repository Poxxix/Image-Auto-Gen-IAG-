import base64
import hashlib
import json
import math
from pathlib import Path
import random
import re
import time
from typing import Any, Callable, Dict, List, Optional
import requests

from config import (
    AI_ENGINES,
    ASPECT_RATIOS,
    DEFAULT_REFERENCE_PROFILES,
    PROVIDER_MODELS,
    STUDIO_PRESETS,
    get_effective_reference_profiles,
    get_recommended_realism_mode_for_category,
    normalize_aspect_ratio_weights,
    normalize_carrier_override,
    normalize_realism_mode,
    normalize_reference_strength,
    normalize_subject_focus,
    normalize_subject_focus_weights,
)
from database.db_manager import db
from modules.app_logging import logger
from modules.reference_sources.image_utils import inspect_image_bytes

DEFAULT_CAMERA_ANGLES = [
    "Three-quarter hero angle focusing on primary subject details",
    "Top-down 90-degree overhead perspective",
    "Low-angle heroic perspective emphasizing form and scale",
    "Intimate macro close-up highlighting fine surface texture and craft",
    "Wide environmental establishing frame with clean depth",
    "Soft eye-level framing with shallow depth of field",
    "Angled profile view with crisp background separation",
    "Symmetrical central-axis perspective",
]

DEFAULT_LIGHTING = [
    "Soft diffused natural light with gentle highlights",
    "Warm golden-hour directional light with luminous tones",
    "High-contrast dramatic key light with sculpted shadows",
    "Crisp studio rim lighting emphasizing silhouette and contour",
    "Bright airy ambient illumination with soft shadow roll-off",
    "Atmospheric twilight glow balanced with warm accent light",
    "Backlit translucent glow highlighting edges and depth",
    "Clean balanced directional light emphasizing texture",
]

DEFAULT_COMPOSITIONS = [
    "Centered hero framing with clean negative space",
    "Rule-of-thirds placement with balanced visual weight",
    "Layered foreground-to-background depth with soft bokeh",
    "Dynamic diagonal arrangement across the frame",
    "Tight detail crop emphasizing form and focal motif",
    "Symmetrical editorial balance with clean geometry",
    "Wide contextual framing anchoring subject in its environment",
    "Asymmetrical gallery framing with strong leading lines",
]

DEFAULT_ATMOSPHERES = [
    "Authentic environment tailored naturally to the core subject",
    "Clean minimalist backdrop with subtle tonal depth",
    "Warm atmospheric setting with rich environmental storytelling",
    "Crisp high-clarity setting emphasizing subject presence",
    "Moody cinematic ambiance with subtle depth and texture",
    "Vibrant natural surroundings complementing the theme palette",
    "Refined curated space with harmonious contextual details",
    "Serene atmospheric sanctuary with soft ambient reflections",
]

DEFAULT_COLOR_PALETTES = [
    "Chalk white, muted sage green, and warm raw linen",
    "Warm oat cream, terracotta clay, and faded charcoal",
    "Pale dusty blue, weathered stone grey, and soft ivory",
    "Muted buttercream, olive moss, and aged driftwood",
    "Deep espresso brown, warm taupe, and bone white",
    "Sun-washed blush clay, soft ochre, and natural travertine",
]

DEFAULT_SURFACE_MEDIUMS = [
    "Unedited 35mm natural daylight film photograph with subtle grain",
    "Matte hand-painted gouache on textured cold-press cotton paper",
    "Seamless flat scan of tactile handmade natural-fiber paper",
    "Quiet candid indoor daylight snapshot on matte plaster surface",
    "Delicate botanical ink-and-wash study on warm unbleached rag paper",
    "Soft natural-light still life against unbleached linen weave",
]

# Carrier-Safe Motif & Internal Layout Axes (used when Preset is OFF in Reference Mode: `preset_id == 'reference_adaptive'`)
REFERENCE_SAFE_COMPOSITIONS = [
    "Re-arranged primary motif silhouette with balanced asymmetrical flow",
    "Fresh central focal structure with clean breathing margins",
    "Redesigned secondary ornament placement and organic visual rhythm",
    "Shifted focal weight with varied element scale and spacing",
    "Diagonal motif movement with fresh contour and negative-space balance",
    "Restructured motif proportions and refined internal detail hierarchy",
    "Alternating compact and open detail clusters within original framing",
    "Fresh geometric and organic curve variation across the core design",
]

REFERENCE_SAFE_TONAL_LIGHTING = [
    "Consistent illumination and shading fidelity matching the reference surface",
    "Refined tonal contrast between crisp linework and soft midtone gradients",
    "Subtle highlight and shadow balance faithful to the reference medium",
    "Clean micro-detail clarity with natural, unforced tonal roll-off",
    "Delicate stipple, wash, or smooth shading depth matching the reference",
    "Crisp edge definition paired with soft transitional shading",
]

REFERENCE_SAFE_MOTIF_VARIATIONS = [
    "Invent new primary shape contours, element count, and fine ornament details",
    "Replace the exact reference pattern with a fresh sibling design in the same craft",
    "Vary line weight, curvature, and decorative accents while keeping the same medium",
    "Create a distinct companion motif with new symmetry and focal sub-elements",
    "Redraw the core subject with fresh proportions, posture, and detail placement",
    "Introduce new structural branching and secondary micro-motifs in the same style",
]

REFERENCE_ADAPTIVE_PRESET_ID = "reference_adaptive"


DEFAULT_ENABLED_AXES: Dict[str, bool] = {
    "camera_angles": True,
    "compositions": True,
    "lighting": True,
    "atmospheres": True,
    "color_palettes": False,
    "surface_mediums": False,
    "custom_axis": False,
    "custom_axis_2": False,
}

DEFAULT_ENABLED_FIXED: Dict[str, bool] = {
    "subject": True,
    "style": True,
    "color_palette": True,
    "brand_mood": True,
}

MICRO_VARIATION_NUANCES = [
    "natural focal emphasis",
    "subtle tonal contrast",
    "balanced spatial rhythm",
    "rich fine surface detail",
    "soft organic transition",
    "crisp foreground separation",
    "quiet atmospheric depth",
    "refined edge delineation",
    "fresh visual cadence",
    "articulate micro-texture",
]


def _clean_list(items: Any, fallback: List[str]) -> List[str]:
    if isinstance(items, list):
        cleaned = [str(x).strip() for x in items if str(x).strip()]
        if cleaned:
            return cleaned
    elif isinstance(items, str) and items.strip():
        parts = [p.strip() for p in items.replace("\n", ";").split(";") if p.strip()]
        if parts:
            return parts
    return list(fallback)


def normalize_enabled_axes(
    raw_enabled: Any = None,
    preset_enabled: Any = None,
    has_custom_pool: bool = False,
    has_custom_pool_2: bool = False,
    has_color_palettes: bool = False,
    has_surface_mediums: bool = False,
) -> Dict[str, bool]:
    out = dict(DEFAULT_ENABLED_AXES)
    for src in (preset_enabled, raw_enabled):
        if isinstance(src, dict):
            for k in (
                "camera_angles",
                "compositions",
                "lighting",
                "atmospheres",
                "color_palettes",
                "surface_mediums",
                "custom_axis",
                "custom_axis_2",
            ):
                if k in src and src[k] is not None:
                    out[k] = bool(src[k])
    if not raw_enabled and not preset_enabled:
        if has_custom_pool:
            out["custom_axis"] = True
        if has_custom_pool_2:
            out["custom_axis_2"] = True
        if has_color_palettes:
            out["color_palettes"] = True
        if has_surface_mediums:
            out["surface_mediums"] = True
    return out


def normalize_enabled_fixed(raw_fixed: Optional[Dict[str, Any]] = None) -> Dict[str, bool]:
    out = dict(DEFAULT_ENABLED_FIXED)
    if isinstance(raw_fixed, dict) and isinstance(raw_fixed.get("enabled_fixed"), dict):
        src = raw_fixed["enabled_fixed"]
        for k in ("subject", "style", "color_palette", "brand_mood"):
            if k in src and src[k] is not None:
                out[k] = bool(src[k])
    return out


TupleAxesFixed = tuple[Dict[str, Any], Dict[str, Any]]


def _load_active_ref_profile(reference_strength: str = "balanced") -> Dict[str, Any]:
    mode = normalize_reference_strength(reference_strength, default="balanced")
    try:
        settings = db.get_settings(include_secrets=False)
        profiles = get_effective_reference_profiles(settings.get("reference_mode_profiles"))
        return profiles.get(mode) or DEFAULT_REFERENCE_PROFILES["balanced"]
    except Exception:
        return DEFAULT_REFERENCE_PROFILES.get(mode) or DEFAULT_REFERENCE_PROFILES["balanced"]


def resolve_axes_and_fixed(
    preset_id: str = "",
    fixed_elements: Optional[Dict[str, Any]] = None,
    variation_axes: Optional[Dict[str, Any]] = None,
    reference_mode: str = "prompt_only",
    reference_strength: str = "balanced",
) -> TupleAxesFixed:
    norm_preset_id = (preset_id or "").strip()
    is_ref_adaptive = norm_preset_id == REFERENCE_ADAPTIVE_PRESET_ID or (
        not norm_preset_id and (reference_mode or "prompt_only") not in ("prompt_only", "ref_to_prompt")
    )

    if is_ref_adaptive:
        prof = _load_active_ref_profile(reference_strength)
        base_fixed: Dict[str, Any] = {
            "subject": "",
            "style": "",
            "color_palette": "",
            "brand_mood": "",
            "enabled_fixed": {
                "subject": False,
                "style": False,
                "color_palette": False,
                "brand_mood": False,
            },
        }
        if isinstance(fixed_elements, dict):
            raw_ef = fixed_elements.get("enabled_fixed")
            for k in ("subject", "style", "color_palette", "brand_mood"):
                if k in fixed_elements and fixed_elements[k] is not None:
                    val = str(fixed_elements.get(k) or "").strip()
                    base_fixed[k] = val
                    if isinstance(raw_ef, dict) and k in raw_ef:
                        base_fixed["enabled_fixed"][k] = bool(raw_ef[k])
                    else:
                        base_fixed["enabled_fixed"][k] = bool(val)
                elif isinstance(raw_ef, dict) and k in raw_ef:
                    base_fixed["enabled_fixed"][k] = bool(raw_ef[k])

        raw_axes = variation_axes or {}
        adaptive_default_enabled: Dict[str, bool] = {
            "camera_angles": False,
            "compositions": True,
            "lighting": True,
            "atmospheres": False,
            "color_palettes": False,
            "surface_mediums": False,
            "custom_axis": True,
            "custom_axis_2": False,
        }
        custom_pool_2 = _clean_list(raw_axes.get("custom_axis_2"), [])
        custom_label_2 = str(
            raw_axes.get("custom_axis_2_label") or "Custom Variation Axis 2"
        ).strip() or "Custom Variation Axis 2"
        enabled_axes = normalize_enabled_axes(
            raw_enabled=raw_axes.get("enabled_axes"),
            preset_enabled=adaptive_default_enabled,
            has_custom_pool=True,
            has_custom_pool_2=bool(custom_pool_2),
        )
        custom_pool = _clean_list(
            raw_axes.get("custom_axis"),
            prof.get("custom_axis") or REFERENCE_SAFE_MOTIF_VARIATIONS,
        )
        custom_label = (
            str(raw_axes.get("custom_axis_label") or "").strip()
            or str(prof.get("custom_axis_label") or "Motif redesign")
        )
        resolved_axes: Dict[str, Any] = {
            "camera_angles": _clean_list(
                raw_axes.get("camera_angles"),
                ["Maintain the exact viewing angle and framing scale of the reference image"],
            ),
            "lighting": _clean_list(
                raw_axes.get("lighting"),
                prof.get("lighting") or REFERENCE_SAFE_TONAL_LIGHTING,
            ),
            "compositions": _clean_list(
                raw_axes.get("compositions"),
                prof.get("compositions") or REFERENCE_SAFE_COMPOSITIONS,
            ),
            "atmospheres": _clean_list(
                raw_axes.get("atmospheres"),
                ["Preserve the exact surface medium and background carrier of the reference image"],
            ),
            "color_palettes": _clean_list(
                raw_axes.get("color_palettes"),
                DEFAULT_COLOR_PALETTES,
            ),
            "surface_mediums": _clean_list(
                raw_axes.get("surface_mediums"),
                DEFAULT_SURFACE_MEDIUMS,
            ),
            "custom_axis": custom_pool,
            "custom_axis_label": custom_label,
            "custom_axis_2": custom_pool_2,
            "custom_axis_2_label": custom_label_2,
            "enabled_axes": enabled_axes,
        }
        return base_fixed, resolved_axes

    preset = next((p for p in STUDIO_PRESETS if p["id"] == norm_preset_id), None)
    base_fixed = dict(preset["fixed_elements"]) if preset else {
        "subject": "",
        "style": "High-end editorial photography, natural tonal range, crisp micro-detail",
        "color_palette": "Balanced natural neutrals, warm highlights, deep graphite shadows",
        "brand_mood": "Refined, calm, authentic visual storytelling",
    }
    if isinstance(fixed_elements, dict):
        for k, v in fixed_elements.items():
            if k == "enabled_fixed" and isinstance(v, dict):
                base_fixed["enabled_fixed"] = normalize_enabled_fixed({"enabled_fixed": v})
            elif k in ("subject", "style", "color_palette", "brand_mood") and v is not None:
                base_fixed[k] = str(v).strip()
    if "enabled_fixed" not in base_fixed:
        base_fixed["enabled_fixed"] = normalize_enabled_fixed(fixed_elements)

    preset_axes = preset["variation_axes"] if preset else {}
    raw_axes = variation_axes or {}

    custom_pool = _clean_list(
        raw_axes.get("custom_axis") if "custom_axis" in raw_axes else preset_axes.get("custom_axis"),
        [],
    )
    custom_label = str(
        raw_axes.get("custom_axis_label")
        or preset_axes.get("custom_axis_label")
        or "Custom Variation Axis"
    ).strip() or "Custom Variation Axis"
    custom_pool_2 = _clean_list(
        raw_axes.get("custom_axis_2") if "custom_axis_2" in raw_axes else preset_axes.get("custom_axis_2"),
        [],
    )
    custom_label_2 = str(
        raw_axes.get("custom_axis_2_label")
        or preset_axes.get("custom_axis_2_label")
        or "Custom Variation Axis 2"
    ).strip() or "Custom Variation Axis 2"

    has_palettes_in_input = bool(
        _clean_list(raw_axes.get("color_palettes") if "color_palettes" in raw_axes else preset_axes.get("color_palettes"), [])
    )
    has_mediums_in_input = bool(
        _clean_list(raw_axes.get("surface_mediums") if "surface_mediums" in raw_axes else preset_axes.get("surface_mediums"), [])
    )
    enabled_axes = normalize_enabled_axes(
        raw_enabled=raw_axes.get("enabled_axes"),
        preset_enabled=preset_axes.get("enabled_axes"),
        has_custom_pool=bool(custom_pool),
        has_custom_pool_2=bool(custom_pool_2),
        has_color_palettes=has_palettes_in_input,
        has_surface_mediums=has_mediums_in_input,
    )

    def _resolve_axis_pool(axis_key: str, fallback_pool: List[str]) -> List[str]:
        if axis_key in raw_axes and isinstance(raw_axes.get(axis_key), list):
            explicit_items = [str(x).strip() for x in raw_axes[axis_key] if str(x).strip()]
            if explicit_items or not enabled_axes.get(axis_key, True):
                return explicit_items
        return _clean_list(preset_axes.get(axis_key), fallback_pool)

    resolved_axes: Dict[str, Any] = {
        "camera_angles": _resolve_axis_pool("camera_angles", DEFAULT_CAMERA_ANGLES),
        "lighting": _resolve_axis_pool("lighting", DEFAULT_LIGHTING),
        "compositions": _resolve_axis_pool("compositions", DEFAULT_COMPOSITIONS),
        "atmospheres": _resolve_axis_pool("atmospheres", DEFAULT_ATMOSPHERES),
        "color_palettes": _resolve_axis_pool("color_palettes", DEFAULT_COLOR_PALETTES),
        "surface_mediums": _resolve_axis_pool("surface_mediums", DEFAULT_SURFACE_MEDIUMS),
        "custom_axis": custom_pool,
        "custom_axis_label": custom_label,
        "custom_axis_2": custom_pool_2,
        "custom_axis_2_label": custom_label_2,
        "enabled_axes": enabled_axes,
    }
    return base_fixed, resolved_axes


_GENERIC_DEFAULT_STYLE_SNIPPETS = (
    "high-resolution editorial photography, crisp focus, authentic texture",
    "high-end editorial photography, natural tonal range, crisp micro-detail",
    "harmonious tones faithful to the theme and reference",
    "balanced natural neutrals, warm highlights, deep graphite shadows",
    "refined, clean, cohesive visual storytelling",
    "refined, calm, authentic visual storytelling",
)


def _scrub_reference_mentions(text: str, theme: str = "") -> str:
    """Removes dangling 'supplied/attached reference image' clauses when running without an attachment."""
    s = str(text or "").strip()
    if not s:
        return ""
    repl_subject = f"the {theme.strip()}" if theme.strip() else "the subject"
    s = re.sub(
        r"\bguided by the (?:supplied|attached|provided) reference(?: image)?\b",
        f"for {repl_subject}",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"\b(?:from|in|of) the (?:supplied|attached|provided )?reference(?: image)?\b",
        f"for {repl_subject}",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"\bthe reference's\b",
        "the core",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"\s+and\s+(?:the\s+)?reference\b",
        "",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"\bas the reference suggests\b",
        "naturally",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r"\s{2,}", " ", s).strip(" ,;.")
    return s


def _compact_prompt_clause(
    text: str,
    max_words: int = 22,
    *,
    has_reference: bool = False,
    theme: str = "",
) -> str:
    """
    Trims verbose meta-instructions and caps word count cleanly at sentence/clause boundaries
    so final image prompts stay inside the 70-115 word sweet spot without contradictions.
    """
    s = " ".join(str(text or "").split()).strip()
    if not s:
        return ""
    if not has_reference:
        s = _scrub_reference_mentions(s, theme=theme)

    # Drop verbose meta-talk sentences that dilute image model attention
    sentences = [seg.strip() for seg in re.split(r"(?<=[.!?])\s+", s) if seg.strip()]
    kept: List[str] = []
    meta_noise_patterns = (
        "use the selected variations to explore",
        "adapt each variation to the subject",
        "create a cohesive series of",
        "let the selected mark-making treatment influence",
        "without imposing a separate stylistic theme",
        "easy to read at thumbnail size",
    )
    if has_reference:
        # Reference role header already governs how the reference subject/style/carrier is used
        meta_noise_patterns = meta_noise_patterns + (
            "preserve the reference",
            "carry over the reference",
            "interpret the reference",
            "derive the tonal range",
            "follow the reference",
            "taking cues from its",
            "present the artwork",
            "show the finished drawing",
        )

    for sent in sentences:
        low = sent.lower()
        if any(pat in low for pat in meta_noise_patterns):
            continue
        kept.append(sent.rstrip("."))

    merged = ". ".join(kept).strip(" .")
    if not merged:
        return ""

    words = merged.split()
    if len(words) <= max_words:
        return merged

    clipped = " ".join(words[:max_words]).rstrip(" ,;:-")
    # Remove trailing dangling prepositions/conjunctions/modifiers
    dangling = {
        "and", "or", "with", "in", "on", "of", "to", "for", "from", "by",
        "the", "a", "an", "while", "so", "soft", "added",
        "at", "near", "under", "over", "into", "onto", "through", "across",
        "behind", "beside", "around", "during", "late", "early", "very",
        "quite", "featuring", "showing", "capturing", "highlighting",
        "against", "between", "within", "without", "beneath", "above",
        "below", "along", "toward", "towards", "its", "their", "as",
    }
    while clipped and clipped.split()[-1].lower().strip(",;:-") in dangling:
        parts = clipped.split()[:-1]
        if not parts:
            break
        clipped = " ".join(parts).rstrip(" ,;:-")
    return clipped


def _build_carrier_clause(ref_mode: str, carrier_override: str) -> str:
    co = normalize_carrier_override(carrier_override, default="auto")
    if co == "flat_2d":
        return (
            "render strictly as a clean flat 2D illustration/flash sheet on plain paper or artboard "
            "(never place on human skin, body parts, or 3D room scenes, even if the reference is a real photo)"
        )
    if co == "in_situ":
        return (
            "render naturally applied in real life / on real human skin, nails, or physical object in-situ "
            "(never flatten into a 2D paper sheet, even if the reference is a flat drawing)"
        )
    if ref_mode == "subject_keep":
        return "its exact surface carrier (flat 2D sheet stays flat on paper; on-skin or real photo stays on-skin/in-situ)"
    if ref_mode == "balanced":
        return (
            "exact surface carrier (if flat 2D flash/art, keep flat on paper—never place on skin/3D; "
            "if on skin/nails/object, keep on-skin/in-situ—never flatten to paper)"
        )
    if ref_mode == "fashion_vibe":
        return "matching camera framing (mirror/flash candid stays candid; studio lookbook stays editorial)"
    if ref_mode == "character_lock":
        return "preserving subject fidelity and realistic material rendering"
    if ref_mode == "layout_map":
        return "matching the reference's framing plane (flat graphic stays 2D; depth photo stays 3D)"
    return "freely staging a fresh scene medium"


_REAL_WORLD_TRAP_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    (
        r"\b(?:the\s+)?(?:very\s+)?(?:deepest\s+point\s+of\s+the\s+)?3d\s+void\b",
        "trompe-l'oeil drop-shadow shading",
    ),
    (
        r"\b(?:carved|hollow|sunken|excavated)\s+(?:3d\s+)?(?:void|cavity|hole|chasm|pit)(?:\s+in(?:to)?\s+(?:human\s+)?(?:skin|flesh))?\b",
        "flat shaded illusion on intact skin",
    ),
    (
        r"\bembedded\s+(?:deep\s+)?in(?:to)?\s+(?:human\s+)?(?:skin|flesh)\b",
        "tattooed into intact human skin",
    ),
    (
        r"\braised\s+(?:3d\s+)?(?:metallic|metal|gold|chrome|silver)(?:\s+filigree)?(?:\s+surface|\s+relief)?\b",
        "flat shaded ink linework",
    ),
    (r"\bsurface\s+topography\b", "natural skin grain"),
    (r"\b3d\s+illusion\s+tattoo\b", "flat trompe-l'oeil shaded tattoo"),
    (
        r"\b(?:floating|popping|rising|leaping|protruding)\s+(?:physically\s+)?(?:off|out\s+of|above)\s+the\s+(?:page|paper|sketchbook|canvas)\b",
        "shaded with flat 2D anamorphic depth on the paper",
    ),
    (r"\bhyper[- ]?realistic\b", "authentic real-life"),
    (r"\bphotorealistic\s+cgi\b", "natural photograph"),
    (r"\bultra[- ]?(?:sharp|crisp|clean|detailed|hd)\b", "natural"),
    (r"\brazor[- ]?sharp\b", "clear"),
    (r"\b(?:extreme|ultra[- ]?shallow|shallow)\s+depth\s+of\s+field\b", "natural lens focus"),
    (r"\b(?:creamy\s+|heavy\s+)?bokeh\b", "natural background falloff"),
    (r"\bdirectional\s+studio\s+lighting\b", "natural ambient light"),
    (r"\bdramatic\s+studio\s+(?:rim\s+|key\s+|spot)?lighting\b", "natural side light"),
    (
        r"\b(?:4k\s+retinal\s+clarity|8k|uhd|hdr|octane\s+render|unreal\s+engine|ray[- ]?traced|cgi)\b",
        "",
    ),
    (
        r"\b(?:soft\s+)?iridescent\s+prism\s+glow\b",
        "soft natural daylight",
    ),
    (
        r"\b(?:subtle\s+ambient\s+)?aurora\s+backlight\b",
        "even ambient daylight",
    ),
    (
        r"\bluminous\s+opal\s+rim\s+glow\b",
        "gentle natural edge light",
    ),
    (
        r"\bliquid\s+pearl\s+glass\s+waves\b",
        "subtle matte surface texture",
    ),
    (
        r"\bsilky\s+gradient\s+transitions\b",
        "natural tonal roll-off",
    ),
    (r"\bdreamy\b", "quiet"),
    (
        r"\b(?:surreal|ethereal|mystical|magical|bioluminescent|otherworldly|artisanal\s+precision|masterpiece|airbrushed)\b",
        "",
    ),
)

_STUDIO_CLEAN_TRAP_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    (r"\b(?:the\s+)?(?:very\s+)?(?:deepest\s+point\s+of\s+the\s+)?3d\s+void\b", "focal depth"),
    (r"\bembedded\s+(?:deep\s+)?in(?:to)?\s+(?:human\s+)?(?:skin|flesh)\b", "applied on skin"),
    (r"\b(?:8k|octane\s+render|unreal\s+engine|ray[- ]?traced)\b", ""),
)


def sanitize_ai_slop_terms(text: str, realism_mode: str = "real_world") -> str:
    """
    Structure 1 De-Slop Sanitizer:
    Strips or translates CGI/fantasy buzzwords (`hyper-realistic`, `3D void`, `embedded in skin`,
    `raised metallic filigree`, `surreal`, `extreme depth of field`, `8k`) into grounded real-world
    terms when `realism_mode` is `real_world` (or light cleanup in `studio_clean`).
    Leaves `creative_fantasy` 100% untouched.
    """
    s = str(text or "").strip()
    if not s:
        return ""
    rm = normalize_realism_mode(realism_mode, default="real_world")
    if rm == "creative_fantasy":
        return s

    rules = _REAL_WORLD_TRAP_REPLACEMENTS if rm == "real_world" else _STUDIO_CLEAN_TRAP_REPLACEMENTS
    for pattern, repl in rules:
        s = re.sub(pattern, repl, s, flags=re.IGNORECASE)

    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s*,\s*,+", ", ", s)
    s = re.sub(r"\s*;\s*;+", "; ", s)
    s = re.sub(r"(?:^|(?<=[.;,]))\s*[,;]+\s*", " ", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" ,;-")
    return s


def _build_craft_physics_clause(
    theme: str,
    category: str = "",
    realism_mode: str = "real_world",
    has_reference: bool = False,
    carrier_override: str = "auto",
    variation_number: int = 1,
) -> str:
    """
    Structure 2 Craft Physics & Reference Reality Grounding Engine (~12-20 words):
    Enforces real-world material physics per craft domain (flat dermal ink in skin pores for Tattoos,
    flat graphite/pigment in paper tooth for Art, wearable gel on natural 5-finger hands for Nail,
    candid 35mm/smartphone optics & sewable fabric for Fashion/Photo) and grounds synthetic reference traits.
    """
    rm = normalize_realism_mode(
        realism_mode,
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )
    if rm == "creative_fantasy":
        return ""
    v_slot = abs(int(variation_number or 1) - 1) % 3
    if rm == "studio_clean":
        if has_reference:
            return "Material finish: clean physical textures and natural highlight roll-off without plastic CGI sheen."
        variants = (
            "Crisp tactile surface detail with natural highlight roll-off, zero plastic CGI sheen.",
            "Honest material grain and smooth tonal depth without synthetic render gloss.",
            "Clean physical textures and believable light transition, free of 3D plastic polish.",
        )
        return variants[v_slot]

    comb = f"{category} {theme}".lower()
    cat_low = (category or "").strip().lower()
    co = normalize_carrier_override(carrier_override, default="auto")
    ref_ground = "ground input into " if has_reference else ""

    # 1. Tattoos (including trap themes like "3D Tattoo", "Metallic Tattoo")
    if cat_low == "tattoos" or any(
        kw in comb for kw in ("tattoo", "inked", "hình xăm", "flash sheet")
    ):
        if co == "flat_2d":
            return (
                f"Craft physics: {ref_ground}hand-drawn matte tattoo ink on real paper grain, "
                "authentic needle line weights, zero 3D render or glow."
            )
        if any(kw in comb for kw in ("3d", "illusion", "metallic", "chrome", "gold")):
            return (
                f"Craft physics: {ref_ground}strictly flat 2D dermal tattoo ink in intact skin pores "
                "using drop-shadow shading—no carved flesh holes, raised metal, or CGI glow."
            )
        if has_reference:
            return (
                f"Craft physics: {ref_ground}real matte tattoo pigment settled under natural skin pores, "
                "authentic needle linework, ordinary indoor light, zero waxy CGI."
            )
        variants = (
            "Matte tattoo pigment settled naturally under real skin grain and needle linework, zero waxy CGI.",
            "Genuine dermal tattoo ink with subtle skin pore texture and everyday lighting, never airbrushed.",
            "Authentic inked skin showing real pore structure and hand-pulled needle shading without artificial gloss.",
        )
        return variants[v_slot]

    # 2. Art / Drawings / Paintings (including trap themes like "3D Pencil Art")
    if cat_low == "art" or any(
        kw in comb
        for kw in (
            "pencil",
            "charcoal",
            "sketch",
            "watercolor",
            "acrylic",
            "oil paint",
            "gouache",
            "pastel",
            "drawing",
            "tranh",
            "vẽ",
        )
    ):
        if any(kw in comb for kw in ("3d", "illusion", "anamorphic")):
            return (
                f"Craft physics: {ref_ground}strictly flat graphite/pigment marks inside real sketchbook "
                "paper tooth on a desk—2D anamorphic shading only, nothing floating off paper."
            )
        if has_reference:
            return (
                f"Craft physics: {ref_ground}hand-applied strokes on real paper/canvas tooth, "
                "natural matte pigment, unstaged daylight, zero digital airbrush or glow."
            )
        variants = (
            "Hand-applied matte pigment over real cold-press paper or canvas tooth, zero digital airbrush glow.",
            "Visible physical brushwork, graphite drag, and honest rag fiber grain with no CGI sheen.",
            "Raw physical art medium showing real paper tooth and pigment variation, free of synthetic airbrushing.",
        )
        return variants[v_slot]

    # 3. Nail / Manicure
    if cat_low == "nail" or any(
        kw in comb for kw in ("nail", "manicure", "pedicure", "móng")
    ):
        if has_reference:
            return (
                f"Craft physics: {ref_ground}wearable salon manicure on natural five-finger hand anatomy "
                "with real cuticle/skin texture in daylight, zero plastic smoothing."
            )
        variants = (
            "Wearable salon manicure over natural five-finger hands showing real cuticle texture, zero plastic polish.",
            "Real manicure finish on unretouched hands with natural knuckle creases and honest salon gel gloss.",
            "Everyday real-life nail work showing genuine cuticle grain and believable anatomy without skin airbrushing.",
        )
        return variants[v_slot]

    # 4. Botanical / Flowers / Nature
    if any(
        kw in comb
        for kw in (
            "flower",
            "floral",
            "botanical",
            "rose",
            "daisy",
            "tulip",
            "lily",
            "peony",
            "chamomile",
            "lavender",
            "wildflower",
            "cosmos",
            "poppy",
            "plant",
            "leaf",
            "forest",
            "mountain",
            "ocean",
            "beach",
            "garden",
            "nature",
            "hoa",
            "cây",
            "rừng",
            "biển",
        )
    ):
        if has_reference:
            return (
                f"Craft physics: {ref_ground}real organic botanical or natural outdoor textures with subtle "
                "everyday imperfections (slightly uneven stems, matte surfaces, natural daylight), "
                "zero plastic sheen or glowing AI aura."
            )
        variants = (
            "Real botanical textures showing uneven petals, stray leaf veins, and muted organic surfaces with zero glow.",
            "Unedited outdoor nature capture with honest organic imperfections and matte foliage grain.",
            "Genuine natural plant fibers and weathered petals without artificial mist or synthetic luster.",
        )
        return variants[v_slot]

    # 5. Vehicles / Automotive / Architecture / Interiors / Wallpaper
    is_vehicle_or_arch = any(
        kw in comb
        for kw in (
            "car", "jdm", "gtr", "gt-r", "skyline", "supra", "rx-7", "rx7", "nsx", "audi",
            "porsche", "bmw", "civic", "evo", "sti", "miata", "automotive", "motorsport",
            "architecture", "architectural", "building", "brutalist", "concrete", "facade",
            "room", "bedroom", "cafe", "coffee", "kitchen", "desk", "house", "ceramic",
            "vase", "book", "candle", "interior", "decor", "food", "pastry", "tea", "matcha",
        )
    )
    if is_vehicle_or_arch:
        if has_reference:
            return (
                f"Craft physics: {ref_ground}candid 35mm real-location photograph with honest metal, asphalt, "
                "concrete, glass, or timber grain and true shadow falloff, zero CGI gloss."
            )
        variants = (
            "Candid on-location capture showing real painted steel, worn asphalt, concrete pores, or glass reflections.",
            "Authentic physical camera depth with believable material wear and zero CGI render gloss.",
            "Unretouched architectural and surface grain recorded cleanly on location without synthetic sheen.",
        )
        return variants[v_slot]

    # 6. Wallpaper / Lockscreen / Screen Background (generic non-car/non-arch)
    if cat_low == "wallpaper" or any(
        kw in comb
        for kw in ("wallpaper", "lockscreen", "homescreen", "background", "hình nền")
    ):
        if has_reference:
            return (
                f"Craft physics: {ref_ground}full-bleed edge-to-edge tactile physical surface or candid 35mm "
                "photograph with honest matte grain and calm negative space, zero glossy digital airbrush, "
                "zero glowing aura or borders."
            )
        variants = (
            "Edge-to-edge candid physical texture with subtle film grain and breathable negative space, zero borders.",
            "Full-frame authentic material grain with balanced contrast and no synthetic glow or frame.",
            "Clean full-bleed documentary capture keeping crisp surface realism and zero decorative margins.",
        )
        return variants[v_slot]

    # 7. Fashion / Portraits / Human
    zone_det = detect_english_subject_zone(theme, category)
    if (
        cat_low == "fashions"
        or zone_det != "generic_hero"
        or any(
            kw in comb
            for kw in (
                "woman",
                "man",
                "girl",
                "boy",
                "portrait",
                "model",
                "outfit",
                "hair",
                "face",
                "person",
                "streetwear",
                "fashion",
                "makeup",
            )
        )
    ):
        if has_reference:
            return (
                f"Real-world optics: {ref_ground}candid 35mm or smartphone photo, unretouched skin pores, "
                "wearable sewable fabric drape, natural ambient light, zero waxy AI sheen."
            )
        variants = (
            "Candid 35mm lookbook capture preserving unretouched skin pores and authentic textile drape.",
            "Unedited street-fashion optics with natural hair flyaways, crisp seam weight, and zero waxy smoothing.",
            "Everyday photographic realism keeping true skin micro-texture and breathable woven fabric grain.",
        )
        return variants[v_slot]

    # 8. General Real-World Fallback (non-human subjects)
    if has_reference:
        return (
            f"Real-world optics: {ref_ground}candid unedited 35mm or smartphone photograph with honest "
            "physical surface grain, natural ambient daylight, and subtle everyday imperfections, "
            "zero waxy AI polish."
        )
    variants = (
        "Candid unedited 35mm capture showing honest physical grain and subtle real-world imperfections.",
        "Genuine documentary optics keeping natural tonal contrast and crisp surface texture, no AI polish.",
        "Everyday unretouched photograph with believable environmental depth and raw tactile materials.",
    )
    return variants[v_slot]


_VAGUE_THEME_BUZZWORDS = (
    "aesthetic",
    "pretty",
    "cute",
    "cozy",
    "minimalist",
    "minimal",
    "vibe",
    "vibes",
    "dreamy",
    "pastel",
    "wallpaper",
    "background",
    "lockscreen",
    "homescreen",
    "inspo",
)

_CONCRETE_STYLE_ANCHORS = (
    "watercolor",
    "oil paint",
    "charcoal",
    "pencil",
    "sketch",
    "tattoo",
    "nail",
    "anime",
    "manga",
    "3d",
    "isometric",
    "cyberpunk",
    "cardigan",
    "sweater",
    "dress",
    "jeans",
    "jacket",
    "boots",
    "sneakers",
)


def is_vague_aesthetic_theme(theme: str) -> bool:
    """Returns True when `theme` relies on abstract mood/format words without concrete craft anchors."""
    low = " ".join(str(theme or "").lower().split())
    if not low:
        return False
    has_vague = any(re.search(rf"\b{re.escape(w)}\b", low) for w in _VAGUE_THEME_BUZZWORDS)
    if not has_vague:
        return False
    has_anchor = any(re.search(rf"\b{re.escape(a)}\b", low) for a in _CONCRETE_STYLE_ANCHORS)
    return not has_anchor


def _strip_vague_buzzwords(theme: str) -> str:
    """Strips empty mood words (aesthetic/pretty/cute/vibes/dreamy) when composing concrete subjects."""
    cleaned = re.sub(
        r"\b(?:aesthetic|pretty|cute|vibes?|dreamy)\b",
        "",
        str(theme or ""),
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,;-")
    return cleaned or str(theme or "").strip()


# =============================================================================
# English Hero Item Body-Zone Detector & Weighted-Mix (%) Focus Scheduler
# =============================================================================
_RE_LOWER_GARMENT = re.compile(
    r"\b(?:pants|trousers|jeans|denim|slacks|chinos|joggers|sweatpants|leggings|cargos?|culottes|palazzo|wide[- ]leg|flares?|shorts|bermudas?|skirts?|skorts?)\b",
    re.IGNORECASE,
)
_RE_FULL_GARMENT = re.compile(
    r"\b(?:dress|dresses|gowns?|sundress|maxi\s+dress|midi\s+dress|mini\s+dress|a[- ]line\s+dress|shift\s+dress|wrap\s+dress|slip\s+dress|bodycon|jumpsuits?|rompers?|overalls|playsuits?|pantsuits?|co[- ]?ords?)\b",
    re.IGNORECASE,
)
_RE_UPPER_GARMENT = re.compile(
    r"\b(?:sweaters?|cardigans?|pullovers?|knitwear|jumpers?|turtlenecks?|vests?|waistcoats?|hoodies?|sweatshirts?|blouses?|shirts?|t[- ]?shirts?|tees?|tank\s+tops?|crop\s+tops?|halter\s+tops?|tube\s+tops?|camisoles?|corsets?|bodysuits?|blazers?|jackets?|coats?|trench\s+coats?|puffers?|shackets?|parkas?|polos?|tunics?|jerseys?)\b",
    re.IGNORECASE,
)
_RE_FOOTWEAR_ACCESSORY = re.compile(
    r"\b(?:shoes?|boots?|sneakers?|heels?|stilettos?|loafers?|sandals?|mules?|flats?|pumps?|oxfords?|clogs?|slippers?|bags?|handbags?|totes?|purses?|backpacks?|clutches?|crossbody|necklaces?|chokers?|pendants?|earrings?|bracelets?|bangles?|rings?|watches?|sunglasses|eyeglasses|belts?|scarves|scarf|hats?|beanies?|caps?|berets?|headbands?|hair\s+clips?)\b",
    re.IGNORECASE,
)


def detect_english_subject_zone(theme: str, category: str = "") -> str:
    """
    Pure-English subject taxonomy detector for item-centric framing:
    Returns one of: `lower_garment`, `full_garment`, `upper_garment`, `footwear_accessory`, `generic_hero`.
    """
    txt = str(theme or "").strip()
    cat_low = str(category or "").strip().lower()
    if _RE_FULL_GARMENT.search(txt):
        return "full_garment"
    if _RE_LOWER_GARMENT.search(txt):
        return "lower_garment"
    if _RE_UPPER_GARMENT.search(txt) or (
        cat_low == "fashions" and re.search(r"\btops?\b", txt, flags=re.IGNORECASE)
    ):
        return "upper_garment"
    if _RE_FOOTWEAR_ACCESSORY.search(txt):
        return "footwear_accessory"
    return "generic_hero"


_HERO_ZONE_POOLS: Dict[str, Dict[str, Any]] = {
    "upper_garment": {
        "angles": [
            "Waist-up medium eye-level portrait centered on the upper torso",
            "Hip-length standing three-quarter angle showing full sleeve and collar cut",
            "Relaxed straight-on medium shot with unobstructed front torso",
            "Gentle side-three-quarter medium crop highlighting knit/fabric drape",
        ],
        "compositions": [
            "Waist-up medium framing with the hero upper garment filling 75% of frame",
            "Hip-length standing crop showcasing collar, shoulder seam, sleeves, and hem",
            "Three-quarter torso framing highlighting weave texture and neckline fit",
            "Centered waist-up lookbook balance against an uncluttered calm backdrop",
            "Relaxed standing medium framing with arms clear of the front garment",
            "Balanced torso-dominant crop isolating garment silhouette and drape",
        ],
        "custom_label": "Hero Garment Variation",
        "custom_axis": [
            "Vary knit/weave pattern, neckline cut, and rich seasonal colorway",
            "Explore an alternate collar/button finish and sleeve texture",
            "Shift textile weight, yarn grain, and garment hue",
            "Showcase a fresh stitch or pattern nuance on the hero top",
        ],
    },
    "lower_garment": {
        "angles": [
            "Standing eye-level waist-to-ankle lower-body framing",
            "Mid-stride walking lower-body angle showing natural trouser/skirt movement",
            "Three-quarter standing angle highlighting waistband, hip fit, and leg cut",
            "Straight-on standing waist-down lookbook perspective",
        ],
        "compositions": [
            "Standing waist-to-ankle framing with the hero bottoms filling 75% of frame",
            "Relaxed walking stride highlighting leg drape, pattern alignment, and waist fit",
            "Three-quarter standing lower-body crop showing waistband, pocket cut, and hem",
            "Centered standing full-leg composition against an uncluttered plain backdrop",
            "Balanced waist-down stance emphasizing pleat/tailoring and straight hem fall",
            "Angled standing view showcasing full silhouette from high waist down to ankle",
        ],
        "custom_label": "Hero Bottoms Variation",
        "custom_axis": [
            "Vary plaid/pattern check scale, colorway, and waist tailoring",
            "Explore an alternate leg drape, pleat cut, and weave colorway",
            "Shift check/textile contrast and pocket/waistband finish",
            "Showcase a fresh colorway and crisp hem fall",
        ],
    },
    "full_garment": {
        "angles": [
            "Standing three-quarter-to-full-length eye-level fashion framing",
            "Gentle standing turn perspective showing full bodice-to-hem silhouette",
            "Straight-on standing full-garment lookbook view",
            "Relaxed mid-step standing angle capturing natural skirt/hem drape",
        ],
        "compositions": [
            "Standing three-quarter-to-full-length framing with the garment filling 75% of frame",
            "Gentle standing turn showcasing bodice fit, defined waist seam, and skirt flare",
            "Centered full-silhouette standing crop from neckline down to hem",
            "Mid-step standing composition highlighting natural hem movement and tailoring",
            "Three-quarter standing balance emphasizing neckline, waist cut, and A-line drape",
            "Clean vertical full-garment framing against an uncluttered neutral wall",
        ],
        "custom_label": "Hero Dress Variation",
        "custom_axis": [
            "Vary neckline cut, sleeve style, and seasonal colorway",
            "Explore an alternate fabric drape and subtle pattern or solid tone",
            "Shift waist seam detail and skirt flare proportion",
            "Showcase a fresh garment hue and clean hem finish",
        ],
    },
    "footwear_accessory": {
        "angles": [
            "Tight subject-centered medium-close angle focused directly on the hero item",
            "Clean three-quarter close product-in-context view",
            "Low eye-level close crop highlighting profile, hardware, and material grain",
            " Crisp angled close-up isolating form and stitching",
        ],
        "compositions": [
            "Tight focal crop with the hero footwear/accessory filling 70% of the frame",
            "Centered close-medium framing paired with plain muted attire",
            "Angled three-quarter hero placement against a calm uncluttered surface",
            "Focused close composition with generous clean negative space and zero extra props",
        ],
        "custom_label": "Hero Accessory Variation",
        "custom_axis": [
            "Vary leather/material grain, hardware finish, and colorway with zero competing items",
            "Explore an alternate silhouette contour and stitch detail against plain neutral attire",
            "Shift colorway and clasp/sole craftsmanship while keeping background completely calm",
            "Showcase a fresh tactile finish and clean structural proportion",
        ],
    },
    "generic_hero": {
        "angles": [
            "Tight subject-centered close-medium eye-level view",
            "Clean three-quarter hero angle isolating the primary subject",
            "Straight-on close framing with calm uncluttered margin",
            "Focused medium-close perspective highlighting primary form",
        ],
        "compositions": [
            "Subject-dominant framing with the primary motif filling 75% of the frame",
            "Centered close-medium crop isolating the core subject on a calm clean ground",
            "Balanced three-quarter hero placement with zero distracting background props",
            "Focused tight framing emphasizing primary contour and surface craft",
        ],
        "custom_label": "Hero Subject Variation",
        "custom_axis": [
            "Vary primary pattern, surface texture, and colorway on the hero subject",
            "Explore fresh internal detail and structural proportion with zero background clutter",
            "Shift tonal contrast and fine craftsmanship directly on the focal subject",
            "Showcase a distinct sibling variation keeping 100% focus on the core subject",
        ],
    },
}

_DETAIL_FLATLAY_POOL: Dict[str, Any] = {
    "angles": [
        "Top-down 90-degree overhead flatlay perspective",
        "Intimate 45-degree tactile close-up on fabric weave and stitching",
    ],
    "compositions": [
        "Clean overhead flatlay neatly arranged on a plain matte neutral surface",
        "Tight tactile close-up crop isolating fabric weave, pattern alignment, and seams",
        "Minimalist folded/draped garment flatlay with generous clean breathing room",
        "Close craftsmanship crop highlighting collar, waistband, or button/hem finish",
    ],
    "custom_label": "Texture & Flatlay Detail",
    "custom_axis": [
        "Highlight authentic yarn/weave texture, crisp seam tailoring, and true pigment",
        "Present a clean minimalist flatlay fold on matte linen/stone with zero clutter",
        "Focus tightly on pattern weave alignment and tactile material grain",
        "Showcase close-up construction details in soft natural side-window daylight",
    ],
}


def compute_focus_tier_quotas(
    count: int,
    subject_focus: str = "balanced",
    weights: Any = None,
) -> Dict[str, int]:
    """Computes exact integer shot counts for (`hero_spotlight`, `balanced`, `detail_flatlay`) summing to `count`."""
    n = max(0, int(count))
    mode = normalize_subject_focus(subject_focus, default="balanced")
    tiers = ("hero_spotlight", "balanced", "detail_flatlay")
    if mode != "weighted_mix":
        return {k: (n if k == mode else 0) for k in tiers}

    norm_w = normalize_subject_focus_weights(weights)
    exact = {k: (norm_w[k] * n) / 100.0 for k in tiers}
    floored = {k: int(exact[k]) for k in tiers}
    rem = n - sum(floored.values())
    if rem > 0:
        ranked = sorted(tiers, key=lambda k: (exact[k] - floored[k], norm_w[k]), reverse=True)
        for i in range(rem):
            floored[ranked[i % len(ranked)]] += 1
    return floored


def build_focus_tier_schedule(
    count: int,
    subject_focus: str = "balanced",
    weights: Any = None,
    start_index: int = 1,
) -> List[str]:
    """
    Produces an interleaved per-turn schedule of focus tiers (`hero_spotlight` | `balanced` | `detail_flatlay`)
    using proportional Bresenham error-diffusion so:
    1. Exact percentage quotas are met for any batch size `count`.
    2. Shot #1 always starts with the highest-percentage mode.
    3. Modes are smoothly interleaved instead of clumped together.
    """
    n = max(0, int(count))
    if n == 0:
        return []
    mode = normalize_subject_focus(subject_focus, default="balanced")
    if mode != "weighted_mix":
        return [mode] * n

    norm_w = normalize_subject_focus_weights(weights)
    if n == 1:
        # For single-turn additions (`Add shot`), sample deterministically from a 20-turn cycle
        cycle20 = build_focus_tier_schedule(20, "weighted_mix", norm_w, start_index=1)
        return [cycle20[(max(1, int(start_index)) - 1) % len(cycle20)]]

    quotas = compute_focus_tier_quotas(n, "weighted_mix", norm_w)
    active = [k for k in ("hero_spotlight", "balanced", "detail_flatlay") if quotas[k] > 0]
    active.sort(key=lambda k: (-quotas[k], -norm_w[k]))

    placed = {k: 0 for k in active}
    schedule: List[str] = []
    for i in range(n):
        best_k = max(
            active,
            key=lambda k: (
                ((quotas[k] * (i + 1)) / float(n)) - placed[k],
                quotas[k] - placed[k],
                norm_w[k],
            ),
        )
        schedule.append(best_k)
        placed[best_k] += 1
    return schedule


def compute_aspect_ratio_quotas(
    count: int,
    fallback_ratio: str = "1:1",
    weights: Any = None,
) -> Dict[str, int]:
    """Computes exact integer shot counts across active ratios summing strictly to `count`."""
    n = max(0, int(count))
    fb = fallback_ratio if fallback_ratio in ASPECT_RATIOS else "1:1"
    norm_w = normalize_aspect_ratio_weights(weights)
    if not norm_w:
        return {fb: n}
    active = list(norm_w.keys())
    exact = {k: (norm_w[k] * n) / 100.0 for k in active}
    floored = {k: int(exact[k]) for k in active}
    rem = n - sum(floored.values())
    if rem > 0:
        ranked = sorted(active, key=lambda k: (exact[k] - floored[k], norm_w[k]), reverse=True)
        for i in range(rem):
            floored[ranked[i % len(ranked)]] += 1
    return floored


def build_aspect_ratio_schedule(
    count: int,
    fallback_ratio: str = "1:1",
    weights: Any = None,
    start_index: int = 1,
) -> List[str]:
    """
    Produces a smoothly interleaved per-turn schedule of aspect ratios using proportional
    Bresenham error-diffusion so exact `%` quotas hold without clumping ratios together.
    """
    n = max(0, int(count))
    if n == 0:
        return []
    fb = fallback_ratio if fallback_ratio in ASPECT_RATIOS else "1:1"
    norm_w = normalize_aspect_ratio_weights(weights)
    if not norm_w:
        return [fb] * n
    if len(norm_w) == 1:
        only_ratio = next(iter(norm_w.keys()))
        return [only_ratio] * n
    if n == 1:
        cycle20 = build_aspect_ratio_schedule(20, fb, norm_w, start_index=1)
        return [cycle20[(max(1, int(start_index)) - 1) % len(cycle20)]]

    quotas = compute_aspect_ratio_quotas(n, fb, norm_w)
    active = [k for k in norm_w.keys() if quotas.get(k, 0) > 0]
    active.sort(key=lambda k: (-quotas[k], -norm_w[k]))

    placed = {k: 0 for k in active}
    schedule: List[str] = []
    for i in range(n):
        best_k = max(
            active,
            key=lambda k: (
                ((quotas[k] * (i + 1)) / float(n)) - placed[k],
                quotas[k] - placed[k],
                norm_w[k],
            ),
        )
        schedule.append(best_k)
        placed[best_k] += 1
    return schedule


def _build_subject_focus_clause(
    theme: str,
    category: str = "",
    focus_tier: str = "balanced",
) -> str:
    tier = normalize_subject_focus(focus_tier, default="balanced")
    if tier == "balanced":
        return ""
    clean_t = theme.strip()
    if tier == "detail_flatlay":
        return (
            f'Detail focus: isolate "{clean_t}" weave, tailoring, or clean overhead flatlay '
            "on a plain neutral surface with zero clutter."
        )
    zone = detect_english_subject_zone(clean_t, category)
    if zone == "upper_garment":
        return (
            f'Hero spotlight: "{clean_t}" fills 75% waist-up frame; pair only with plain solid '
            "neutral bottoms—no outer coat, scarf, or bag covering torso."
        )
    if zone == "lower_garment":
        return (
            f'Hero spotlight: "{clean_t}" fills 75% standing waist-to-ankle frame (never seated); '
            "pair with tucked plain solid top—no long coat or bag covering hips."
        )
    if zone == "full_garment":
        return (
            f'Hero spotlight: "{clean_t}" fills 75% standing full-silhouette frame (never seated); '
            "no outer jacket or bag obscuring waist or hem."
        )
    return (
        f'Hero spotlight: "{clean_t}" fills 70% tight focal frame; muted neutral surroundings '
        "and zero competing props."
    )


def compose_prompt_from_axes(
    theme: str,
    base_prompt: str,
    aspect_ratio: str,
    fixed_elements: Dict[str, Any],
    turn_axes: Dict[str, Any],
    has_reference: bool = False,
    reference_reused: bool = False,
    reference_strength: str = "balanced",
    carrier_override: str = "auto",
    variation_number: int = 1,
    strong_variation: bool = False,
    enabled_axes: Optional[Dict[str, bool]] = None,
    custom_axis_label: str = "Custom Variation",
    custom_axis_2_label: str = "Secondary Variation",
    nuance_tag: str = "",
    category: str = "",
    realism_mode: Optional[str] = None,
    subject_focus: str = "balanced",
) -> str:
    """
    Constructs a focused, natural 75-135 word `prompt_final` combining:
    1. Clear 1-sentence Reference Intent Role or Grounded Core Subject.
    2. Cohesive Turn Variation flow at Sentence #2 (preserving Composition & Custom Axis hooks).
    3. De-Slop sanitized Continuity + Real-World Craft Physics & Reference Grounding.
    4. Clean aspect ratio & unretouched capture constraint.
    """
    ratio_labels = {
        "1:1": "1:1 square",
        "4:5": "4:5 vertical portrait",
        "2:3": "2:3 vertical Pinterest pin portrait",
        "9:16": "9:16 vertical full-screen",
        "16:9": "16:9 widescreen",
        "3:2": "3:2 landscape",
    }
    ratio_desc = ratio_labels.get(aspect_ratio, f"{aspect_ratio} frame")
    active_axes = normalize_enabled_axes(raw_enabled=enabled_axes)
    active_fixed = normalize_enabled_fixed(fixed_elements)
    ref_mode = normalize_reference_strength(reference_strength, default="balanced")
    clean_theme = theme.strip()
    eff_realism = normalize_realism_mode(
        realism_mode,
        default=get_recommended_realism_mode_for_category(category, theme=clean_theme),
    )
    raw_turn_tier = str(turn_axes.get("focus_tier") or "").strip()
    eff_focus = normalize_subject_focus(
        raw_turn_tier if raw_turn_tier in ("balanced", "hero_spotlight", "detail_flatlay") else subject_focus,
        default="balanced",
    )
    if eff_focus == "weighted_mix":
        eff_focus = "hero_spotlight"

    def _clean_clause(raw_txt: Any, max_w: int) -> str:
        sanitized = sanitize_ai_slop_terms(str(raw_txt or ""), realism_mode=eff_realism)
        return _compact_prompt_clause(
            sanitized,
            max_w,
            has_reference=has_reference,
            theme=clean_theme,
        )

    # Build cleaned axis clauses
    dense_axes = (
        sum(
            1
            for k in (
                "camera_angles",
                "compositions",
                "lighting",
                "atmospheres",
                "color_palettes",
                "surface_mediums",
                "custom_axis",
                "custom_axis_2",
            )
            if active_axes.get(k)
        )
        >= 4
    )
    ax_cap = 16 if dense_axes else 18
    c_comp = _clean_clause(turn_axes.get("composition"), ax_cap) if active_axes.get("compositions", True) and turn_axes.get("composition") else ""
    c_angle = _clean_clause(turn_axes.get("camera_angle"), ax_cap - 1) if active_axes.get("camera_angles", True) and turn_axes.get("camera_angle") else ""
    c_light = _clean_clause(turn_axes.get("lighting"), ax_cap - 1) if active_axes.get("lighting", True) and turn_axes.get("lighting") else ""
    c_atmos = _clean_clause(turn_axes.get("atmosphere"), ax_cap) if active_axes.get("atmospheres", True) and turn_axes.get("atmosphere") else ""
    has_rotating_medium = bool(active_axes.get("surface_mediums", False) and turn_axes.get("surface_medium"))
    c_medium = _clean_clause(turn_axes.get("surface_medium"), ax_cap) if has_rotating_medium else ""
    has_rotating_medium = bool(c_medium)
    has_rotating_palette = bool(active_axes.get("color_palettes", False) and turn_axes.get("color_palette"))
    c_palette = _clean_clause(turn_axes.get("color_palette"), ax_cap) if has_rotating_palette else ""
    has_rotating_palette = bool(c_palette)
    c_custom = ""
    c_custom_lbl = str(turn_axes.get("custom_axis_label") or custom_axis_label or "Technique").strip()
    if turn_axes.get("custom_axis") and (active_axes.get("custom_axis", False) or "custom_axis" in turn_axes):
        c_custom = _clean_clause(turn_axes.get("custom_axis"), ax_cap)
    c_custom_2 = ""
    c_custom_2_lbl = str(turn_axes.get("custom_axis_2_label") or custom_axis_2_label or "Detail").strip()
    if turn_axes.get("custom_axis_2") and (active_axes.get("custom_axis_2", False) or "custom_axis_2" in turn_axes):
        c_custom_2 = _clean_clause(turn_axes.get("custom_axis_2"), ax_cap)
    c_nuance = ""
    if nuance_tag:
        clean_nuance = sanitize_ai_slop_terms(nuance_tag.rstrip("."), realism_mode=eff_realism)
        if clean_nuance:
            c_nuance = clean_nuance

    axis_parts: List[str] = []
    if c_comp:
        axis_parts.append(f"Composition: {c_comp}")
    if c_angle:
        axis_parts.append(f"angle: {c_angle}" if axis_parts else f"Perspective: {c_angle}")
    if c_light:
        axis_parts.append(f"light: {c_light}" if axis_parts else f"Lighting: {c_light}")
    if c_atmos:
        axis_parts.append(f"setting: {c_atmos}" if axis_parts else f"Backdrop: {c_atmos}")
    if c_medium:
        axis_parts.append(f"medium: {c_medium}")
    if c_palette:
        axis_parts.append(f"palette: {c_palette}")
    if c_custom:
        axis_parts.append(f"{c_custom_lbl}: {c_custom}")
    if c_custom_2:
        axis_parts.append(f"{c_custom_2_lbl}: {c_custom_2}")
    if c_nuance:
        axis_parts.append(f"nuance: {c_nuance}")

    segments: List[str] = []

    if has_reference:
        prof = _load_active_ref_profile(ref_mode)
        co = normalize_carrier_override(carrier_override, default="auto")
        carrier_clause = _build_carrier_clause(ref_mode, co)
        tmpl = str(prof.get("instruction_template") or "").strip()

        if ref_mode == "subject_keep":
            extra_distinct = (
                " Change pose, spacing, and secondary details noticeably on the same surface."
                if (reference_reused or strong_variation)
                else ""
            )
        elif ref_mode == "style_only":
            extra_distinct = (
                " Ensure an unmistakably different subject silhouette and layout from the input photo."
                if (reference_reused or strong_variation)
                else ""
            )
        elif ref_mode == "fashion_vibe":
            extra_distinct = (
                " Use a distinctly different pose, garment cut, and background angle from prior shots."
                if (reference_reused or strong_variation)
                else ""
            )
        elif ref_mode == "character_lock":
            extra_distinct = (
                " Stage a noticeably different camera angle, action, and setting while keeping identity."
                if (reference_reused or strong_variation)
                else ""
            )
        elif ref_mode == "layout_map":
            extra_distinct = (
                " Ensure the new focal subject silhouette differs clearly from the input reference."
                if (reference_reused or strong_variation)
                else ""
            )
        else:
            extra_distinct = (
                " Redesign the primary motif shape, element count, and internal geometry substantially so it never copies the input 1:1."
                if (reference_reused or strong_variation)
                else ""
            )

        if eff_focus == "hero_spotlight":
            segments.append(
                f'Create a "{clean_theme}" hero shot matching the reference vibe ({carrier_clause}): '
                f'feature a DIFFERENT model face and keep "{clean_theme}" unobstructed.{extra_distinct}'
            )
        elif eff_focus == "detail_flatlay":
            segments.append(
                f'Create a "{clean_theme}" close material detail or neatly styled flatlay matching the attached reference\'s color and texture DNA.{extra_distinct}'
            )
        elif tmpl:
            rendered_lead = (
                tmpl.replace("{theme}", clean_theme)
                .replace("{carrier_clause}", carrier_clause)
                .strip()
            )
            if "{theme}" not in tmpl and clean_theme.lower() not in rendered_lead.lower():
                rendered_lead = f'Theme "{clean_theme}": {rendered_lead}'
            if co != "auto" and "{carrier_clause}" not in tmpl:
                rendered_lead = f"{rendered_lead.rstrip('.')} ({carrier_clause})."
            segments.append(f"{rendered_lead.rstrip('.')}.{extra_distinct}")
        else:
            segments.append(
                f'Create a new "{clean_theme}" design matching the attached reference Style DNA and {carrier_clause}.{extra_distinct}'
            )

        if axis_parts:
            segments.append("; ".join(axis_parts) + ".")

        compact_base = _clean_clause(base_prompt, 12)
        if compact_base:
            segments.append(f"{compact_base}.")

        ref_fixed_parts: List[str] = []
        for field_key in ("subject", "style", "color_palette"):
            if field_key == "style" and has_rotating_medium:
                continue
            if field_key == "color_palette" and has_rotating_palette:
                continue
            if not active_fixed.get(field_key, True):
                continue
            raw_val = str(fixed_elements.get(field_key) or "").strip()
            if not raw_val or raw_val.lower() == clean_theme.lower():
                continue
            if raw_val.lower().rstrip(".") in _GENERIC_DEFAULT_STYLE_SNIPPETS:
                continue
            cleaned_val = _clean_clause(raw_val, 9)
            if cleaned_val:
                ref_fixed_parts.append(cleaned_val)
        if ref_fixed_parts:
            segments.append(", ".join(ref_fixed_parts[:2]) + ".")
    else:
        compact_base = _clean_clause(base_prompt, 14)
        c_fixed_sub = (
            _clean_clause(fixed_elements.get("subject"), 14)
            if active_fixed.get("subject", True) and fixed_elements.get("subject")
            else ""
        )
        c_fixed_style = (
            _clean_clause(fixed_elements.get("style"), 12)
            if not has_rotating_medium and active_fixed.get("style", True) and fixed_elements.get("style")
            else ""
        )
        c_fixed_pal = (
            _clean_clause(fixed_elements.get("color_palette"), 11)
            if not has_rotating_palette and active_fixed.get("color_palette", True) and fixed_elements.get("color_palette")
            else ""
        )
        c_fixed_mood = (
            _clean_clause(fixed_elements.get("brand_mood"), 9)
            if eff_realism != "real_world" and active_fixed.get("brand_mood", True) and fixed_elements.get("brand_mood")
            else ""
        )

        def _cap_sentence(txt: str) -> str:
            s = " ".join(str(txt or "").split()).strip(" ,;.")
            if not s:
                return ""
            return s[0].upper() + s[1:] + "."

        def _lower_head(txt: str) -> str:
            s = str(txt or "").strip(" ,;.")
            if len(s) >= 2 and s[0].isupper() and not s[:2].isupper():
                # Preserve proper-looking brand/car names (Nissan, Audi, Porsche, Brutalist -> ok to keep if acronym/proper, lower articles/adjectives)
                first_w = s.split()[0].rstrip(",:;-")
                keep_caps = {
                    "Nissan", "Toyota", "Honda", "Mazda", "Subaru", "Mitsubishi", "Audi", "Porsche",
                    "BMW", "Ferrari", "Mercedes", "Lamborghini", "Brutalist", "Japanese", "Nordic",
                    "European", "Mediterranean", "Gothic", "Kodak", "Polaroid", "JDM",
                }
                if first_w not in keep_caps:
                    return s[0].lower() + s[1:]
            return s

        vague_real = eff_realism == "real_world" and is_vague_aesthetic_theme(clean_theme)
        # Choose a specific, lead-first star subject rather than repeating a generic header across 200 turns
        if c_custom:
            lead_subject = c_custom
        elif vague_real and c_fixed_sub:
            lead_subject = c_fixed_sub
        elif c_fixed_sub and c_fixed_sub.lower() != clean_theme.lower():
            lead_subject = c_fixed_sub
        else:
            lead_subject = _strip_vague_buzzwords(clean_theme) if vague_real else clean_theme

        eff_medium = c_medium or c_fixed_style
        eff_palette = c_palette or c_fixed_pal
        tmpl_idx = (max(1, int(variation_number or 1)) - 1) % 5
        rich_custom_lead = bool(c_custom and len(c_custom.split()) >= 5)
        compact_base_short = _clean_clause(base_prompt, 9 if rich_custom_lead else 14)

        context_tag = ""
        if compact_base_short and compact_base_short.lower() not in lead_subject.lower():
            # When every turn already leads with a detailed 5+ word custom subject, sprinkle base_prompt context only on alternating templates instead of repeating it 200/200 times
            if not rich_custom_lead or tmpl_idx in (0, 3):
                context_tag = compact_base_short
        elif not vague_real and clean_theme:
            core_words = [w for w in re.findall(r"[a-z0-9]+", clean_theme.lower()) if len(w) > 2 and w not in {"wallpaper", "photography"}]
            lead_low = lead_subject.lower()
            if core_words and not any(w in lead_low for w in core_words):
                context_tag = clean_theme

        body_sents: List[str] = []

        if tmpl_idx == 0:
            # Template 0: Subject + Composition Lead
            p1 = lead_subject
            if c_custom_2:
                p1 += f", featuring {_lower_head(c_custom_2)}"
            if c_comp and c_angle:
                p1 += f", framed using {_lower_head(c_comp)} from {_lower_head(c_angle)}"
            elif c_comp:
                p1 += f" in {_lower_head(c_comp)}"
            elif c_angle:
                p1 += f" from {_lower_head(c_angle)}"
            body_sents.append(_cap_sentence(p1))

            p2_bits = []
            if c_atmos:
                p2_bits.append(f"Set within {_lower_head(c_atmos)}")
            if c_light:
                p2_bits.append(f"lit by {_lower_head(c_light)}" if p2_bits else c_light)
            if p2_bits:
                body_sents.append(_cap_sentence(", ".join(p2_bits)))

            p3_bits = []
            if eff_medium:
                p3_bits.append(eff_medium)
            if eff_palette:
                p3_bits.append(f"palette of {_lower_head(eff_palette)}" if not eff_palette.lower().startswith("palette") else eff_palette)
            if context_tag:
                p3_bits.append(f"focusing on {_lower_head(context_tag)}")
            if p3_bits:
                body_sents.append(_cap_sentence(", ".join(p3_bits)))

        elif tmpl_idx == 1:
            # Template 1: Atmosphere & Lighting Lead
            if c_atmos and c_light:
                p1 = f"In {_lower_head(c_atmos)} under {_lower_head(c_light)}, {_lower_head(lead_subject)}"
            elif c_atmos:
                p1 = f"In {_lower_head(c_atmos)}, {_lower_head(lead_subject)}"
            elif c_light:
                p1 = f"Under {_lower_head(c_light)}, {_lower_head(lead_subject)}"
            else:
                p1 = lead_subject
            if c_custom_2:
                p1 += f", paired with {_lower_head(c_custom_2)}"
            if c_comp:
                p1 += f" staged via {_lower_head(c_comp)}"
            body_sents.append(_cap_sentence(p1))

            p2_bits = []
            if c_angle:
                p2_bits.append(f"Captured from {_lower_head(c_angle)}")
            if eff_palette:
                p2_bits.append(f"in {_lower_head(eff_palette)} tones")
            if eff_medium:
                p2_bits.append(f"using {_lower_head(eff_medium)}")
            if context_tag:
                p2_bits.append(_lower_head(context_tag))
            if p2_bits:
                body_sents.append(_cap_sentence(", ".join(p2_bits)))

        elif tmpl_idx == 2:
            # Template 2: Medium & Palette Lead
            p1_bits = []
            if eff_medium:
                p1_bits.append(eff_medium)
            if eff_palette:
                p1_bits.append(f"with {_lower_head(eff_palette)} tones")
            if p1_bits:
                p1 = f"{', '.join(p1_bits)} depicting {_lower_head(lead_subject)}"
            else:
                p1 = lead_subject
            if c_custom_2:
                p1 += f", accented with {_lower_head(c_custom_2)}"
            body_sents.append(_cap_sentence(p1))

            p2_bits = []
            if c_angle:
                p2_bits.append(c_angle)
            if c_comp:
                p2_bits.append(_lower_head(c_comp))
            if c_light:
                p2_bits.append(f"in {_lower_head(c_light)}")
            if c_atmos:
                p2_bits.append(f"against {_lower_head(c_atmos)}")
            if context_tag:
                p2_bits.append(_lower_head(context_tag))
            if p2_bits:
                body_sents.append(_cap_sentence(", ".join(p2_bits)))

        elif tmpl_idx == 3:
            # Template 3: Camera & Framing Lead
            cam_join = []
            if c_angle:
                cam_join.append(c_angle)
            if c_comp:
                cam_join.append(_lower_head(c_comp))
            if cam_join:
                p1 = f"{', '.join(cam_join)} capturing {_lower_head(lead_subject)}"
            else:
                p1 = f"Capturing {_lower_head(lead_subject)}"
            if c_custom_2:
                p1 += f" with {_lower_head(c_custom_2)}"
            if c_atmos:
                p1 += f" in {_lower_head(c_atmos)}"
            body_sents.append(_cap_sentence(p1))

            p2_bits = []
            if c_light:
                p2_bits.append(c_light)
            if eff_palette:
                p2_bits.append(f"dominated by {_lower_head(eff_palette)}")
            if eff_medium:
                p2_bits.append(_lower_head(eff_medium))
            if context_tag:
                p2_bits.append(_lower_head(context_tag))
            if p2_bits:
                body_sents.append(_cap_sentence(", ".join(p2_bits)))

        else:
            # Template 4: Tonal Subject & Scene Lead
            p1 = lead_subject
            if c_custom_2:
                p1 += f" with {_lower_head(c_custom_2)}"
            if eff_palette:
                p1 += f" in {_lower_head(eff_palette)}"
            if eff_medium:
                p1 += f" rendered via {_lower_head(eff_medium)}"
            body_sents.append(_cap_sentence(p1))

            p2_bits = []
            if c_atmos:
                p2_bits.append(c_atmos)
            if c_comp:
                p2_bits.append(_lower_head(c_comp))
            if c_angle:
                p2_bits.append(_lower_head(c_angle))
            if c_light:
                p2_bits.append(f"under {_lower_head(c_light)}")
            if context_tag:
                p2_bits.append(_lower_head(context_tag))
            if p2_bits:
                body_sents.append(_cap_sentence(", ".join(p2_bits)))

        if (
            c_fixed_sub
            and not rich_custom_lead
            and c_custom
            and c_fixed_sub.lower() not in " ".join(body_sents).lower()
            and not vague_real
        ):
            if len(c_fixed_sub.split()) <= 10:
                body_sents.append(_cap_sentence(c_fixed_sub))
        if c_nuance:
            body_sents.append(_cap_sentence(c_nuance))
        if c_fixed_mood:
            body_sents.append(_cap_sentence(c_fixed_mood))

        segments.extend([s for s in body_sents if s])

    focus_clause = _build_subject_focus_clause(
        theme=clean_theme,
        category=category,
        focus_tier=eff_focus,
    )
    if focus_clause:
        segments.append(focus_clause)

    physics_clause = _build_craft_physics_clause(
        theme=clean_theme,
        category=category,
        realism_mode=eff_realism,
        has_reference=has_reference,
        carrier_override=carrier_override,
        variation_number=variation_number,
    )
    if physics_clause:
        segments.append(physics_clause)

    format_label = f"strictly compose in {ratio_desc} framing" if has_reference else ratio_desc
    if has_reference:
        if eff_realism == "real_world":
            segments.append(
                f"Format: {format_label} (#{variation_number}); authentic unretouched capture, no text, borders, or watermarks."
            )
        else:
            segments.append(
                f"Format: {format_label} (#{variation_number}); pure visual only, no text, borders, or watermarks."
            )
    else:
        fmt_idx = (max(1, int(variation_number or 1)) - 1) % 5
        if eff_realism == "real_world":
            fmt_variants = (
                f"Composed in {format_label} (#{variation_number}), natural everyday photograph, no text, borders, or watermarks.",
                f"Frame edge-to-edge in {format_label} (#{variation_number}) with unretouched realism and no text, borders, or watermarks.",
                f"Output aspect {format_label} (#{variation_number}), pure real-world photography with zero text, borders, or watermarks.",
                f"Shot for {format_label} ({variation_number}), honest camera fidelity, free of text, borders, or watermarks.",
                f"Full-bleed {format_label} framing (#{variation_number}), raw physical detail, no text, borders, or watermarks.",
            )
        else:
            fmt_variants = (
                f"Composed in {format_label} (#{variation_number}); pure visual only, no text, borders, or watermarks.",
                f"Frame edge-to-edge in {format_label} (#{variation_number}); zero text, borders, or watermarks.",
                f"Output aspect {format_label} (#{variation_number}); clean visual scene without text, borders, or watermarks.",
                f"Formatted for {format_label} ({variation_number}); standalone artwork with no text, borders, or watermarks.",
                f"Full-bleed {format_label} framing (#{variation_number}); no text, borders, or watermarks.",
            )
        segments.append(fmt_variants[fmt_idx])
    return " ".join(segments)


def _apply_focus_tier_axes_override(
    turn_axes: Dict[str, Any],
    enabled_axes: Dict[str, bool],
    focus_tier: str,
    theme: str,
    category: str,
    step: int,
) -> tuple[Dict[str, Any], Dict[str, bool], str]:
    """
    When a turn's `focus_tier` is `hero_spotlight` or `detail_flatlay`, replaces generic/contradictory
    framing axes (like seated poses or hand-nail macro crops) with English zone-matched hero framing!
    """
    tier = normalize_subject_focus(focus_tier, default="balanced")
    updated = dict(turn_axes)
    updated["focus_tier"] = tier
    eff_enabled = dict(enabled_axes)
    if tier == "balanced":
        return updated, eff_enabled, str(turn_axes.get("custom_axis_label") or "Custom Variation")

    zone = detect_english_subject_zone(theme, category)
    pool = _DETAIL_FLATLAY_POOL if tier == "detail_flatlay" else _HERO_ZONE_POOLS[zone]
    p_angles = pool["angles"]
    p_comps = pool["compositions"]
    p_custom = pool["custom_axis"]
    p_label = str(pool["custom_label"])

    eff_enabled["compositions"] = True
    eff_enabled["custom_axis"] = True
    updated["composition"] = p_comps[step % len(p_comps)]
    if eff_enabled.get("camera_angles", False) or tier == "detail_flatlay":
        eff_enabled["camera_angles"] = True
        updated["camera_angle"] = p_angles[step % len(p_angles)]
    if p_custom:
        mult = 3 if math.gcd(3, len(p_custom)) == 1 else 1
        updated["custom_axis"] = p_custom[(step * mult + 1) % len(p_custom)]
        updated["custom_axis_label"] = p_label
    return updated, eff_enabled, p_label


def _build_orthogonal_axis_schedule(
    pools: Dict[str, List[str]],
    count: int,
    start_index: int = 1,
    seed_key: str = "",
) -> List[Dict[str, str]]:
    """
    Deterministic seeded stratified per-round shuffler with anti-adjacency and
    cross-axis pair-collision avoidance.
    Guarantees:
    - 100% coverage of every axis pool per round (floor(T/N) or ceil(T/N) uses).
    - Zero consecutive adjacent repeats for any axis with size >= 2.
    - Near-maximal unique cross-axis combinations across 100-200+ turns.
    """
    n_req = max(0, int(count))
    if n_req == 0:
        return []
    offset_start = max(0, int(start_index) - 1)
    total_slots = offset_start + n_req

    axis_order = (
        "custom_axis",
        "custom_axis_2",
        "composition",
        "color_palette",
        "surface_medium",
        "lighting",
        "atmosphere",
        "camera_angle",
    )
    active_axes = [k for k in axis_order if pools.get(k)]
    if not active_axes:
        return [{} for _ in range(n_req)]

    def _rng(axis_name: str, round_idx: int) -> random.Random:
        digest = hashlib.sha256(f"{seed_key}|{axis_name}|{round_idx}".encode("utf-8")).digest()
        return random.Random(int.from_bytes(digest[:8], "big"))

    primary = (
        "custom_axis"
        if "custom_axis" in active_axes
        else ("composition" if "composition" in active_axes else active_axes[0])
    )
    n_prim = len(pools[primary])
    prim_indices: List[int] = []
    round_idx = 0
    prev_p: Optional[int] = None
    while len(prim_indices) < total_slots:
        perm = list(range(n_prim))
        _rng(primary, round_idx).shuffle(perm)
        if n_prim > 1 and prev_p is not None and perm[0] == prev_p:
            # Break cross-round adjacency while preserving full permutation
            swap_i = 1 + (round_idx % (n_prim - 1)) if n_prim > 2 else 1
            perm[0], perm[swap_i] = perm[swap_i], perm[0]
        prim_indices.extend(perm)
        prev_p = perm[-1]
        round_idx += 1
    prim_indices = prim_indices[:total_slots]

    assigned_idx: Dict[str, List[int]] = {primary: prim_indices}

    for sec in active_axes:
        if sec == primary:
            continue
        sec_pool = pools[sec]
        n_sec = len(sec_pool)
        sec_indices: List[int] = []
        pair_prim: Dict[tuple[int, int], int] = {}
        pair_comp: Dict[tuple[int, int], int] = {}
        comp_assigned = assigned_idx.get("composition") if sec != "composition" else None
        prev_s: Optional[int] = None
        remaining: List[int] = []
        sec_round = 0

        for t in range(total_slots):
            if not remaining:
                remaining = list(range(n_sec))
                _rng(sec, sec_round).shuffle(remaining)
                sec_round += 1

            p_val = prim_indices[t]
            comp_val = comp_assigned[t] if comp_assigned is not None else -1

            # Pick candidate minimizing already-seen collisions with primary & composition + avoiding adjacency
            best_pos = 0
            best_score: Optional[tuple[int, int, int, int]] = None
            for pos, cand in enumerate(remaining):
                adj_pen = 1 if (n_sec > 1 and prev_s is not None and cand == prev_s) else 0
                c_prim = pair_prim.get((p_val, cand), 0)
                c_comp = pair_comp.get((comp_val, cand), 0) if comp_val >= 0 else 0
                score = (adj_pen, c_prim, c_comp, pos)
                if best_score is None or score < best_score:
                    best_score = score
                    best_pos = pos
                    if score[:3] == (0, 0, 0):
                        break

            chosen = remaining.pop(best_pos)
            sec_indices.append(chosen)
            pair_prim[(p_val, chosen)] = pair_prim.get((p_val, chosen), 0) + 1
            if comp_val >= 0:
                pair_comp[(comp_val, chosen)] = pair_comp.get((comp_val, chosen), 0) + 1
            prev_s = chosen

        assigned_idx[sec] = sec_indices

    out: List[Dict[str, str]] = []
    for t in range(offset_start, total_slots):
        item: Dict[str, str] = {}
        for k in active_axes:
            pool_k = pools[k]
            item[k] = pool_k[assigned_idx[k][t]]
        out.append(item)
    return out


def resolve_ref_matched_aspect_ratio(
    ref_obj: Optional[Dict[str, Any]],
    requested_ratio: str,
    match_ref_orientation: bool = True,
) -> str:
    """
    Matches `requested_ratio` to the reference image's orientation (portrait / landscape / square)
    so image generators do not hallucinate extra background padding on mismatched aspect ratios.
    """
    req = str(requested_ratio or "1:1").strip()
    if req not in ASPECT_RATIOS:
        req = "1:1"
    if not match_ref_orientation or not isinstance(ref_obj, dict):
        return req

    w = int(ref_obj.get("width") or 0)
    h = int(ref_obj.get("height") or 0)
    if (w <= 0 or h <= 0) and ref_obj.get("file_path"):
        try:
            fp = Path(str(ref_obj["file_path"]))
            if fp.exists():
                from PIL import Image

                with Image.open(fp) as im:
                    w, h = im.size
        except Exception:
            w, h = 0, 0
    if w <= 0 or h <= 0:
        return req

    ratio = w / float(h)
    if ratio < 0.90:
        if req in ("2:3", "4:5", "9:16"):
            return req
        if ratio <= 0.64:
            return "9:16"
        if ratio <= 0.74:
            return "2:3"
        return "4:5"
    if ratio > 1.12:
        if req in ("3:2", "16:9"):
            return req
        return "16:9" if ratio >= 1.58 else "3:2"
    return "1:1"


def plan_job_variations(
    theme: str,
    count: int = 6,
    start_index: int = 1,
    base_prompt: str = "",
    aspect_ratio: str = "1:1",
    model: str = "chrome-cdp/gemini",
    reference_mode: str = "prompt_only",
    reference_strength: str = "balanced",
    carrier_override: str = "auto",
    reference_ids: Optional[List[int]] = None,
    cycle_references: bool = True,
    preset_id: str = "",
    fixed_elements: Optional[Dict[str, Any]] = None,
    variation_axes: Optional[Dict[str, Any]] = None,
    existing_prompts: Optional[List[str]] = None,
    category: str = "",
    realism_mode: Optional[str] = None,
    subject_focus: str = "balanced",
    subject_focus_weights: Optional[Dict[str, Any]] = None,
    aspect_ratio_weights: Optional[Dict[str, Any]] = None,
    reverse_prompt_config: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """
    Plans `count` distinct turns starting at `start_index` (scales cleanly from 1 to 1000+):
    1. Model capability validation (`supports_reference_image`).
    2. Reference pairing and optional cycling (`cycle_references`).
    3. Distinct variation axes across only enabled axes (Camera, Composition, Lighting, Atmosphere, Custom Axis).
    4. Zero duplicate `(prompt_final, reference_id)` pairs even at 1,000-image scale.
    """
    model_info = PROVIDER_MODELS.get(model) or PROVIDER_MODELS["chrome-cdp/gemini"]
    refs = list(reference_ids or []) if reference_mode != "prompt_only" else []
    is_ref_to_prompt = reference_mode == "ref_to_prompt"
    match_ref_orientation = (
        bool(reverse_prompt_config.get("match_ref_orientation", True))
        if isinstance(reverse_prompt_config, dict)
        else True
    )
    ref_obj_map: Dict[int, Dict[str, Any]] = {}
    if is_ref_to_prompt and refs and match_ref_orientation:
        for rid in set(refs):
            try:
                robj = db.get_reference(int(rid))
                if robj:
                    ref_obj_map[int(rid)] = robj
            except Exception:
                continue

    if refs and not is_ref_to_prompt and not model_info.get("supports_reference_image", True):
        raise ValueError(
            f"Selected model '{model_info['label']}' does not support reference image inputs. "
            "Switch to a model with reference support or select 'Prompt Only' mode."
        )

    eff_realism = normalize_realism_mode(
        realism_mode,
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )
    resolved_fixed, resolved_axes = resolve_axes_and_fixed(
        preset_id=preset_id,
        fixed_elements=fixed_elements,
        variation_axes=variation_axes,
        reference_mode=reference_mode,
        reference_strength=reference_strength,
    )
    raw_va = variation_axes if isinstance(variation_axes, dict) else {}
    raw_ea = raw_va.get("enabled_axes") if isinstance(raw_va.get("enabled_axes"), dict) else {}
    has_explicit_custom_axes = bool(
        (raw_ea.get("color_palettes") and raw_va.get("color_palettes"))
        or (raw_ea.get("surface_mediums") and raw_va.get("surface_mediums"))
        or (raw_ea.get("custom_axis") and raw_va.get("custom_axis"))
        or (raw_ea.get("custom_axis_2") and raw_va.get("custom_axis_2"))
    )
    is_default_generic_setup = (
        (preset_id or "").strip() in ("", "auto_universal")
        and not str(resolved_fixed.get("subject") or "").strip()
        and str(resolved_fixed.get("style") or "").strip().lower().rstrip(".") in _GENERIC_DEFAULT_STYLE_SNIPPETS
        and not has_explicit_custom_axes
    )
    if (
        not refs
        and eff_realism == "real_world"
        and is_vague_aesthetic_theme(theme)
        and is_default_generic_setup
    ):
        synth = _synthesize_contextual_axes(
            theme=theme,
            base_prompt=base_prompt,
            category=category,
            realism_mode=eff_realism,
        )
        resolved_fixed, resolved_axes = resolve_axes_and_fixed(
            preset_id="",
            fixed_elements=synth.get("fixed_elements"),
            variation_axes=synth.get("variation_axes"),
            reference_mode=reference_mode,
            reference_strength=reference_strength,
        )

    enabled_axes = resolved_axes.get("enabled_axes") or dict(DEFAULT_ENABLED_AXES)
    angles = resolved_axes["camera_angles"]
    lights = resolved_axes["lighting"]
    comps = resolved_axes["compositions"]
    atmos = resolved_axes["atmospheres"]
    palettes_pool = resolved_axes.get("color_palettes") or []
    mediums_pool = resolved_axes.get("surface_mediums") or []
    custom_pool = resolved_axes.get("custom_axis") or []
    custom_label = resolved_axes.get("custom_axis_label") or "Custom Variation Axis"
    custom_pool_2 = resolved_axes.get("custom_axis_2") or []
    custom_label_2 = resolved_axes.get("custom_axis_2_label") or "Custom Variation Axis 2"

    # Compute raw Cartesian capacity across enabled axes so large sets (100-1000+) seamlessly layer nuances
    raw_capacity = 1
    if enabled_axes.get("camera_angles", True) and angles:
        raw_capacity *= len(angles)
    if enabled_axes.get("compositions", True) and comps:
        raw_capacity *= len(comps)
    if enabled_axes.get("lighting", True) and lights:
        raw_capacity *= len(lights)
    if enabled_axes.get("atmospheres", True) and atmos:
        raw_capacity *= len(atmos)
    if enabled_axes.get("color_palettes", False) and palettes_pool:
        raw_capacity *= len(palettes_pool)
    if enabled_axes.get("surface_mediums", False) and mediums_pool:
        raw_capacity *= len(mediums_pool)
    if enabled_axes.get("custom_axis", False) and custom_pool:
        raw_capacity *= len(custom_pool)
    if enabled_axes.get("custom_axis_2", False) and custom_pool_2:
        raw_capacity *= len(custom_pool_2)

    used_prompts: set[str] = {p.strip().lower() for p in (existing_prompts or []) if p}
    ref_use_counts: Dict[int, int] = {}
    planned_turns: List[Dict[str, Any]] = []
    tier_schedule = build_focus_tier_schedule(
        count=count,
        subject_focus=subject_focus,
        weights=subject_focus_weights,
        start_index=start_index,
    )
    ratio_schedule = build_aspect_ratio_schedule(
        count=count,
        fallback_ratio=aspect_ratio,
        weights=aspect_ratio_weights,
        start_index=start_index,
    )

    active_pools: Dict[str, List[str]] = {}
    if enabled_axes.get("camera_angles", True) and angles:
        active_pools["camera_angle"] = angles
    if enabled_axes.get("compositions", True) and comps:
        active_pools["composition"] = comps
    if enabled_axes.get("lighting", True) and lights:
        active_pools["lighting"] = lights
    if enabled_axes.get("atmospheres", True) and atmos:
        active_pools["atmosphere"] = atmos
    if enabled_axes.get("color_palettes", False) and palettes_pool:
        active_pools["color_palette"] = palettes_pool
    if enabled_axes.get("surface_mediums", False) and mediums_pool:
        active_pools["surface_medium"] = mediums_pool
    if enabled_axes.get("custom_axis", False) and custom_pool:
        active_pools["custom_axis"] = custom_pool
    if enabled_axes.get("custom_axis_2", False) and custom_pool_2:
        active_pools["custom_axis_2"] = custom_pool_2

    seed_key = f"{theme.strip().lower()}|{category.strip().lower()}|{preset_id.strip().lower()}"
    ortho_schedule = _build_orthogonal_axis_schedule(
        pools=active_pools,
        count=count,
        start_index=start_index,
        seed_key=seed_key,
    )

    for offset in range(count):
        idx = start_index + offset  # 1-based index in the job
        zero_idx = idx - 1
        turn_focus_tier = tier_schedule[offset] if offset < len(tier_schedule) else "balanced"
        turn_ratio = ratio_schedule[offset] if offset < len(ratio_schedule) else aspect_ratio
        ortho_item = ortho_schedule[offset] if offset < len(ortho_schedule) else {}

        # Determine reference_id for this turn (unique_ref_per_shot wins over cycle_references in ref_to_prompt mode)
        is_unique_ref_mode = is_ref_to_prompt and bool(
            (reverse_prompt_config or {}).get("unique_ref_per_shot", True)
        )
        ref_id: Optional[int] = None
        if refs:
            if offset < len(refs):
                ref_id = refs[offset]
            elif cycle_references and not is_unique_ref_mode:
                ref_id = refs[zero_idx % len(refs)]
            else:
                ref_id = None

        ref_reused = False
        if ref_id is not None:
            prev_uses = ref_use_counts.get(ref_id, 0)
            ref_reused = prev_uses > 0
            ref_use_counts[ref_id] = prev_uses + 1

        reuse_shift = ref_use_counts.get(ref_id, 0) if ref_id is not None else 0
        cycle_tier = zero_idx // max(1, raw_capacity)
        attempt = 0
        while True:
            step = zero_idx + attempt + reuse_shift
            n_angles = len(angles)
            n_comps = len(comps)
            n_lights = len(lights)
            n_atmos = len(atmos)
            if attempt == 0 and ortho_item:
                turn_axes: Dict[str, Any] = {
                    "camera_angle": ortho_item.get("camera_angle", ""),
                    "composition": ortho_item.get("composition", ""),
                    "lighting": ortho_item.get("lighting", ""),
                    "atmosphere": ortho_item.get("atmosphere", ""),
                }
                if "color_palette" in ortho_item:
                    turn_axes["color_palette"] = ortho_item["color_palette"]
                if "surface_medium" in ortho_item:
                    turn_axes["surface_medium"] = ortho_item["surface_medium"]
                if "custom_axis" in ortho_item:
                    turn_axes["custom_axis"] = ortho_item["custom_axis"]
                    turn_axes["custom_axis_label"] = custom_label
                if "custom_axis_2" in ortho_item:
                    turn_axes["custom_axis_2"] = ortho_item["custom_axis_2"]
                    turn_axes["custom_axis_2_label"] = custom_label_2
            else:
                # Collision fallback (attempt > 0): offset stratified item across pools
                def _shifted(pool_name: str, pool: List[str], mult: int) -> str:
                    if not pool:
                        return ""
                    base_val = ortho_item.get(pool_name)
                    try:
                        base_i = pool.index(base_val) if base_val in pool else (step % len(pool))
                    except Exception:
                        base_i = step % len(pool)
                    return pool[(base_i + attempt * mult) % len(pool)]

                turn_axes = {
                    "camera_angle": _shifted("camera_angle", angles, 1) if (enabled_axes.get("camera_angles", True) and n_angles > 0) else "",
                    "composition": _shifted("composition", comps, 3) if (enabled_axes.get("compositions", True) and n_comps > 0) else "",
                    "lighting": _shifted("lighting", lights, 5) if (enabled_axes.get("lighting", True) and n_lights > 0) else "",
                    "atmosphere": _shifted("atmosphere", atmos, 7) if (enabled_axes.get("atmospheres", True) and n_atmos > 0) else "",
                }
                if enabled_axes.get("color_palettes", False) and palettes_pool:
                    turn_axes["color_palette"] = _shifted("color_palette", palettes_pool, 11)
                if enabled_axes.get("surface_mediums", False) and mediums_pool:
                    turn_axes["surface_medium"] = _shifted("surface_medium", mediums_pool, 13)
                if enabled_axes.get("custom_axis", False) and custom_pool:
                    turn_axes["custom_axis"] = _shifted("custom_axis", custom_pool, 2)
                    turn_axes["custom_axis_label"] = custom_label
                if enabled_axes.get("custom_axis_2", False) and custom_pool_2:
                    turn_axes["custom_axis_2"] = _shifted("custom_axis_2", custom_pool_2, 19)
                    turn_axes["custom_axis_2_label"] = custom_label_2

            turn_axes, turn_enabled_axes, turn_custom_label = _apply_focus_tier_axes_override(
                turn_axes=turn_axes,
                enabled_axes=enabled_axes,
                focus_tier=turn_focus_tier,
                theme=theme,
                category=category,
                step=step,
            )
            if turn_focus_tier == "balanced":
                turn_custom_label = custom_label

            nuance = ""
            if cycle_tier > 0 or attempt > 0:
                nuance = MICRO_VARIATION_NUANCES[(cycle_tier + attempt + step) % len(MICRO_VARIATION_NUANCES)]

            if is_ref_to_prompt:
                if ref_id is not None and match_ref_orientation:
                    turn_ratio = resolve_ref_matched_aspect_ratio(
                        ref_obj_map.get(int(ref_id)),
                        turn_ratio,
                        match_ref_orientation=True,
                    )
                if ref_id is not None:
                    prompt_final = (
                        f"[Pending Ref → Prompt analysis] {theme.strip()} — "
                        f"awaiting Turn-0 Vibe-First DNA extraction from Ref #{ref_id}."
                    )
                else:
                    prompt_final = (
                        f"[Pending Ref → Prompt analysis] {theme.strip()} — "
                        "no reference attached for Turn-0 DNA extraction."
                    )
                break

            prompt_final = compose_prompt_from_axes(
                theme=theme,
                base_prompt=base_prompt,
                aspect_ratio=turn_ratio,
                fixed_elements=resolved_fixed,
                turn_axes=turn_axes,
                has_reference=(ref_id is not None and not is_ref_to_prompt),
                reference_reused=ref_reused,
                reference_strength=reference_strength,
                carrier_override=carrier_override,
                variation_number=idx,
                enabled_axes=turn_enabled_axes,
                custom_axis_label=turn_custom_label,
                custom_axis_2_label=custom_label_2,
                nuance_tag=nuance,
                category=category,
                realism_mode=realism_mode,
                subject_focus=turn_focus_tier,
            )
            norm = prompt_final.strip().lower()
            if norm not in used_prompts or attempt >= 24:
                used_prompts.add(norm)
                break
            attempt += 1

        turn_axes["aspect_ratio"] = turn_ratio
        if is_ref_to_prompt:
            turn_axes["reverse_prompt_ready"] = False
        planned_turns.append(
            {
                "index_num": idx,
                "prompt_final": prompt_final,
                "reference_id": ref_id,
                "fixed_elements": resolved_fixed,
                "variation_axes": turn_axes,
                "aspect_ratio": turn_ratio,
                "model": model,
                "is_locked": False,
                "status": "planned",
            }
        )

    return planned_turns


def mutate_generation_variation(
    job: Dict[str, Any],
    generation: Dict[str, Any],
    existing_prompts: List[str],
) -> Dict[str, Any]:
    """
    Rotates the active variation axes of a single generation to produce a fresh,
    non-duplicate `prompt_final` (used when regenerating a turn or resolving similarity).
    """
    resolved_fixed, resolved_axes = resolve_axes_and_fixed(
        preset_id=job.get("preset_id") or "",
        fixed_elements=job.get("fixed_elements"),
        variation_axes=job.get("variation_axes"),
        reference_mode=job.get("reference_mode") or "prompt_only",
        reference_strength=str(job.get("reference_strength") or "balanced"),
    )
    enabled_axes = resolved_axes.get("enabled_axes") or dict(DEFAULT_ENABLED_AXES)
    angles = resolved_axes["camera_angles"]
    lights = resolved_axes["lighting"]
    comps = resolved_axes["compositions"]
    atmos = resolved_axes["atmospheres"]
    palettes_pool = resolved_axes.get("color_palettes") or []
    mediums_pool = resolved_axes.get("surface_mediums") or []
    custom_pool = resolved_axes.get("custom_axis") or []
    custom_label = resolved_axes.get("custom_axis_label") or "Custom Variation Axis"
    custom_pool_2 = resolved_axes.get("custom_axis_2") or []
    custom_label_2 = resolved_axes.get("custom_axis_2_label") or "Custom Variation Axis 2"

    current_axes = generation.get("variation_axes") or {}
    used = {p.strip().lower() for p in existing_prompts if p}
    used.add((generation.get("prompt_final") or "").strip().lower())

    idx = int(generation.get("index_num") or 1)
    ref_id = generation.get("reference_id")

    for shift in range(1, 24):
        step = idx + shift * 3
        new_axes: Dict[str, Any] = {
            "camera_angle": angles[step % len(angles)] if (enabled_axes.get("camera_angles", True) and angles) else "",
            "composition": comps[(step + shift * 2) % len(comps)] if (enabled_axes.get("compositions", True) and comps) else "",
            "lighting": lights[(step + shift * 5) % len(lights)] if (enabled_axes.get("lighting", True) and lights) else "",
            "atmosphere": atmos[(step + shift * 7) % len(atmos)] if (enabled_axes.get("atmospheres", True) and atmos) else "",
        }
        if enabled_axes.get("color_palettes", False) and palettes_pool:
            new_axes["color_palette"] = palettes_pool[(step + shift * 11) % len(palettes_pool)]
        if enabled_axes.get("surface_mediums", False) and mediums_pool:
            new_axes["surface_medium"] = mediums_pool[(step + shift * 13) % len(mediums_pool)]
        if enabled_axes.get("custom_axis", False) and custom_pool:
            new_axes["custom_axis"] = custom_pool[(step + shift * 17) % len(custom_pool)]
            new_axes["custom_axis_label"] = custom_label
        if enabled_axes.get("custom_axis_2", False) and custom_pool_2:
            new_axes["custom_axis_2"] = custom_pool_2[(step + shift * 19) % len(custom_pool_2)]
            new_axes["custom_axis_2_label"] = custom_label_2

        saved_tier = str(current_axes.get("focus_tier") or job.get("subject_focus") or "balanced")
        if saved_tier == "weighted_mix":
            saved_tier = "hero_spotlight"
        new_axes, mut_enabled_axes, mut_custom_label = _apply_focus_tier_axes_override(
            turn_axes=new_axes,
            enabled_axes=enabled_axes,
            focus_tier=saved_tier,
            theme=job["theme"],
            category=str(job.get("category") or ""),
            step=step + shift,
        )
        if saved_tier == "balanced":
            mut_custom_label = custom_label

        if new_axes == current_axes and shift < 12:
            continue
        eff_ratio = str(
            generation.get("aspect_ratio")
            or current_axes.get("aspect_ratio")
            or job.get("aspect_ratio")
            or "1:1"
        )
        new_axes["aspect_ratio"] = eff_ratio
        nuance = MICRO_VARIATION_NUANCES[shift % len(MICRO_VARIATION_NUANCES)] if shift >= 6 else ""
        new_prompt = compose_prompt_from_axes(
            theme=job["theme"],
            base_prompt=job.get("base_prompt") or "",
            aspect_ratio=eff_ratio,
            fixed_elements=resolved_fixed,
            turn_axes=new_axes,
            has_reference=bool(ref_id),
            reference_reused=True,
            reference_strength=str(job.get("reference_strength") or "balanced"),
            carrier_override=str(job.get("carrier_override") or "auto"),
            variation_number=idx,
            strong_variation=True,
            enabled_axes=mut_enabled_axes,
            custom_axis_label=mut_custom_label,
            custom_axis_2_label=custom_label_2,
            nuance_tag=nuance,
            category=str(job.get("category") or ""),
            realism_mode=job.get("realism_mode"),
            subject_focus=saved_tier,
        )
        if new_prompt.strip().lower() not in used:
            return {
                "prompt_final": new_prompt,
                "variation_axes": new_axes,
                "fixed_elements": resolved_fixed,
            }

    return {
        "prompt_final": generation.get("prompt_final") or "",
        "variation_axes": current_axes,
        "fixed_elements": resolved_fixed,
    }


# =============================================================================
# 3-Tier AI Axes & Continuity Suggestion Engine
# =============================================================================
def _build_craft_guardrail_instructions(
    theme: str,
    category: str = "",
    realism_mode: str = "real_world",
) -> str:
    rm = normalize_realism_mode(
        realism_mode,
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )
    if rm == "creative_fantasy":
        return (
            "REALISM MODE (`creative_fantasy`): Imaginative, stylized, glowing, or fantasy concept art elements are allowed.\n"
        )
    if rm == "studio_clean":
        return (
            "REALISM MODE (`studio_clean`): Use clean editorial lighting and authentic physical materials. Avoid CGI buzzwords (`8k`, `octane render`, `3D void`).\n"
        )
    return (
        "CRITICAL REAL-WORLD CRAFT PHYSICS & ANTI-AI GUARDRAILS (`real_world` mode — 100% physically plausible in everyday life):\n"
        "- Act as a Documentary Photographer & Master Real-World Craftsperson, NEVER a CGI/fantasy concept artist.\n"
        "- TRAP KEYWORD RULE #1 ('3D Tattoo' / 'Metallic Tattoo'): A real tattoo is 100% FLAT 2D dermal pigment settled under intact human skin pores using trompe-l'oeil drop-shadow shading (`3RL-9RS` needle weights). NEVER describe carved flesh holes (`3D void`, `cavity`, `embedded in skin`), raised 3D metal topography, or glowing LEDs.\n"
        "- TRAP KEYWORD RULE #2 ('3D Pencil Art' / '3D Drawing' / Sketch / Watercolor / Acrylic): Real artwork is 100% FLAT physical graphite/charcoal/paint strokes inside textured paper or canvas tooth on a real desk. NEVER describe objects floating physically off the page, self-luminous glow, or 3D clay renders.\n"
        "- TRAP KEYWORD RULE #3 ('3D Nail' / Fashion): Keep manicures wearable on natural 5-finger hands with real cuticle texture, and outfits sewable/wearable in lived-in everyday light.\n"
        "- TRAP KEYWORD RULE #4 (Vague / Mood Buzzword Tags like 'Aesthetic flower wallpaper', 'Cute pastel background', 'Cozy minimal aesthetic'): NEVER repeat empty mood words (`aesthetic`, `dreamy`, `pastel vibes`, `luminous`, `iridescent`, `4K retinal clarity`, or generic `'flowers'`). Concretize into real-world botanical species or physical objects + real tactile surface carriers (limewash plaster, seamless full-bleed handmade cotton paper, cold-press watercolor paper, sheer linen) + subtle everyday imperfections + full-bleed edge-to-edge lockscreen negative space (never draw paper borders or deckle-edge tabletop margins). Rotate 6 distinct physical medium × subject archetypes inside `custom_axis`.\n"
        "- STRICTLY BANNED AI-SLOP WORDS: `hyper-realistic`, `surreal`, `ethereal`, `mystical`, `3D void`, `surface topography`, `raised metallic filigree`, `extreme depth of field`, `creamy bokeh`, `8k`, `octane render`, `artisanal precision`, `iridescent`, `aurora backlight`, `retinal clarity`.\n"
    )


def build_axes_suggestion_prompt(
    theme: str,
    base_prompt: str = "",
    has_reference: bool = False,
    category: str = "",
    realism_mode: str = "real_world",
) -> str:
    eff_rm = normalize_realism_mode(
        realism_mode,
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )
    ref_note = (
        "Also analyze the attached reference image to extract its exact visual medium, lighting mood, and color palette (grounding any synthetic AI traits into physically real materials). "
        if has_reference
        else ""
    )
    base_note = (
        f"Base visual direction: \"{base_prompt.strip()}\". "
        if base_prompt and base_prompt.strip()
        else ""
    )
    cat_note = f" (Category: {category.strip()})" if category and category.strip() else ""
    guardrail_block = _build_craft_guardrail_instructions(
        theme=theme, category=category, realism_mode=eff_rm
    )
    role_title = (
        "Grounded Documentary Photographer & Master Real-World Craftsperson"
        if eff_rm == "real_world"
        else "Senior Visual Creative Director"
    )
    return (
        f"You are a {role_title} planning a cohesive multi-shot image set for the theme: \"{theme.strip()}\"{cat_note}. "
        f"{base_note}{ref_note}"
        "Determine whether camera angle rotation makes sense for this theme (for wallpapers, 2D paintings/drawings on paper, or straight-on front-facing portraits, set `enabled_axes.camera_angles` to false and instead use `custom_axis` for brushwork/motif/pose variations).\n"
        f"{guardrail_block}"
        "CRITICAL CONCISENESS RULE: Keep every single variation option SHORT (6 to 12 words max) in plain natural English and subject-flexible (control spatial framing, negative space, natural light, and craft stroke/surface rhythm without forcing rigid unrelated props). Keep each `fixed_elements` value under 14 words.\n"
        "Design a custom set of Locked Continuity Elements plus Variation Axes (6 distinct options per enabled axis) tailored 100% to this specific theme.\n"
        "IMPORTANT: Do NOT generate any image right now — reply ONLY with a single valid JSON object in this exact schema:\n"
        "```json\n"
        "{\n"
        '  "fixed_elements": {\n'
        '    "subject": "Concise description of the locked primary subject / physical craft",\n'
        '    "style": "Specific real-world medium, natural camera optics, or hand-applied technique",\n'
        '    "color_palette": "Specific natural color palette tailored to this theme",\n'
        '    "brand_mood": "Core authentic tone and mood"\n'
        "  },\n"
        '  "variation_axes": {\n'
        '    "enabled_axes": {\n'
        '      "camera_angles": true,\n'
        '      "compositions": true,\n'
        '      "lighting": true,\n'
        '      "atmospheres": true,\n'
        '      "color_palettes": true,\n'
        '      "surface_mediums": true,\n'
        '      "custom_axis": true,\n'
        '      "custom_axis_2": false\n'
        "    },\n"
        '    "custom_axis_label": "Primary Subject/Motif Axis",\n'
        '    "custom_axis_2_label": "Secondary Action/Detail Axis",\n'
        '    "camera_angles": [\n'
        '      "6 distinct natural camera angles (or 1 straight-on rule if disabled)"\n'
        "    ],\n"
        '    "compositions": [\n'
        '      "6 distinct framing, layout, or placement compositions"\n'
        "    ],\n"
        '    "lighting": [\n'
        '      "6 distinct natural lighting setups"\n'
        "    ],\n"
        '    "atmospheres": [\n'
        '      "6 distinct real-world settings, skin placements, or paper/canvas grounds"\n'
        "    ],\n"
        '    "color_palettes": [\n'
        '      "6 distinct curated 2-4 tone natural colorways to rotate across the batch"\n'
        "    ],\n"
        '    "surface_mediums": [\n'
        '      "6 distinct real-world media or material finishes (35mm photo, pressed paper, matte gouache, linen, sheer gel...)"\n'
        "    ],\n"
        '    "custom_axis": [\n'
        '      "6 distinct subject/motif/styling variations physically real for this theme"\n'
        "    ],\n"
        '    "custom_axis_2": [\n'
        '      "Optional secondary variations (action, pose, accent props, state)"\n'
        "    ]\n"
        "  }\n"
        "}\n"
        "```"
    )


def build_external_master_prompt(
    theme: str = "",
    base_prompt: str = "",
    template_kind: str = "adaptive",
    target_count: int = 20,
    metadata_language: str = "English",
    category: str = "",
    realism_mode: str = "real_world",
) -> str:
    """
    Generates a copy-ready Master Prompt users can paste into any external AI
    (ChatGPT, Gemini, Claude, Grok) to co-design their exact Studio JSON configuration
    and import/paste it back into CreateScreen or PlanScreen.
    """
    eff_rm = normalize_realism_mode(
        realism_mode,
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )
    theme_txt = theme.strip() or "<INSERT YOUR TOPIC / SUBJECT HERE — e.g. 3D Tattoo / Charcoal Portraits / Streetwear Outfits>"
    base_txt = base_prompt.strip() or "<Optional style direction, placement, or real-world craft notes>"

    kind_guidance = {
        "wallpaper": "This is a WALLPAPER / SCREEN ART set. Set `enabled_axes.camera_angles = false` (never rotate tilted cameras!). Focus on clean negative space for clocks/widgets, `compositions`, `lighting`, `atmospheres`, and use `custom_axis` for visual motif / color gradient flow.",
        "painting": "This is a HAND-DRAWN / PAINTING / FINE ART set (pencil, charcoal, watercolor, acrylic, oil, ink). Set `enabled_axes.camera_angles = false` so it stays flat physical artwork on textured paper/canvas. Focus on `compositions`, natural desk/window `lighting`, paper/canvas `atmospheres`, and use `custom_axis` for real pencil/brush stroke variation.",
        "front_facing": "This is a FRONT-FACING / SYMMETRICAL HERO set. Set `enabled_axes.camera_angles = false` and explicitly lock strict straight-on eye-level 0-degree front perspective inside `fixed_elements.subject`. Use `compositions`, `lighting`, `atmospheres`, and `custom_axis` for expression / pose / styling variations.",
        "photography": "This is a NATURAL PHOTOGRAPHY set. Keep `camera_angles`, `compositions`, `lighting`, and `atmospheres` enabled with candid real-world camera optics and lived-in environments.",
    }.get(
        (template_kind or "adaptive").lower(),
        "Automatically decide whether `camera_angles` should be true or false (set false for wallpapers, flat paper drawings/paintings, or front-facing portraits) and activate `custom_axis` for craft-specific diversity.",
    )

    options_hint = (
        "12 to 25+ diverse options per enabled axis (to easily permute cleanly across large sets)"
        if target_count >= 100
        else (
            "8 to 15 diverse options per enabled axis (to easily permute cleanly across large sets)"
            if target_count >= 50
            else "6 distinct, non-overlapping options per enabled axis"
        )
    )

    sample_schema = {
        "theme": theme.strip() or "My Custom Image Set",
        "base_prompt": base_prompt.strip() or "Concise grounded presentation note (<= 16 words)",
        "aspect_ratio": "4:5",
        "realism_mode": eff_rm,
        "reference_strength": "balanced",
        "fixed_elements": {
            "subject": "Concise physical craft & focal motif rule (<= 14 words)",
            "style": "Concise real-world medium & camera optics (<= 14 words)",
            "color_palette": "Concise natural 3-5 tone palette (<= 12 words)",
            "brand_mood": "Concise authentic mood (<= 10 words)",
            "enabled_fixed": {
                "subject": True,
                "style": True,
                "color_palette": True,
                "brand_mood": eff_rm != "real_world",
            },
        },
        "variation_axes": {
            "enabled_axes": {
                "camera_angles": (template_kind or "").lower() == "photography",
                "compositions": True,
                "lighting": True,
                "atmospheres": True,
                "color_palettes": True,
                "surface_mediums": True,
                "custom_axis": True,
                "custom_axis_2": False,
            },
            "custom_axis_label": "Primary Subject / Motif Variation",
            "custom_axis_2_label": "Secondary Action / Detail Variation",
            "camera_angles": [
                "Provide 6-8 natural camera angles if camera_angles is true, or keep empty [] if disabled"
            ],
            "compositions": [
                "Option 1...", "Option 2...", "Option 3...", "Option 4...", "Option 5...", "Option 6..."
            ],
            "lighting": [
                "Option 1...", "Option 2...", "Option 3...", "Option 4...", "Option 5...", "Option 6..."
            ],
            "atmospheres": [
                "Option 1...", "Option 2...", "Option 3...", "Option 4...", "Option 5...", "Option 6..."
            ],
            "color_palettes": [
                "Optional rotating colorway 1...", "Colorway 2...", "Colorway 3...", "Colorway 4...", "Colorway 5...", "Colorway 6..."
            ],
            "surface_mediums": [
                "Optional rotating physical medium/finish 1...", "Medium 2...", "Medium 3...", "Medium 4...", "Medium 5...", "Medium 6..."
            ],
            "custom_axis": [
                "Option 1...", "Option 2...", "Option 3...", "Option 4...", "Option 5...", "Option 6..."
            ],
            "custom_axis_2": [
                "Optional secondary axis option 1...", "Option 2..."
            ],
        },
    }
    schema_json = json.dumps(sample_schema, indent=2, ensure_ascii=False)
    guardrail_block = _build_craft_guardrail_instructions(
        theme=theme, category=category, realism_mode=eff_rm
    )

    return (
        "Act as a Grounded Documentary Photographer, Master Craftsperson & Prompt Architect.\n"
        f"I am creating a batch of ~{max(1, target_count)} consistent, authentic images that must NOT look waxy, plastic, or fake AI-generated.\n\n"
        f"- **Theme / Subject:** {theme_txt}\n"
        f"- **Category:** {category.strip() or 'Auto'} · **Realism Mode:** `{eff_rm}`\n"
        f"- **Extra Notes / Visual Direction:** {base_txt}\n"
        f"- **Structure Guidance:** {kind_guidance}\n"
        f"- **Caption Language Target:** {metadata_language}\n\n"
        f"{guardrail_block}\n"
        "Please ask clarifying questions only if critical, OR directly generate a ready-to-import Studio Configuration.\n"
        f"Provide {options_hint}, keeping visual prompts in plain natural English.\n"
        "**CRITICAL SWEET-SPOT RULE (avoid bloated prompts!):** Keep `base_prompt` <= 16 words, each `fixed_elements` field <= 14 words, and EVERY option inside `variation_axes` strictly **6 to 12 words** focusing on spatial composition, natural light, negative space, and real physical material texture. Set `reference_strength` to `\"balanced\"`, `\"fashion_vibe\"`, `\"character_lock\"`, `\"layout_map\"`, `\"subject_keep\"`, or `\"style_only\"`.\n\n"
        "Return a **single valid JSON code block** using this exact structure so I can paste/import it straight back into my app:\n"
        f"```json\n{schema_json}\n```"
    )


def _extract_list_alias(mapping: Dict[str, Any], *keys: str) -> List[str]:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, list):
            cleaned = [str(x).strip() for x in val if str(x).strip()]
            if cleaned:
                return cleaned
        elif isinstance(val, str) and val.strip():
            parts = [p.strip() for p in val.replace("\n", ";").split(";") if p.strip()]
            if parts:
                return parts
    return []


def parse_external_axes_import(text: str) -> Optional[Dict[str, Any]]:
    """
    Flexibly parses JSON (including Markdown fenced code blocks or partial schemas)
    produced by an external AI assistant (ChatGPT / Gemini / Claude / Grok) or user upload.
    Accepts full configs, partial enabled_axes, custom_axis, and alternate key names.
    """
    if not text or not text.strip():
        return None
    cleaned = text.strip()
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    first_b = cleaned.find("{")
    last_b = cleaned.rfind("}")
    if first_b != -1 and last_b > first_b:
        blocks.append(cleaned[first_b : last_b + 1])

    for cand in reversed(blocks):
        try:
            parsed = json.loads(cand)
            if not isinstance(parsed, dict):
                continue

            fe = parsed.get("fixed_elements") or parsed.get("continuity") or {}
            va = parsed.get("variation_axes") or parsed.get("axes") or {}
            if not isinstance(fe, dict):
                fe = {}
            if not isinstance(va, dict):
                va = {}

            # Also tolerate flat keys at root if user pasted flat JSON
            source_va = va if va else parsed

            angles = _extract_list_alias(source_va, "camera_angles", "camera_angle", "angles", "perspectives")
            comps = _extract_list_alias(source_va, "compositions", "composition", "framing", "layouts")
            lights = _extract_list_alias(source_va, "lighting", "lighting_setups", "light")
            atmos = _extract_list_alias(source_va, "atmospheres", "atmosphere", "settings", "backgrounds", "environments")
            color_palettes = _extract_list_alias(source_va, "color_palettes", "color_palette", "palettes", "colorways")
            surface_mediums = _extract_list_alias(source_va, "surface_mediums", "surface_medium", "mediums", "materials", "styles")
            custom_axis = _extract_list_alias(source_va, "custom_axis", "custom", "motif_variations", "style_variations")
            custom_label = str(
                source_va.get("custom_axis_label")
                or parsed.get("custom_axis_label")
                or "Custom Variation Axis"
            ).strip() or "Custom Variation Axis"
            custom_axis_2 = _extract_list_alias(
                source_va,
                "custom_axis_2",
                "custom_2",
                "secondary_axis",
                "detail_variations",
                "action_variations",
            )
            custom_label_2 = str(
                source_va.get("custom_axis_2_label")
                or parsed.get("custom_axis_2_label")
                or "Custom Variation Axis 2"
            ).strip() or "Custom Variation Axis 2"

            # Must have at least 2 options in at least ONE axis to be a valid axes config
            total_options = (
                len(angles)
                + len(comps)
                + len(lights)
                + len(atmos)
                + len(color_palettes)
                + len(surface_mediums)
                + len(custom_axis)
                + len(custom_axis_2)
            )
            if total_options < 2 and not fe:
                continue

            raw_enabled = source_va.get("enabled_axes") or parsed.get("enabled_axes")
            if isinstance(raw_enabled, dict):
                enabled_axes = normalize_enabled_axes(
                    raw_enabled=raw_enabled,
                    has_custom_pool=bool(custom_axis),
                    has_custom_pool_2=bool(custom_axis_2),
                    has_color_palettes=bool(color_palettes),
                    has_surface_mediums=bool(surface_mediums),
                )
            else:
                enabled_axes = {
                    "camera_angles": len(angles) > 0,
                    "compositions": len(comps) > 0 or total_options == 0,
                    "lighting": len(lights) > 0 or total_options == 0,
                    "atmospheres": len(atmos) > 0 or total_options == 0,
                    "color_palettes": len(color_palettes) > 0,
                    "surface_mediums": len(surface_mediums) > 0,
                    "custom_axis": len(custom_axis) > 0,
                    "custom_axis_2": len(custom_axis_2) > 0,
                }

            enabled_fixed = normalize_enabled_fixed(fe)

            parsed_rm = normalize_realism_mode(
                str(parsed.get("realism_mode") or "").strip(),
                default="real_world",
            )
            clean_fn = lambda s: sanitize_ai_slop_terms(str(s or "").strip(), realism_mode=parsed_rm)

            out: Dict[str, Any] = {
                "fixed_elements": {
                    "subject": clean_fn(fe.get("subject") or parsed.get("subject") or ""),
                    "style": clean_fn(fe.get("style") or parsed.get("style") or ""),
                    "color_palette": clean_fn(fe.get("color_palette") or fe.get("palette") or parsed.get("color_palette") or ""),
                    "brand_mood": clean_fn(fe.get("brand_mood") or fe.get("mood") or parsed.get("brand_mood") or ""),
                    "enabled_fixed": enabled_fixed,
                },
                "variation_axes": {
                    "camera_angles": [clean_fn(x) for x in (angles or []) if clean_fn(x)],
                    "compositions": [clean_fn(x) for x in (comps or []) if clean_fn(x)],
                    "lighting": [clean_fn(x) for x in (lights or []) if clean_fn(x)],
                    "atmospheres": [clean_fn(x) for x in (atmos or []) if clean_fn(x)],
                    "color_palettes": [clean_fn(x) for x in (color_palettes or []) if clean_fn(x)],
                    "surface_mediums": [clean_fn(x) for x in (surface_mediums or []) if clean_fn(x)],
                    "custom_axis": [clean_fn(x) for x in (custom_axis or []) if clean_fn(x)],
                    "custom_axis_label": custom_label,
                    "custom_axis_2": [clean_fn(x) for x in (custom_axis_2 or []) if clean_fn(x)],
                    "custom_axis_2_label": custom_label_2,
                    "enabled_axes": enabled_axes,
                },
            }
            if parsed.get("theme"):
                out["theme"] = str(parsed["theme"]).strip()
            if parsed.get("base_prompt"):
                out["base_prompt"] = clean_fn(parsed["base_prompt"])
            if parsed.get("aspect_ratio") and str(parsed["aspect_ratio"]).strip() in ASPECT_RATIOS:
                out["aspect_ratio"] = str(parsed["aspect_ratio"]).strip()
            if parsed.get("reference_strength"):
                out["reference_strength"] = normalize_reference_strength(
                    str(parsed["reference_strength"]).strip(), default="balanced"
                )
            if parsed.get("realism_mode"):
                out["realism_mode"] = parsed_rm
            return out
        except Exception:
            continue
    return None


def parse_suggested_axes_json(text: str) -> Optional[Dict[str, Any]]:
    res = parse_external_axes_import(text)
    if not res:
        return None
    va = res.get("variation_axes") or {}
    # Require reasonable richness for AI Suggest autocomplete
    non_empty_axes = sum(
        1
        for k in ("camera_angles", "compositions", "lighting", "atmospheres", "custom_axis", "custom_axis_2")
        if len(va.get(k) or []) >= 2
    )
    if non_empty_axes < 2:
        return None
    return res


def _suggest_via_gemini_api(
    api_key: str,
    theme: str,
    base_prompt: str = "",
    image_path: Optional[str] = None,
    category: str = "",
    realism_mode: str = "real_world",
) -> Optional[Dict[str, Any]]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={api_key}"
    parts: List[Dict[str, Any]] = []
    has_ref = False

    if image_path:
        path_obj = Path(image_path)
        if path_obj.exists():
            try:
                raw_bytes = path_obj.read_bytes()
                info = inspect_image_bytes(raw_bytes)
                b64_img = base64.b64encode(raw_bytes).decode("ascii")
                parts.append(
                    {
                        "inline_data": {
                            "mime_type": info["mime_type"],
                            "data": b64_img,
                        }
                    }
                )
                has_ref = True
            except Exception:
                pass

    parts.append(
        {
            "text": build_axes_suggestion_prompt(
                theme=theme,
                base_prompt=base_prompt,
                has_reference=has_ref,
                category=category,
                realism_mode=realism_mode,
            )
        }
    )

    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.7},
    }
    resp = requests.post(url, json=payload, timeout=22)
    if resp.status_code != 200:
        return None
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        return None
    out_parts = ((candidates[0].get("content") or {}).get("parts")) or []
    text = "\n".join(str(p.get("text") or "") for p in out_parts)
    return parse_suggested_axes_json(text)


def _suggest_via_openai_api(
    api_key: str,
    theme: str,
    base_prompt: str = "",
    image_path: Optional[str] = None,
    category: str = "",
    realism_mode: str = "real_world",
) -> Optional[Dict[str, Any]]:
    url = "https://api.openai.com/v1/chat/completions"
    content_list: List[Dict[str, Any]] = []
    has_ref = False

    if image_path:
        path_obj = Path(image_path)
        if path_obj.exists():
            try:
                raw_bytes = path_obj.read_bytes()
                info = inspect_image_bytes(raw_bytes)
                b64_img = base64.b64encode(raw_bytes).decode("ascii")
                content_list.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{info['mime_type']};base64,{b64_img}"
                        },
                    }
                )
                has_ref = True
            except Exception:
                pass

    content_list.append(
        {
            "type": "text",
            "text": build_axes_suggestion_prompt(
                theme=theme,
                base_prompt=base_prompt,
                has_reference=has_ref,
                category=category,
                realism_mode=realism_mode,
            ),
        }
    )

    resp = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": "gpt-4o-mini",
            "messages": [{"role": "user", "content": content_list}],
            "temperature": 0.7,
        },
        timeout=22,
    )
    if resp.status_code != 200:
        return None
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        return None
    text = str((choices[0].get("message") or {}).get("content") or "")
    return parse_suggested_axes_json(text)


def _suggest_via_cdp_turn(
    engine: str,
    theme: str,
    base_prompt: str = "",
    timeout_sec: float = 15.0,
    category: str = "",
    realism_mode: str = "real_world",
) -> Optional[Dict[str, Any]]:
    from playwright.sync_api import sync_playwright
    from modules.image_providers.browser_cdp_provider import (
        _clear_composer_attachments,
        _find_or_open_engine_page,
        _inspect_generation_dom,
        _send_chat_message,
        check_cdp_status,
        get_preferred_online_cdp_port,
    )

    target_port = get_preferred_online_cdp_port()
    if not target_port or not check_cdp_status(cdp_port=target_port).get("connected"):
        return None

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{target_port}", timeout=8000)
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = _find_or_open_engine_page(context, engine)
        try:
            page.set_default_timeout(10000)
        except Exception:
            pass

        _clear_composer_attachments(page)
        before = _inspect_generation_dom(page)
        prev_count = int(before.get("assistantCount") or 0)
        prev_text = str(before.get("latestText") or "").strip()

        prompt = build_axes_suggestion_prompt(
            theme=theme,
            base_prompt=base_prompt,
            has_reference=False,
            category=category,
            realism_mode=realism_mode,
        )
        _send_chat_message(page, prompt)
        start = time.time()
        saw_new_turn = False

        while time.time() - start < timeout_sec:
            time.sleep(0.5)
            elapsed = time.time() - start
            state = _inspect_generation_dom(page)
            streaming = bool(state.get("streaming"))
            curr_count = int(state.get("assistantCount") or 0)
            latest_text = str(state.get("latestText") or "").strip()

            if curr_count > prev_count or (latest_text and latest_text != prev_text):
                saw_new_turn = True

            if not saw_new_turn and not streaming and elapsed >= 5.5:
                return None

            if saw_new_turn and latest_text and latest_text != prev_text:
                parsed = parse_suggested_axes_json(latest_text)
                if parsed:
                    return parsed
    return None


def _synthesize_contextual_axes(
    theme: str,
    base_prompt: str = "",
    category: str = "",
    realism_mode: str = "real_world",
) -> Dict[str, Any]:
    """
    Domain-aware smart fallback synthesizer when neither Official API nor Browser CDP is active.
    Prioritizes grounded Real-World Craft Physics (Tattoo, Hand-Drawn/3D Pencil Art, Nail, Fashion)
    before digital 3D/Fantasy branches so trap themes like '3D Tattoo' or '3D Pencil Art' never
    get polluted with CGI Blender/Octane tropes.
    """
    combined = f"{category} {theme} {base_prompt}".lower()
    cat_low = (category or "").strip().lower()
    clean_theme = theme.strip()
    eff_rm = normalize_realism_mode(
        realism_mode,
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )

    if eff_rm != "creative_fantasy":
        # 0A. Grounded Tattoo Craft (including "3D Tattoo" trompe-l'oeil ink shading)
        if cat_low == "tattoos" or any(
            kw in combined for kw in ("tattoo", "inked", "hình xăm", "flash sheet")
        ):
            is_3d_ink = "3d" in combined or "illusion" in combined
            return {
                "fixed_elements": {
                    "subject": (
                        f"Flat 2D dermal tattoo ink of {clean_theme} using trompe-l'oeil drop-shadow shading on intact skin"
                        if is_3d_ink
                        else f"Authentic matte tattoo ink design of {clean_theme} settled in real human skin pores"
                    ),
                    "style": "Unretouched candid tattoo shop smartphone/35mm photo, real needle line weights (3RL-9RS), natural skin texture",
                    "color_palette": "Matte carbon black tattoo ink, soft greywash dilution, natural warm human skin undertones",
                    "brand_mood": "Grounded real-world tattoo craftsmanship",
                },
                "variation_axes": {
                    "enabled_axes": {
                        "camera_angles": True,
                        "compositions": True,
                        "lighting": True,
                        "atmospheres": True,
                        "custom_axis": True,
                    },
                    "custom_axis_label": "Needle Shading & Body Placement",
                    "camera_angles": [
                        "Natural handheld close-up perpendicular to forearm or shoulder skin",
                        "Slight three-quarter candid angle showing natural arm curvature",
                        "Medium-close crop framing the healed tattoo cleanly in context",
                        "Relaxed eye-level studio chair perspective on upper arm",
                        "Straight-on unretouched close shot showing real skin pores",
                        "Gentle angled view capturing natural matte ink settle",
                    ],
                    "compositions": [
                        "Centered placement along natural muscle flow with breathable skin margins",
                        "Asymmetrical organic flow wrapping gently along the limb contour",
                        "Clean focal motif with open negative skin breaks for readability",
                        "Vertical forearm alignment with balanced upper and lower taper",
                        "Compact emblem composition with subtle secondary dotwork accents",
                        "Diagonal anatomical flow with clear separation between ink elements",
                    ],
                    "lighting": [
                        "Soft diffused tattoo studio daylight from a side window",
                        "Neutral indoor overhead shop light with zero harsh glare",
                        "Even overcast window illumination preserving true ink values",
                        "Gentle natural room light showing matte healed skin finish",
                        "Clean diffused ring-free ambient light without specular oil sheen",
                        "Warm everyday indoor afternoon light with soft shadow falloff",
                    ],
                    "atmospheres": [
                        "Real unretouched forearm skin in an everyday tattoo parlor",
                        "Natural outer arm placement against muted neutral indoor background",
                        "Healed matte tattoo on calm relaxed human skin",
                        "Candid studio bench backdrop softly out of natural focus",
                        "Plain clean parlor arm-rest context in ordinary daylight",
                        "Clean flat stencil/flash sheet study on heavyweight matte paper" if "flash" in combined else "Natural calf or shoulder blade skin with authentic pore grain",
                    ],
                    "custom_axis": [
                        "Crisp 3RL fine linework paired with smooth flat drop-shadow greywash" if is_3d_ink else "Fine 3RL contour lines with delicate whip-shaded stippling",
                        "Soft pepper-shaded cast shadow creating flat trompe-l'oeil depth on intact skin" if is_3d_ink else "Balanced blackwork solid fills with breathable skin-break highlights",
                        "Subtle angled ink shadow beneath motif edges without raised relief" if is_3d_ink else "Delicate botanical or geometric secondary accents in matching needle weight",
                        "Layered diluted greywash midtones fading cleanly into bare skin",
                        "Bold 7RL outer contour anchored by fine internal cross-hatching",
                        "Healed matte charcoal-black ink finish with organic hand-poked/coil rhythm",
                    ],
                },
            }

        # 0B. Grounded Hand-Drawn & Painted Art (including "3D Pencil Art" anamorphic sketchbook drawing)
        if cat_low == "art" or any(
            kw in combined
            for kw in (
                "pencil",
                "charcoal",
                "sketch",
                "watercolor",
                "acrylic",
                "gouache",
                "oil paint",
                "drawing",
                "pastel",
                "tranh",
                "vẽ",
                "chì",
            )
        ):
            is_3d_draw = "3d" in combined or "illusion" in combined or "anamorphic" in combined
            if is_3d_draw:
                return {
                    "fixed_elements": {
                        "subject": f"Flat hand-drawn graphite pencil {clean_theme} confined inside real sketchbook paper using anamorphic shading",
                        "style": "Real physical HB-8B graphite strokes on cold-press paper tooth photographed candidly on a desk",
                        "color_palette": "Matte graphite grey tones, dark 6B pencil shadows, natural off-white sketchbook paper",
                        "brand_mood": "Authentic hand-drawn sketchbook study",
                    },
                    "variation_axes": {
                        "enabled_axes": {
                            "camera_angles": True,
                            "compositions": True,
                            "lighting": True,
                            "atmospheres": True,
                            "custom_axis": True,
                        },
                        "custom_axis_label": "Graphite Shading & Paper Craft",
                        "camera_angles": [
                            "Oblique 35-degree desk viewing angle aligned with the anamorphic pencil illusion",
                            "Handheld overhead tabletop view showing full sketchbook sheet edges",
                            "Three-quarter artist desk perspective with wooden pencil resting nearby",
                            "Slightly angled natural phone photo of open spiral sketchbook",
                            "Close tabletop crop highlighting paper grain and flat pencil cross-hatching",
                            "Straight-on flat sketchbook page view revealing the 2D shaded construction",
                        ],
                        "compositions": [
                            "Centered sketch on open cream page with visible hand-shaded cast shadow",
                            "Diagonal placement across sketchbook sheet with light construction lines",
                            "Off-center study leaving raw unshaded paper margin and eraser marks",
                            "Ruled perspective guide lines faintly visible around the shaded motif",
                            "Balanced page layout framed by natural sketchbook binding edge",
                            "Intimate detail framing on layered graphite hatch transitions",
                        ],
                        "lighting": [
                            "Natural side-window daylight across paper tooth without digital glow",
                            "Soft overcast desk illumination showing matte graphite sheen",
                            "Warm afternoon indoor desk lamp light with gentle page shadow",
                            "Even north-facing studio window light preserving paper white ceiling",
                            "Unstaged everyday room daylight with realistic tonal contrast",
                            "Soft angled morning light revealing cold-press paper grain",
                        ],
                        "atmospheres": [
                            "Open heavyweight sketchbook resting on a lived-in wooden desk",
                            "Textured cotton drawing pad beside a worn graphite pencil and kneaded eraser",
                            "Matte off-white drawing sheet taped lightly to a wooden drawing board",
                            "Spiral-bound sketchpad page with subtle graphite smudge traces",
                            "Raw cold-press rag paper surface in natural studio daylight",
                            "Everyday artist worktable with honest paper fiber texture",
                        ],
                        "custom_axis": [
                            "Layered HB contour lines with smooth 6B tortillon shadow blending",
                            "Directional cross-hatched graphite shadow anchored flat inside the page",
                            "Lifted kneaded-eraser paper-white highlights paired with deep matte 8B darks",
                            "Visible preliminary pencil construction lines around refined focal shading",
                            "Fine stippled and hatched tonal gradient confined strictly to paper grain",
                            "Crisp tapered pencil edges transitioning into soft blended paper shadow",
                        ],
                    },
                }
            pa_preset = next((p for p in STUDIO_PRESETS if p["id"] == "fine_art_painting"), None)
            if pa_preset:
                fe = dict(pa_preset["fixed_elements"])
                fe["subject"] = f"Hand-crafted physical {clean_theme} on real textured paper or canvas"
                return {"fixed_elements": fe, "variation_axes": dict(pa_preset["variation_axes"])}

        # 0C. Grounded Nail Salon Craft
        if cat_low == "nail" or any(kw in combined for kw in ("nail", "manicure", "pedicure", "móng")):
            return {
                "fixed_elements": {
                    "subject": f"Wearable real-salon manicure for {clean_theme} on natural five-finger hand",
                    "style": "Candid natural daylight hand photo, real knuckle and cuticle skin texture, practical gel thickness",
                    "color_palette": "True salon gel pigments paired with natural unretouched human skin tones",
                    "brand_mood": "Fresh authentic salon manicure",
                },
                "variation_axes": {
                    "enabled_axes": {
                        "camera_angles": True,
                        "compositions": True,
                        "lighting": True,
                        "atmospheres": True,
                        "color_palettes": True,
                        "surface_mediums": True,
                        "custom_axis": True,
                    },
                    "custom_axis_label": "Nail Shape & Design",
                    "camera_angles": [
                        "Natural close-up hand photo in soft window daylight",
                        "Relaxed three-quarter finger pose against casual knit sleeve",
                        "Top-down salon desk hand view showing clean cuticle work",
                        "Candid outdoor cafe daylight shot holding an everyday cup",
                        "Gentle side-angle highlighting realistic gel topcoat thickness",
                        "Relaxed single-hand pose with natural finger spacing",
                    ],
                    "compositions": [
                        "Close four-finger diagonal framing with natural skin detail",
                        "Relaxed hand resting on linen or denim sleeve",
                        "Centered manicure focus with uncluttered soft indoor background",
                        "Asymmetrical casual hand gesture showing thumb and index accent nails",
                        "Balanced close crop emphasizing wearable nail length and clean edges",
                        "Candid lifestyle hand framing in natural everyday context",
                    ],
                    "lighting": [
                        "Soft window daylight with clean natural gel catchlights",
                        "Overcast outdoor daylight preserving true polish color",
                        "Bright salon desk daylight without harsh artificial glare",
                        "Warm afternoon indoor window light across natural skin",
                        "Even diffused ambient room light with soft finger shadows",
                        "Clean morning sunlight showing fine brush-painted nail detail",
                    ],
                    "atmospheres": [
                        "Everyday sunlit salon table with neutral surface",
                        "Casual cotton or knitwear cuff in soft indoor light",
                        "Natural wooden cafe table in ordinary afternoon light",
                        "Clean minimalist indoor backdrop with honest skin texture",
                        "Relaxed home window-side light with zero studio staging",
                        "Soft neutral stone counter in diffused daylight",
                    ],
                    "color_palettes": [
                        "Sheer milky white and pale nude base on natural skin",
                        "Deep espresso brown, warm caramel, and cream accent",
                        "Dusty rose jelly, champagne sheen, and soft ivory",
                        "Muted matcha sage, chalk white, and natural warm beige",
                        "Classic burgundy wine, sheer blush, and fine gold foil",
                        "Pale baby blue, glazed pearl white, and warm almond",
                    ],
                    "surface_mediums": [
                        "High-gloss clear salon gel topcoat with natural edge curve",
                        "Translucent sheer jelly glaze showing subtle natural nail bed",
                        "Velvet magnetic cat-eye shimmer in soft daylight",
                        "Soft satin matte topcoat paired with raised clear micro-drops",
                        "Fine hand-painted micro-liner brushwork under clear builder gel",
                        "Subtle pearlescent glazed chrome sheen on natural salon tips",
                    ],
                    "custom_axis": [
                        "Short wearable almond gel shape with fine hand-painted accent nails",
                        "Natural squoval salon length with clean sheer base and micro-detail",
                        "Medium oval manicure mixing solid tone and subtle French tip",
                        "Practical low-profile salon charm accent on ring finger only",
                        "Clean micro-French manicure with ultra-thin organic tip contour",
                        "Minimalist botanical or tortoiseshell accent paired with solid nails",
                    ],
                },
            }

        # 0D. Grounded English Apparel, Dress & Footwear/Accessory Craft
        zone_det = detect_english_subject_zone(clean_theme, category)
        if cat_low == "fashions" or zone_det != "generic_hero":
            z_pool = _HERO_ZONE_POOLS.get(zone_det) or _HERO_ZONE_POOLS["upper_garment"]
            return {
                "fixed_elements": {
                    "subject": f"Wearable real-life {clean_theme} as the clear primary centerpiece",
                    "style": "Candid 35mm and natural lookbook fashion photo, honest fabric weave, seam tailoring, and unretouched skin",
                    "color_palette": f"True textile dye tones for {clean_theme} paired with plain solid neutral companion pieces",
                    "brand_mood": "Effortless everyday style, clear garment readability",
                },
                "variation_axes": {
                    "enabled_axes": {
                        "camera_angles": True,
                        "compositions": True,
                        "lighting": True,
                        "atmospheres": True,
                        "custom_axis": True,
                    },
                    "custom_axis_label": z_pool["custom_label"],
                    "camera_angles": list(z_pool["angles"]),
                    "compositions": list(z_pool["compositions"]),
                    "lighting": [
                        "Soft natural side-window daylight revealing fabric weave and seams",
                        "Even overcast street daylight preserving true garment colors",
                        "Warm afternoon indoor room light with soft natural shadow falloff",
                        "Clean diffused studio daylight without plastic specular glare",
                        "Morning sunlit interior highlighting textile fold and drape",
                        "Candid indoor mirror/window ambient light",
                    ],
                    "atmospheres": [
                        "Clean matte plaster apartment wall in natural daylight",
                        "Uncluttered minimalist dressing mirror corner",
                        "Quiet sunlit sidewalk against muted stone facade",
                        "Calm neutral indoor room with warm wooden floor",
                        "Simple architectural doorway in soft daylight",
                        "Minimalist neutral backdrop keeping focus on the garment",
                    ],
                    "custom_axis": list(z_pool["custom_axis"]),
                },
            }

        # 0E. Grounded Tactile Floral / Botanical Wallpaper (Prompt-Only Concretizer)
        is_wallpaper_like = cat_low == "wallpaper" or any(
            kw in combined for kw in ("wallpaper", "lockscreen", "homescreen", "background", "hình nền", "aesthetic")
        )
        is_floral_like = any(
            kw in combined
            for kw in (
                "flower",
                "floral",
                "botanical",
                "wildflower",
                "rose",
                "daisy",
                "tulip",
                "lily",
                "peony",
                "chamomile",
                "lavender",
                "cosmos",
                "poppy",
                "hoa",
            )
        )
        if is_wallpaper_like and is_floral_like:
            concrete_subject = _strip_vague_buzzwords(clean_theme)
            return {
                "fixed_elements": {
                    "subject": (
                        f"Full-bleed minimalist botanical wallpaper ({concrete_subject}) "
                        "featuring specific real wildflowers with honest organic imperfections"
                    ),
                    "style": "Unedited 35mm photo or seamless paper scan, matte grain, natural daylight",
                    "color_palette": "Chalk white, muted sage green, faded ochre, dusty blush, warm stone",
                    "brand_mood": "Quiet, tactile, unforced botanical simplicity",
                },
                "variation_axes": {
                    "enabled_axes": {
                        "camera_angles": False,
                        "compositions": True,
                        "lighting": True,
                        "atmospheres": False,
                        "color_palettes": True,
                        "surface_mediums": True,
                        "custom_axis": True,
                    },
                    "custom_axis_label": "Botanical Species",
                    "camera_angles": [
                        "Pure straight-on full-bleed lockscreen framing",
                    ],
                    "compositions": [
                        "Lower-third sparse stems rising into open uncluttered upper ground",
                        "Full-bleed lower border botanical scatter leaving airy open top half",
                        "Asymmetrical lower-corner floral cluster beneath quiet textured negative space",
                        "Slender wildflower shadows stretching cleanly toward quiet upper space",
                        "Off-center wild stems emerging from bottom edge without crowding center",
                        "Minimalist sparse lower-half arrangement preserving open lockscreen clock space",
                    ],
                    "lighting": [
                        "Diagonal morning sunlight casting crisp leafy shadows across matte grain",
                        "Even flat overcast window daylight with soft honest tonal roll-off",
                        "Warm late-afternoon oblique sun wash revealing raw wall or paper grain",
                        "Cool muted cloudy outdoor daylight preserving restrained natural colors",
                        "Soft diffused north-facing room daylight without glare or glow",
                        "Quiet indirect indoor daylight highlighting delicate matte petal edges",
                    ],
                    "atmospheres": [
                        "Matte off-white limewash plaster wall full-bleed edge-to-edge",
                        "Seamless warm cream handmade cotton paper grain full-bleed edge-to-edge",
                        "Sheer sun-dappled unbleached white linen fabric full-bleed",
                        "Pale weathered travertine stone surface in quiet morning light",
                        "Cold-press textured off-white watercolor paper filling entire frame",
                        "Calm muted overcast sky backdrop with open minimalist breathing space",
                    ],
                    "color_palettes": [
                        "Chalk white, muted sage green, and warm raw plaster",
                        "Warm oat cream, faded blush clay, and soft charcoal stems",
                        "Pale dusty cornflower blue, bone ivory, and weathered stone",
                        "Muted buttercream yellow, dry olive moss, and aged parchment",
                        "Soft peach apricot, dusty eucalyptus, and unbleached linen white",
                        "Faded lavender grey, warm sand taupe, and dry grass beige",
                    ],
                    "surface_mediums": [
                        "Unedited 35mm film snapshot against matte limewash plaster wall full-bleed",
                        "Full-bleed flat scan of hand-pressed dried botanicals on handmade cotton paper",
                        "Matte hand-painted gouache study brushed loosely across cold-press watercolor paper",
                        "Candid window-light botanical still life against sheer unbleached white linen",
                        "Natural morning sun-cast shadow study across pale weathered travertine stone",
                        "Vintage matte botanical ink-and-wash painted edge-to-edge on warm ivory rag paper",
                    ],
                    "custom_axis": [
                        "Wild white chamomile and cream cosmos stems with tiny dry petal edges",
                        "Flattened blush poppy petals, tiny forget-me-nots, and dried chamomile blooms",
                        "Slender Queen Anne's lace and eucalyptus sprigs with natural organic leaves",
                        "Two slightly imperfect dusty-peach garden ranunculus stems with crooked stems",
                        "Sparse dried lavender spikes and wild oat stalks arranged lightly",
                        "Rain-speckled white sweet pea blossoms with delicate curling tendrils",
                        "Wild buttercups and shepherd's purse meadow stems in natural asymmetry",
                        "Minimalist Japanese anemone blossoms on thin curving stems",
                    ],
                },
            }

        # 0F. Grounded General Aesthetic Wallpaper / Lockscreen
        if cat_low == "wallpaper" or any(
            kw in combined for kw in ("wallpaper", "lockscreen", "homescreen", "background", "hình nền")
        ):
            wp_preset = next((p for p in STUDIO_PRESETS if p["id"] == "wallpaper_abstract"), None)
            if wp_preset:
                concrete_sub = _strip_vague_buzzwords(clean_theme)
                fe = dict(wp_preset["fixed_elements"])
                fe["subject"] = f"Full-bleed edge-to-edge tactile surface study of {concrete_sub} with calm upper negative space"
                return {"fixed_elements": fe, "variation_axes": dict(wp_preset["variation_axes"])}

    # 1. Anime / Illustration / 2D / Fantasy / Concept Art
    if cat_low == "anime" or any(
        kw in combined
        for kw in (
            "anime",
            "manga",
            "comic",
            "chibi",
            "ghibli",
            "cel-shaded",
            "fantasy",
            "dragon",
            "magic",
        )
    ):
        return {
            "fixed_elements": {
                "subject": clean_theme,
                "style": "Masterpiece digital illustration, expressive linework, rich painterly shading and cohesive art direction",
                "color_palette": "Vibrant harmonious anime/illustrative palette with luminous highlights and atmospheric depth",
                "brand_mood": "Evocative, imaginative, story-driven visual art",
            },
            "variation_axes": {
                "camera_angles": [
                    "Dynamic low-angle hero perspective with expressive foreshortening",
                    "Cinematic wide establishing shot showcasing world scale",
                    "Intimate character/subject close-up focusing on expressive detail",
                    "High-angle bird's-eye view over the scene",
                    "Three-quarter mid-shot in fluid motion",
                    "Dramatic profile silhouette against the sky",
                ],
                "compositions": [
                    "Dynamic diagonal action framing with flowing leading lines",
                    "Centered iconic poster composition with layered elements",
                    "Rule-of-thirds storytelling frame with foreground depth",
                    "Frame-within-a-frame through environmental elements",
                    "Symmetrical emblem-style balance",
                    "Panoramic scenic layout with atmospheric perspective",
                ],
                "lighting": [
                    "Dappled golden-hour sunlight with luminous cel-shaded rim glow",
                    "Magical bioluminescent and ambient twilight illumination",
                    "Dramatic sunset backlight with floating light particles",
                    "Crisp azure midday sky light with soft painterly shadows",
                    "Warm lantern glow contrasting against cool night shadows",
                    "Ethereal volumetric rays breaking through clouds",
                ],
                "atmospheres": [
                    f"Breezy open vista tailored to {clean_theme} with drifting petals or particles",
                    f"Cozy atmospheric interior scene fitting {clean_theme}",
                    f"Twilight sky with dramatic clouds surrounding {clean_theme}",
                    f"Lush fantastical environment with rich organic detail",
                    f"Serene rain-washed moment with glowing reflections",
                    f"Epic high-altitude lookout with expansive horizon",
                ],
            },
        }

    # 2. 3D / Isometric / CGI / Clay / Blender / Toy / Game Asset
    if any(
        kw in combined
        for kw in (
            "3d",
            "isometric",
            "blender",
            "octane",
            "unreal",
            "cgi",
            "clay",
            "diorama",
            "figurine",
            "toy",
            "low-poly",
            "voxel",
            "render",
        )
    ):
        return {
            "fixed_elements": {
                "subject": clean_theme,
                "style": "3D Octane/Blender studio render, tactile subsurface scattering, physically based materials, ultra-clean geometry",
                "color_palette": "Cohesive stylized 3D color harmony with soft gradients and vibrant accents",
                "brand_mood": "Playful precision, tactile 3D craftsmanship, modern digital art",
            },
            "variation_axes": {
                "camera_angles": [
                    "Orthographic 45-degree isometric cutaway perspective",
                    "Close-up macro tilt-shift view on miniature 3D details",
                    "Front-facing three-quarter hero turntable angle",
                    "Top-down 90-degree diorama layout view",
                    "Low-angle hero shot inside the 3D miniature world",
                    "Floating exploded-view perspective showcasing components",
                ],
                "compositions": [
                    "Centered floating island diorama on clean backdrop",
                    "Modular grid arrangement with balanced micro-props",
                    "Layered depth with soft tilt-shift foreground blur",
                    "Symmetrical pedestal showcase with geometric balance",
                    "Rule-of-thirds hero asset with contextual mini-scene",
                    "Tight detail crop on tactile 3D material shaders",
                ],
                "lighting": [
                    "Soft global illumination with warm key and pastel fill light",
                    "Three-point studio area lighting with glossy specular catchlights",
                    "Cozy miniature interior glow against soft cool ambient light",
                    "Bright sunlit clay-render daylight with soft contact shadows",
                    "Neon rim lighting with smooth gradient backdrop",
                    "Warm sunset directional light across volumetric fog",
                ],
                "atmospheres": [
                    f"Clean seamless pastel cyclorama tailored to {clean_theme}",
                    f"Miniature cutaway diorama box with glowing details",
                    f"Stylized floating platform environment for {clean_theme}",
                    f"Tactile matte studio stage with soft ambient occlusion",
                    f"Playful collector showcase with subtle depth of field",
                    f"Luminous night-mode 3D scene with warm practical lights",
                ],
            },
        }

    # 3. Food / Culinary / Drink / Cafe / Bakery / Gastronomy
    if any(
        kw in combined
        for kw in (
            "food",
            "dish",
            "cuisine",
            "coffee",
            "matcha",
            "cake",
            "bakery",
            "pastry",
            "cocktail",
            "drink",
            "tea",
            "ramen",
            "pizza",
            "burger",
            "dessert",
            "ẩm thực",
            "món ăn",
            "bánh",
            "trà",
            "cà phê",
        )
    ):
        return {
            "fixed_elements": {
                "subject": clean_theme,
                "style": "Editorial culinary photography, 85mm macro prime lens, appetizing fresh textures and natural steam/condensation",
                "color_palette": "Rich appetizing culinary tones, warm golden highlights, natural ingredient colors",
                "brand_mood": "Artisanal, sensory, mouth-watering gastronomic storytelling",
            },
            "variation_axes": {
                "camera_angles": [
                    "90-degree overhead flatlay table spread perspective",
                    "45-degree diner's eye-level hero angle",
                    "Extreme macro close-up on glaze, crumb, or condensation texture",
                    "Eye-level straight-on stack/pour perspective",
                    "Three-quarter close-up capturing rising steam or garnish action",
                    "Wide chef's table documentary angle",
                ],
                "compositions": [
                    "Hero dish centered with scattered raw ingredients in negative space",
                    "Rule-of-thirds plating with artisanal cutlery and napkin",
                    "Dynamic action shot (pouring sauce/syrup or dusting powder)",
                    "Layered table scene with blurred beverage in background",
                    "Tight crop emphasizing fresh texture and cross-section",
                    "Shared tasting board arrangement with diagonal flow",
                ],
                "lighting": [
                    "Natural morning side-window light with crisp specular highlights on glaze",
                    "Warm golden-hour sunlight streaming across the table",
                    "Moody chiaroscuro bistro lighting with warm focal spotlight",
                    "Bright airy café daylight with soft diffused shadows",
                    "Backlit morning light illuminating steam and translucent liquids",
                    "Warm candlelit / tungsten evening dining ambiance",
                ],
                "atmospheres": [
                    f"Artisanal kitchen counter with raw ingredients for {clean_theme}",
                    f"Sunlit bistro table setting complementing {clean_theme}",
                    f"Rustic ceramic plating on textured stone or warm timber",
                    f"Modern minimalist dining bar with clean styling",
                    f"Cozy morning café corner with warm aromatic steam",
                    f"Chef's plating station at the moment of finishing touch",
                ],
            },
        }

    # 4. Cyberpunk / Sci-Fi / Futuristic / Tech / Neon / Gaming
    if any(
        kw in combined
        for kw in (
            "cyberpunk",
            "sci-fi",
            "scifi",
            "futuristic",
            "neon",
            "mecha",
            "robot",
            "cyborg",
            "hologram",
            "spaceship",
            "synthwave",
            "techwear",
        )
    ):
        return {
            "fixed_elements": {
                "subject": clean_theme,
                "style": "High-contrast anamorphic sci-fi cinematography, razor-sharp micro-detail, wet specular reflections and chromatic depth",
                "color_palette": "Electric cyan, magenta/amber neon accents against deep obsidian and gunmetal shadows",
                "brand_mood": "Futuristic, high-tech, atmospheric neo-noir intensity",
            },
            "variation_axes": {
                "camera_angles": [
                    "Low-angle anamorphic hero shot looking up against neon skyline",
                    "Close-up macro on intricate cybernetic/tech surface & HUD glow",
                    "Wide cinematic corridor or street-level tracking perspective",
                    "Over-the-shoulder tactical perspective into holographic scene",
                    "High-angle drone surveillance perspective through rain and steam",
                    "Profile silhouette framed against glowing megastructure",
                ],
                "compositions": [
                    "Rule-of-thirds subject balanced by glowing signage and reflections",
                    "Symmetrical futuristic corridor with deep vanishing point",
                    "Layered foreground rain/cables leading to sharp focal subject",
                    "Dynamic diagonal framing with anamorphic lens flare",
                    "Tight detail crop on illuminated circuitry and carbon/metal finish",
                    "Wide environmental scale contrast in high-tech metropolis",
                ],
                "lighting": [
                    "Dual-tone neon rim lighting (cyan & amber) cutting through mist",
                    "Volumetric laser/searchlight beams in rain-slicked darkness",
                    "Holographic interface glow illuminating subject details",
                    "High-contrast laboratory overhead strip lighting",
                    "Moody twilight smog pierced by glowing signage",
                    "Crisp specular reflections on wet asphalt and brushed titanium",
                ],
                "atmospheres": [
                    f"Rain-slicked neo-noir alley with neon reflections around {clean_theme}",
                    f"High-tech cleanroom laboratory bay housing {clean_theme}",
                    f"Rooftop overlook above a sprawling futuristic skyline",
                    f"Atmospheric transit hub with steam vents and hologram displays",
                    f"Orbital observation deck with deep space backdrop",
                    f"Underground cyber-workshop filled with glowing diagnostics",
                ],
            },
        }

    # 5. Wallpaper / Lockscreen / Screen Background (checked BEFORE general Nature so flower/nature wallpapers keep lockscreen framing!)
    if cat_low == "wallpaper" or any(kw in combined for kw in ("wallpaper", "lockscreen", "homescreen", "background", "hình nền", "desktop art")):
        wp_preset = next((p for p in STUDIO_PRESETS if p["id"] == "wallpaper_abstract"), None)
        if wp_preset:
            fe = dict(wp_preset["fixed_elements"])
            fe["subject"] = _strip_vague_buzzwords(clean_theme)
            return {"fixed_elements": fe, "variation_axes": dict(wp_preset["variation_axes"])}

    # 5B. Nature / Wildlife / Landscape / Botanical / Travel
    if any(
        kw in combined
        for kw in (
            "nature",
            "wildlife",
            "forest",
            "mountain",
            "ocean",
            "animal",
            "landscape",
            "jungle",
            "waterfall",
            "desert",
            "botanical",
            "flower",
            "thiên nhiên",
            "rừng",
            "biển",
            "núi",
            "động vật",
        )
    ):
        return {
            "fixed_elements": {
                "subject": clean_theme,
                "style": "National Geographic / fine-art nature photography, crisp telephoto & wide-angle optical clarity, authentic organic textures",
                "color_palette": "True-to-nature earth, foliage, sky, and water tones with rich dynamic range",
                "brand_mood": "Majestic, untamed, serene natural wonder",
            },
            "variation_axes": {
                "camera_angles": [
                    "Wide panoramic establishing vista capturing environmental grandeur",
                    "Eye-level telephoto portrait with creamy background compression",
                    "Intimate macro close-up on organic patterns, dew, or texture",
                    "Low-angle ground-level perspective looking through foreground flora",
                    "Aerial top-down drone perspective revealing natural geometry",
                    "Side profile silhouette against the horizon",
                ],
                "compositions": [
                    "Leading natural lines (river, ridge, or branches) toward focal subject",
                    "Rule-of-thirds placement with expansive sky or habitat",
                    "Frame-within-a-frame through natural foliage or rock arch",
                    "Symmetrical reflection across calm water surface",
                    "Layered foreground, midground, and misty distant peaks",
                    "Tight detail study of natural form and texture",
                ],
                "lighting": [
                    "First light of dawn breaking through low valley mist",
                    "Warm golden-hour alpenglow / sunset rim light",
                    "Dappled sunlight filtering through dense forest canopy",
                    "Dramatic storm-clearing sunbeams against dark clouds",
                    "Soft overcast diffused light revealing rich saturated colors",
                    "Crisp blue-hour twilight with tranquil atmospheric glow",
                ],
                "atmospheres": [
                    f"Pristine natural habitat surrounding {clean_theme} at dawn",
                    f"Misty morning atmosphere with dew-covered organic textures",
                    f"Sun-drenched wild landscape with crystal-clear air",
                    f"After-rain freshness with wet stone and vibrant foliage",
                    f"Wind-swept golden-hour expanse with dynamic cloudscape",
                    f"Quiet twilight sanctuary in untouched nature",
                ],
            },
        }

    # 5C. Traditional Painting / Charcoal / Sketch / Watercolor / Oil / Ink (disables 3D camera angles)
    if any(
        kw in combined
        for kw in (
            "charcoal", "painting", "watercolor", "acrylic", "gouache", "oil paint",
            "sketch", "drawing", "ink", "pastel", "tranh", "vẽ", "chì", "sơn dầu", "màu nước",
        )
    ):
        pa_preset = next((p for p in STUDIO_PRESETS if p["id"] == "fine_art_painting"), None)
        if pa_preset:
            fe = dict(pa_preset["fixed_elements"])
            fe["subject"] = clean_theme
            return {"fixed_elements": fe, "variation_axes": dict(pa_preset["variation_axes"])}

    # 5D. Front-Facing / Straight-On / Symmetrical / Avatar / Headshot
    if any(
        kw in combined
        for kw in ("front-facing", "front view", "straight-on", "symmetrical", "headshot", "chính diện", "đối xứng", "avatar")
    ):
        ff_preset = next((p for p in STUDIO_PRESETS if p["id"] == "front_facing_portrait"), None)
        if ff_preset:
            fe = dict(ff_preset["fixed_elements"])
            fe["subject"] = f"Strict straight-on front-facing view of {clean_theme}"
            return {"fixed_elements": fe, "variation_axes": dict(ff_preset["variation_axes"])}

    # 6. Universal Subject-Centric Adaptive (Clean, zero unrelated studio props)
    return {
        "fixed_elements": {
            "subject": clean_theme,
            "style": f"High-resolution visual photography & art direction tailored specifically to {clean_theme}, crisp focus, authentic textures",
            "color_palette": f"Harmonious, true-to-theme color palette complementing {clean_theme}",
            "brand_mood": "Cohesive, expressive, high-impact visual storytelling",
        },
        "variation_axes": {
            "camera_angles": [
                f"Three-quarter hero angle focusing on {clean_theme}",
                "Intimate macro close-up highlighting fine texture and signature details",
                "Eye-level medium shot anchoring subject in its natural context",
                "Top-down 90-degree overhead perspective",
                "Low-angle dynamic perspective emphasizing presence and form",
                "Wide establishing shot showing full environment and scale",
            ],
            "compositions": [
                "Centered hero framing with clean, balanced negative space",
                "Rule-of-thirds composition with natural contextual elements",
                "Layered foreground-to-background depth with soft bokeh separation",
                "Tight detail crop emphasizing craftsmanship and focal motif",
                "Dynamic diagonal flow across the frame",
                "Symmetrical editorial balance",
            ],
            "lighting": [
                "Soft diffused natural light with gentle highlight roll-off",
                "Warm golden-hour directional sunlight with luminous tones",
                "Clean high-clarity key light emphasizing surface texture",
                "Atmospheric rim lighting separating subject from background",
                "Moody directional side-lighting with rich shadow depth",
                "Bright airy ambient illumination with crisp color fidelity",
            ],
            "atmospheres": [
                f"Authentic setting naturally suited to {clean_theme}",
                f"Clean minimalist backdrop highlighting {clean_theme}",
                f"Warm atmospheric environment with subtle depth and storytelling",
                f"Sunlit natural context with organic depth and realism",
                f"Refined contemporary environment tailored to {clean_theme}",
                f"Moody cinematic setting with subtle ambient reflections",
            ],
        },
    }


def suggest_axes_for_theme(
    theme: str,
    base_prompt: str = "",
    model: str = "chrome-cdp/gemini",
    reference_ids: Optional[List[int]] = None,
    use_browser_turn: bool = True,
    category: str = "",
    realism_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """
    3-Tier AI Suggestion Engine for Locked Continuity & Variation Axes:
    1. Official Vision/Text API (Gemini 2.0 Flash or OpenAI GPT-4o-mini) if configured in Settings.
    2. Browser CDP Session (:9222 — Gemini / ChatGPT / Grok) if connected and `use_browser_turn=True`.
    3. Smart Domain-Aware Contextual Synthesizer fallback (instant, grounded Craft Physics).
    """
    clean_theme = (theme or "").strip()
    if not clean_theme:
        raise ValueError("Please enter a Theme / Subject first so AI can suggest matching axes.")

    eff_rm = normalize_realism_mode(
        realism_mode,
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )

    from config import split_api_keys

    settings = db.get_settings(include_secrets=True)
    meta_keys = split_api_keys(settings.get("metadata_api_key"))
    gemini_keys = split_api_keys(settings.get("gemini_api_key"))
    openai_keys = split_api_keys(settings.get("openai_api_key"))
    gemini_key = (meta_keys[0] if meta_keys and not meta_keys[0].startswith("sk-") else "") or (
        gemini_keys[0] if gemini_keys else ""
    )
    openai_key = (meta_keys[0] if meta_keys and meta_keys[0].startswith("sk-") else "") or (
        openai_keys[0] if openai_keys else ""
    )

    # Check if user selected a reference image so Vision API can inspect it
    ref_image_path: Optional[str] = None
    if reference_ids:
        for rid in reference_ids:
            ref_obj = db.get_reference(int(rid))
            if ref_obj and ref_obj.get("file_path") and Path(ref_obj["file_path"]).exists():
                ref_image_path = str(ref_obj["file_path"])
                break

    # Tier 1A: Gemini API (with optional Reference Image Vision)
    if gemini_key:
        try:
            res = _suggest_via_gemini_api(
                api_key=gemini_key,
                theme=clean_theme,
                base_prompt=base_prompt,
                image_path=ref_image_path,
                category=category,
                realism_mode=eff_rm,
            )
            if res:
                return {
                    **res,
                    "source": "gemini_api",
                    "source_label": "Gemini Flash Vision API" if ref_image_path else "Gemini Flash API",
                }
        except Exception as exc:
            logger.debug("Gemini API axes suggestion fallback: %s", exc)

    # Tier 1B: OpenAI API (with optional Reference Image Vision)
    if openai_key:
        try:
            res = _suggest_via_openai_api(
                api_key=openai_key,
                theme=clean_theme,
                base_prompt=base_prompt,
                image_path=ref_image_path,
                category=category,
                realism_mode=eff_rm,
            )
            if res:
                return {
                    **res,
                    "source": "openai_api",
                    "source_label": "OpenAI GPT-4o-mini Vision API" if ref_image_path else "OpenAI GPT-4o-mini API",
                }
        except Exception as exc:
            logger.debug("OpenAI API axes suggestion fallback: %s", exc)

    # Tier 2: Active Browser CDP Slot
    if use_browser_turn:
        engine = model.split("/")[-1] if "/" in (model or "") else "gemini"
        if engine not in AI_ENGINES:
            engine = "gemini"
        try:
            res = _suggest_via_cdp_turn(
                engine=engine,
                theme=clean_theme,
                base_prompt=base_prompt,
                category=category,
                realism_mode=eff_rm,
            )
            if res:
                return {
                    **res,
                    "source": "browser_cdp",
                    "source_label": f"{AI_ENGINES[engine]['label']} Browser Slot",
                }
        except Exception as exc:
            logger.debug("Browser CDP axes suggestion fallback: %s", exc)

    # Tier 3: Smart Domain-Aware Contextual Synthesizer
    synth = _synthesize_contextual_axes(
        theme=clean_theme,
        base_prompt=base_prompt,
        category=category,
        realism_mode=eff_rm,
    )
    return {
        **synth,
        "source": "smart_synthesizer",
        "source_label": "Studio Smart Domain Analyzer",
    }


def build_batch_prompt_rewrite_prompt(
    theme: str,
    category: str,
    realism_mode: str,
    items: List[Dict[str, Any]],
) -> str:
    """
    Builds a strict JSON-only batch prompt asking an LLM (API or Muse browser turn)
    to rewrite up to 15 planned image prompts into fresh, varied standalone scenes.
    """
    eff_rm = normalize_realism_mode(
        realism_mode,
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )
    compact_items: List[Dict[str, Any]] = []
    for it in items:
        idx_num = int(it.get("index_num") or 0)
        axes = it.get("variation_axes") if isinstance(it.get("variation_axes"), dict) else {}
        compact_axes = {
            k: str(v).strip()
            for k, v in axes.items()
            if k in (
                "custom_axis",
                "custom_axis_2",
                "composition",
                "camera_angle",
                "lighting",
                "atmosphere",
                "color_palette",
                "surface_medium",
            )
            and str(v or "").strip()
        }
        compact_items.append(
            {
                "index_num": idx_num,
                "aspect_ratio": str(it.get("aspect_ratio") or "1:1"),
                "axes": compact_axes,
                "current_prompt": str(it.get("prompt_final") or "")[:360],
            }
        )

    realism_rule = (
        "REALISM MODE (real_world): Use unedited candid documentary photography or tactile hand-crafted 2D art language. "
        "Preserve the exact time of day and light in each item's axes (never erase night/blue-hour/tungsten/sunbeam cues). "
        "No CGI/8k/hyper-realistic/creamy-bokeh/film-brand names (no Kodak/Fujifilm), and NO skin pores on cars, buildings, rooms, or flowers."
        if eff_rm == "real_world"
        else (
            "REALISM MODE (studio_clean): Crisp natural textures without plastic CGI sheen."
            if eff_rm == "studio_clean"
            else "REALISM MODE (creative_fantasy): Rich illustrative/stylized visual storytelling."
        )
    )

    return (
        "You are a senior visual director rewriting planned AI image prompts so a 100-200 image batch has ZERO repetitive template cadence.\n"
        f"Theme: {theme.strip()} | Category: {(category or 'Art').strip()}\n"
        f"{realism_rule}\n\n"
        "TASK: Rewrite EVERY item below into a distinct, vivid 60-95 word standalone image prompt.\n"
        "STRICT RULES:\n"
        "1. Preserve every item's concrete subject (`custom_axis` if present), lighting, setting, medium, and palette.\n"
        "2. Every item in this chunk MUST open with a DIFFERENT first phrase and sentence rhythm (never repeat the same opening structure twice).\n"
        "3. Vary micro-story, framing distance, spatial depth, and physical surface details naturally in prose.\n"
        "4. NEVER include key-value labels (`Subject:`, `Composition:`, `Lighting:`), markdown formatting, film brand names, or `#` hashtags.\n"
        "5. End each rewritten prompt naturally with aspect ratio framing note (e.g. `Framed in 9:16 vertical full-screen, no text, borders, or watermarks.`).\n"
        "6. Output ONLY valid JSON in this exact schema (no prose outside JSON):\n"
        '{"prompts": [{"index_num": 1, "prompt": "..."}]}\n\n'
        f"ITEMS ({len(compact_items)}):\n"
        + json.dumps(compact_items, ensure_ascii=False)
    )


def parse_batch_prompt_rewrite_json(raw_text: str) -> Dict[int, str]:
    """
    Parses JSON returned by `build_batch_prompt_rewrite_prompt` into `{index_num: prompt_text}`.
    Supports fenced ```json blocks, `{"prompts": [...]}`, list of dicts, or `{"1": "..."}` map.
    """
    txt = str(raw_text or "").strip()
    if not txt:
        return {}

    candidates: List[str] = []
    for m in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", txt, flags=re.IGNORECASE):
        block = m.group(1).strip()
        if block:
            candidates.append(block)
    candidates.append(txt)

    obj_start = txt.find("{")
    obj_end = txt.rfind("}")
    if obj_start >= 0 and obj_end > obj_start:
        candidates.append(txt[obj_start : obj_end + 1])

    arr_start = txt.find("[")
    arr_end = txt.rfind("]")
    if arr_start >= 0 and arr_end > arr_start:
        candidates.append(txt[arr_start : arr_end + 1])

    parsed_any: Any = None
    for cand in candidates:
        try:
            parsed_any = json.loads(cand)
            if parsed_any:
                break
        except Exception:
            continue

    if not parsed_any:
        return {}

    out: Dict[int, str] = {}
    entries: List[Any] = []
    if isinstance(parsed_any, dict):
        if isinstance(parsed_any.get("prompts"), list):
            entries = parsed_any["prompts"]
        else:
            for k, v in parsed_any.items():
                if str(k).strip().lstrip("#").isdigit() and isinstance(v, str):
                    clean_p = " ".join(v.split()).strip()
                    if len(clean_p) >= 20:
                        out[int(str(k).strip().lstrip("#"))] = clean_p
            if out:
                return out
    elif isinstance(parsed_any, list):
        entries = parsed_any

    for item in entries:
        if not isinstance(item, dict):
            continue
        raw_idx = item.get("index_num") if item.get("index_num") is not None else item.get("index")
        raw_p = item.get("prompt") or item.get("prompt_final") or item.get("text")
        if raw_idx is None or not isinstance(raw_p, str):
            continue
        try:
            idx_num = int(str(raw_idx).strip().lstrip("#"))
        except Exception:
            continue
        clean_p = " ".join(raw_p.split()).strip()
        if len(clean_p) >= 20:
            out[idx_num] = clean_p
    return out


def rewrite_job_prompts_narrative(
    job: Dict[str, Any],
    generations: List[Dict[str, Any]],
    *,
    settings: Optional[Dict[str, Any]] = None,
    use_browser_turn: bool = True,
    chunk_size: int = 15,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Rewrites unlocked `planned` generations of a job in chunks (default 15) into fresh narrative
    scenes using the configured small AI API or the job's CDP browser chat session (Muse/ChatGPT/Gemini).
    Does NOT touch database directly; returns `{rewritten: {gen_id: prompt}, rewritten_count, total_candidates, source, errors}`.
    """
    candidates = [
        g for g in (generations or [])
        if str(g.get("status") or "") == "planned" and not bool(g.get("is_locked"))
    ]
    if not candidates:
        return {
            "rewritten": {},
            "rewritten_count": 0,
            "total_candidates": 0,
            "source": "none",
            "errors": [],
        }

    theme = str(job.get("theme") or "").strip()
    category = str(job.get("category") or "").strip()
    eff_rm = normalize_realism_mode(
        job.get("realism_mode"),
        default=get_recommended_realism_mode_for_category(category, theme=theme),
    )
    eff_settings = settings if settings is not None else db.get_settings(include_secrets=True)

    ratio_labels = {
        "1:1": "1:1 square",
        "4:5": "4:5 vertical portrait",
        "2:3": "2:3 vertical Pinterest pin portrait",
        "9:16": "9:16 vertical full-screen",
        "16:9": "16:9 widescreen",
        "3:2": "3:2 landscape",
    }

    # Resolve CDP engine & port when browser fallback is enabled
    model_str = str(job.get("model") or "chrome-cdp/muse").lower()
    if "muse" in model_str:
        cdp_engine = "muse"
    elif "chatgpt" in model_str:
        cdp_engine = "chatgpt"
    elif "gemini" in model_str:
        cdp_engine = "gemini"
    else:
        cdp_engine = "muse"

    from modules.image_providers import get_preferred_online_cdp_port
    from modules.image_providers.cdp_worker import run_cdp_batch_text_turn_isolated
    from modules.metadata_writer import _invoke_small_metadata_model

    pref_slot = int(job.get("active_cdp_slot") or job.get("preferred_cdp_slot") or 0)
    target_port = get_preferred_online_cdp_port(preferred_slot=pref_slot)

    rewritten_map: Dict[int, str] = {}
    errors: List[str] = []
    source_used = "none"
    safe_chunk = max(5, min(25, int(chunk_size or 15)))

    for pos in range(0, len(candidates), safe_chunk):
        chunk = candidates[pos : pos + safe_chunk]
        chunk_prompt = build_batch_prompt_rewrite_prompt(
            theme=theme,
            category=category,
            realism_mode=eff_rm,
            items=chunk,
        )
        raw_reply = ""
        parsed: Dict[int, str] = {}

        # Tier 1: Small Metadata API model (Gemini Flash / OpenAI mini / compat)
        try:
            api_text = _invoke_small_metadata_model(
                settings=eff_settings or {},
                prompt_text=chunk_prompt,
                use_vision=False,
                log_fn=log_fn,
            )
            if api_text:
                parsed = parse_batch_prompt_rewrite_json(api_text)
                if parsed:
                    source_used = "small_model_api"
        except Exception as exc:
            errors.append(f"Chunk {pos // safe_chunk + 1} API error: {exc}")

        # Tier 2: Browser CDP chat turn (Muse / ChatGPT / Gemini)
        if not parsed and use_browser_turn:
            try:
                raw_reply = run_cdp_batch_text_turn_isolated(
                    engine=cdp_engine,
                    batch_prompt=chunk_prompt,
                    cdp_port=target_port,
                    timeout_sec=50.0,
                )
                if raw_reply:
                    parsed = parse_batch_prompt_rewrite_json(raw_reply)
                    if parsed:
                        source_used = f"browser_cdp:{cdp_engine}"
            except Exception as exc:
                errors.append(f"Chunk {pos // safe_chunk + 1} CDP ({cdp_engine}) error: {exc}")

        if not parsed:
            errors.append(f"Chunk {pos // safe_chunk + 1}: could not obtain valid rewritten JSON.")
            continue

        for g in chunk:
            idx_num = int(g.get("index_num") or 0)
            gen_id = int(g.get("id") or 0)
            candidate_txt = parsed.get(idx_num)
            if not candidate_txt or gen_id <= 0:
                continue
            cleaned = sanitize_ai_slop_terms(candidate_txt, realism_mode=eff_rm)
            cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
            if not cleaned:
                continue
            shot_ratio = str(g.get("aspect_ratio") or job.get("aspect_ratio") or "1:1")
            ratio_desc = ratio_labels.get(shot_ratio, f"{shot_ratio} frame")
            low_c = cleaned.lower()
            if "no text" not in low_c and "watermarks" not in low_c:
                if not cleaned.endswith((".", "!", "?")):
                    cleaned += "."
                cleaned = f"{cleaned} Format: {ratio_desc} (#{idx_num}); no text, borders, or watermarks."
            rewritten_map[gen_id] = cleaned

    return {
        "rewritten": rewritten_map,
        "rewritten_count": len(rewritten_map),
        "total_candidates": len(candidates),
        "source": source_used,
        "errors": errors,
    }

