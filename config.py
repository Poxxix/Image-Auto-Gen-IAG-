import os
import platform
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Base Project Directory
BASE_DIR = Path(__file__).resolve().parent

# Browser Profiles Directory (AI Master Browser on CDP :9222)
BROWSER_PROFILES_DIR = BASE_DIR / "browser_profiles"
CHROME_AI_MASTER_DIR = BROWSER_PROFILES_DIR / "chrome_ai_master"

# Studio Data & Export Directories
DATA_DIR = BASE_DIR / "data"
TAG_TAXONOMY_CSV_PATH = DATA_DIR / "tag_taxonomy.csv"
REFERENCES_DIR = DATA_DIR / "references"
PINTEREST_CANDIDATES_DIR = DATA_DIR / "pinterest_candidates"
EXPORTS_DIR = BASE_DIR / "exports"

# Database Path
DATABASE_DIR = BASE_DIR / "database"
DATABASE_PATH = DATABASE_DIR / "studio.db"

# Log files
LOGS_DIR = BASE_DIR / "logs"
LOG_FILE_PATH = LOGS_DIR / "app.log"


def ensure_directories() -> None:
    for directory in [
        BROWSER_PROFILES_DIR,
        CHROME_AI_MASTER_DIR,
        DATA_DIR,
        REFERENCES_DIR,
        PINTEREST_CANDIDATES_DIR,
        EXPORTS_DIR,
        DATABASE_DIR,
        LOGS_DIR,
    ]:
        directory.mkdir(parents=True, exist_ok=True)


ensure_directories()

# Chrome DevTools Protocol (CDP) Configuration for Multi-Slot Browser AI Pool (16 GB RAM max 4 slots)
CDP_HOST = "127.0.0.1"
CDP_PORT = 9222
CDP_ENDPOINT = f"http://{CDP_HOST}:{CDP_PORT}"
MAX_CDP_SLOTS = 4

DEFAULT_CDP_SLOTS: List[Dict[str, Any]] = [
    {
        "slot_id": 1,
        "label": "Chrome #1 (Main)",
        "port": 9222,
        "profile_name": "chrome_ai_master",
        "enabled": True,
    },
    {
        "slot_id": 2,
        "label": "Chrome #2",
        "port": 9223,
        "profile_name": "chrome_slot_2",
        "enabled": False,
    },
    {
        "slot_id": 3,
        "label": "Chrome #3",
        "port": 9224,
        "profile_name": "chrome_slot_3",
        "enabled": False,
    },
    {
        "slot_id": 4,
        "label": "Chrome #4",
        "port": 9225,
        "profile_name": "chrome_slot_4",
        "enabled": False,
    },
]

# Dedicated Isolated Chrome CDP Instance for Pinterest Reference Discovery
PINTEREST_CDP_PORT = 9226
PINTEREST_CDP_PROFILE_NAME = "chrome_pinterest_ref"
PINTEREST_AUTO_CURATE_ENGINES = ("muse_cdp", "vision_api", "mechanical_only")


def get_pinterest_cdp_profile_dir() -> Path:
    return BROWSER_PROFILES_DIR / PINTEREST_CDP_PROFILE_NAME

# Fixed Picassy Categories (extensible via Studio Settings)
DEFAULT_PICASSY_CATEGORIES: List[str] = [
    "AI Prompts",
    "Anime",
    "Art",
    "Fashions",
    "Models",
    "Nail",
    "Photography Topics",
    "Posters & Visuals",
    "Tattoos",
    "Wallpaper",
]

FILENAME_STYLES: List[str] = [
    "picassy_slug",
    "studio_seq",
]

REFERENCE_STRENGTH_MODES: List[str] = [
    "balanced",
    "fashion_vibe",
    "character_lock",
    "layout_map",
    "subject_keep",
    "style_only",
]

CARRIER_OVERRIDE_MODES: List[str] = [
    "auto",
    "flat_2d",
    "in_situ",
]

REALISM_MODES: List[str] = [
    "real_world",
    "studio_clean",
    "creative_fantasy",
]

SUBJECT_FOCUS_MODES: List[str] = [
    "balanced",
    "hero_spotlight",
    "detail_flatlay",
    "weighted_mix",
]

DEFAULT_SUBJECT_FOCUS_WEIGHTS: Dict[str, int] = {
    "hero_spotlight": 65,
    "balanced": 25,
    "detail_flatlay": 10,
}


def normalize_subject_focus(
    value: Optional[str],
    default: str = "balanced",
    strict: bool = False,
) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return default
    aliases = {
        "hero": "hero_spotlight",
        "spotlight": "hero_spotlight",
        "item_focus": "hero_spotlight",
        "detail": "detail_flatlay",
        "flatlay": "detail_flatlay",
        "mix": "weighted_mix",
    }
    raw = aliases.get(raw, raw)
    if raw in SUBJECT_FOCUS_MODES:
        return raw
    if strict:
        raise ValueError(
            f"Unsupported subject_focus '{value}'. Expected one of: {', '.join(SUBJECT_FOCUS_MODES)}."
        )
    return default


def normalize_subject_focus_weights(raw_weights: Any) -> Dict[str, int]:
    """
    Normalizes percentage weights for `weighted_mix` across (`hero_spotlight`, `balanced`, `detail_flatlay`)
    so each value is an integer in `0..100` and their sum is strictly `100`.
    """
    keys = ("hero_spotlight", "balanced", "detail_flatlay")
    if isinstance(raw_weights, str):
        try:
            import json as _json
            raw_weights = _json.loads(raw_weights)
        except Exception:
            raw_weights = None

    vals: Dict[str, float] = {}
    if isinstance(raw_weights, dict):
        for k in keys:
            try:
                v = float(raw_weights.get(k, 0.0))
            except Exception:
                v = 0.0
            vals[k] = max(0.0, v)
    else:
        return dict(DEFAULT_SUBJECT_FOCUS_WEIGHTS)

    total = sum(vals.values())
    if total <= 0.0:
        return dict(DEFAULT_SUBJECT_FOCUS_WEIGHTS)

    exact = {k: (vals[k] * 100.0) / total for k in keys}
    floored = {k: int(exact[k]) for k in keys}
    remainder = 100 - sum(floored.values())
    if remainder > 0:
        ranked = sorted(keys, key=lambda k: (exact[k] - floored[k], exact[k]), reverse=True)
        for i in range(remainder):
            floored[ranked[i % len(ranked)]] += 1
    return floored


def normalize_realism_mode(
    value: Optional[str],
    default: str = "real_world",
    strict: bool = False,
) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return default
    aliases = {
        "grounded": "real_world",
        "realistic": "real_world",
        "natural": "real_world",
        "editorial": "studio_clean",
        "studio": "studio_clean",
        "fantasy": "creative_fantasy",
        "creative": "creative_fantasy",
    }
    raw = aliases.get(raw, raw)
    if raw in REALISM_MODES:
        return raw
    if strict:
        raise ValueError(
            f"Unsupported realism_mode '{value}'. Expected one of: {', '.join(REALISM_MODES)}."
        )
    return default


def get_recommended_realism_mode_for_category(
    category: Optional[str],
    theme: Optional[str] = None,
) -> str:
    low = (category or "").strip().lower()
    comb = f"{low} {(theme or '').strip().lower()}".strip()
    if any(
        kw in comb
        for kw in (
            "anime",
            "manga",
            "ghibli",
            "fantasy",
            "dragon",
            "cyberpunk",
            "sci-fi",
            "scifi",
            "neon",
            "gojo",
            "naruto",
            "luffy",
            "goku",
            "spiderman",
            "joker",
            "stitch",
            "sasuke",
            "3d render",
            "octane",
            "isometric",
        )
    ):
        return "creative_fantasy"
    if low == "posters & visuals" or ("poster" in low and "wallpaper" not in low):
        return "studio_clean"
    return "real_world"


def normalize_reference_strength(
    value: Optional[str],
    default: str = "balanced",
    strict: bool = False,
) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return default
    aliases = {
        "motif_carrier_lock": "balanced",
        "fashion_vibe_remix": "fashion_vibe",
        "character_pose_scene": "character_lock",
        "composition_remap": "layout_map",
    }
    raw = aliases.get(raw, raw)
    if raw in REFERENCE_STRENGTH_MODES:
        return raw
    if strict:
        raise ValueError(
            f"Unsupported reference_strength '{value}'. Expected one of: {', '.join(REFERENCE_STRENGTH_MODES)}."
        )
    return default


def normalize_carrier_override(
    value: Optional[str],
    default: str = "auto",
    strict: bool = False,
) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return default
    aliases = {
        "force_flat_2d": "flat_2d",
        "force_in_situ": "in_situ",
    }
    raw = aliases.get(raw, raw)
    if raw in CARRIER_OVERRIDE_MODES:
        return raw
    if strict:
        raise ValueError(
            f"Unsupported carrier_override '{value}'. Expected one of: {', '.join(CARRIER_OVERRIDE_MODES)}."
        )
    return default


DEFAULT_REFERENCE_PROFILES: Dict[str, Dict[str, Any]] = {
    "balanced": {
        "id": "balanced",
        "label": "Motif & Surface",
        "badge": "TATTOO · ART · NAIL",
        "description": "Khóa chất liệu & bề mặt (giấy ra giấy, da ra da, móng ra móng); vẽ mới hoàn toàn cấu trúc họa tiết không trùng 1:1",
        "recommended_categories": ["Tattoos", "Art", "Nail"],
        "instruction_template": (
            'Create a new "{theme}" design matching 100% of the attached reference\'s Style DNA '
            "and {carrier_clause}, inventing a fresh motif structure, linework flow, and arrangement."
        ),
        "custom_axis_label": "Motif redesign",
        "compositions": [
            "Re-arranged primary motif silhouette with balanced asymmetrical flow",
            "Fresh central focal structure with clean breathing margins",
            "Redesigned secondary ornament placement and organic visual rhythm",
            "Shifted focal weight with varied element scale and spacing",
            "Diagonal motif movement with fresh contour and negative-space balance",
            "Restructured motif proportions and refined internal detail hierarchy",
        ],
        "lighting": [
            "Consistent illumination and shading fidelity matching the reference surface",
            "Refined tonal contrast between crisp linework and soft midtone gradients",
            "Subtle highlight and shadow balance faithful to the reference medium",
            "Clean micro-detail clarity with natural, unforced tonal roll-off",
            "Delicate stipple, wash, or smooth shading depth matching the reference",
            "Crisp edge definition paired with soft transitional shading",
        ],
        "custom_axis": [
            "Invent new primary shape contours, element count, and fine ornament details",
            "Replace the exact reference pattern with a fresh sibling design in the same craft",
            "Vary line weight, curvature, and decorative accents while keeping the same medium",
            "Create a distinct companion motif with new symmetry and focal sub-elements",
            "Redraw the core subject with fresh proportions, posture, and detail placement",
            "Introduce new structural branching and secondary micro-motifs in the same style",
        ],
    },
    "fashion_vibe": {
        "id": "fashion_vibe",
        "label": "Fashion & Vibe Remix",
        "badge": "OUTFITS · LOOKBOOK",
        "description": "Khóa gu phối đồ, chất ảnh flash/mirror selfie/film & vibe makeup; đổi gương mặt mẫu mới, mix lại set trang phục và dáng đứng",
        "recommended_categories": ["Fashions"],
        "instruction_template": (
            'Create a fresh "{theme}" look matching the attached reference\'s exact fashion subculture, '
            "camera flash/film aesthetic, and {carrier_clause}: feature a DIFFERENT model face, "
            "remix new outfit pieces and accessories in the same aesthetic, and vary the pose."
        ),
        "custom_axis_label": "Outfit & pose remix",
        "compositions": [
            "Candid waist-up framing with relaxed off-center posture",
            "Full-fit mirror or street angle showcasing layered silhouette proportions",
            "Three-quarter casual turn highlighting garment drape and accessories",
            "Slightly elevated phone-angle framing with authentic candid energy",
            "Seated or leaning pose emphasizing footwear, hem, and outfit styling",
            "Balanced medium editorial crop focusing on neckline, hair, and layering",
        ],
        "lighting": [
            "Authentic candid flash and ambient room/street glow matching the reference vibe",
            "Warm indoor tungsten and soft mirror reflection tones faithful to the reference",
            "Crisp direct camera flash pop with natural shadow falloff",
            "Soft overcast urban daylight preserving true fabric texture and sheen",
            "Moody evening ambient light with subtle film highlight roll-off",
            "Clean natural window side-light accentuating garment weave and skin tone",
        ],
        "custom_axis": [
            "Mix a fresh top, bottom, and accessory combination within the exact same style aesthetic",
            "Swap garment textures and silhouette cut while keeping the signature subculture vibe",
            "Introduce a new hairstyle nuance, bag/jewelry accent, and relaxed hand gesture",
            "Re-style color blocking and layering proportions on a brand-new model identity",
            "Pair alternative outerwear or knitwear texture with fresh candid attitude",
            "Create a distinct sibling outfit coordination with new focal details",
        ],
    },
    "character_lock": {
        "id": "character_lock",
        "label": "Character / Subject Lock",
        "badge": "AI PROMPTS · ANIME",
        "description": "Giữ nguyên diện mạo nhân vật hoặc hình dáng sản phẩm mẫu; đổi tư thế, góc máy, hành động và bối cảnh xung quanh",
        "recommended_categories": ["AI Prompts", "Anime"],
        "instruction_template": (
            'Create a new "{theme}" shot preserving the core character identity or hero product design '
            "from the attached reference ({carrier_clause}), placing them in a fresh pose, camera angle, and setting."
        ),
        "custom_axis_label": "Pose & scene staging",
        "compositions": [
            "Dynamic three-quarter action or gesture framing with depth",
            "Expressive close medium portrait from a fresh viewing angle",
            "Wide environmental storytelling frame anchoring the subject in a new scene",
            "Over-the-shoulder or profile turn with strong foreground-background depth",
            "Low-angle heroic stance with clean spatial separation",
            "Relaxed candid mid-shot with natural interaction in the setting",
        ],
        "lighting": [
            "Cinematic directional key light with subtle rim separation",
            "Soft golden natural light wrapping smoothly across features",
            "Moody atmospheric contrast with warm practical highlights",
            "Crisp studio or daylight clarity preserving color fidelity",
            "Luminous backlit edge glow with balanced shadow detail",
            "Clean diffused ambient light matching the new scene mood",
        ],
        "custom_axis": [
            "Stage a fresh body posture, expression, and interactive prop in a new environment",
            "Shift wardrobe accents and background storytelling while keeping subject identity intact",
            "Capture a candid mid-motion moment from an alternate perspective",
            "Place the hero subject in a contrasting architectural or outdoor setting",
            "Vary gesture, head tilt, and framing distance for series variety",
            "Combine calm poised expression with fresh environmental depth cues",
        ],
    },
    "layout_map": {
        "id": "layout_map",
        "label": "Layout & Lighting Map",
        "badge": "WALLPAPER · POSTER",
        "description": "Khóa khung bố cục hình học, tỷ lệ khoảng trống (negative space) và ánh sáng/bảng màu; thay chủ thể bên trong bằng chủ đề mới",
        "recommended_categories": ["Wallpaper", "Posters & Visuals", "Photography Topics"],
        "instruction_template": (
            'Create a "{theme}" visual adopting the attached reference\'s spatial composition, '
            "negative-space balance, lighting mood, and color harmony ({carrier_clause}), replacing the focal subject cleanly."
        ),
        "custom_axis_label": "Focal subject staging",
        "compositions": [
            "Preserve generous breathing negative space balanced against a crisp focal mass",
            "Mirror the reference's geometric visual weight with fresh organic contours",
            "Layered depth planes transitioning smoothly from foreground to airy background",
            "Centered minimal emblem balance with clean peripheral margin",
            "Flowing diagonal visual rhythm anchored in the lower or upper third",
            "Symmetrical graphic alignment with refined tonal separation",
        ],
        "lighting": [
            "Match the reference's tonal gradient, highlight softness, and color temperature",
            "Luminous ambient glow with smooth shadow transitions",
            "Crisp directional light carving clean form against the backdrop",
            "Soft pastel or moody twilight wash faithful to the reference palette",
            "Subtle rim illumination separating focal form from negative space",
            "Balanced gallery-grade tonal contrast with zero harsh clipping",
        ],
        "custom_axis": [
            "Introduce a fresh thematic focal subject scaled cleanly to the layout",
            "Vary internal silhouette geometry while keeping clean lockscreen/poster breathing room",
            "Reinterpret the focal motif with alternate organic or architectural forms",
            "Shift color accent placement subtly within the reference's harmonic palette",
            "Craft a minimalist companion variation with distinct focal contours",
            "Balance fine foreground texture against calm uncluttered background air",
        ],
    },
    "subject_keep": {
        "id": "subject_keep",
        "label": "Close Sibling",
        "badge": "CLOSE",
        "description": "Biến tấu rất sát ảnh gốc: giữ nguyên bề mặt, chất liệu & chủ thể chính; chỉ đổi nhẹ bố cục và chi tiết phụ",
        "recommended_categories": [],
        "instruction_template": (
            'Create a close "{theme}" variation of the attached reference image: '
            "lock {carrier_clause}, preserving medium, palette, and core subject motif while varying layout and secondary details."
        ),
        "custom_axis_label": "Subtle detail shift",
        "compositions": [
            "Slightly shifted focal balance keeping close fidelity to original framing",
            "Subtle asymmetrical spacing adjustment with clean margins",
            "Refined secondary detail placement around the preserved core motif",
            "Gentle variation in contour flow and negative-space proportion",
            "Close sibling arrangement with refreshed minor accents",
            "Balanced micro-shift in posture and supporting elements",
        ],
        "lighting": [
            "Exact illumination and shading fidelity matching the reference image",
            "Consistent tonal contrast and highlight roll-off faithful to the input",
            "Subtle micro-shading refinement keeping identical mood and palette",
            "Clean surface texture and shadow balance matching the reference",
        ],
        "custom_axis": [
            "Adjust secondary ornaments, micro-textures, and spacing subtly without losing the core look",
            "Vary minor accessory or contour nuances while preserving the main motif",
            "Refresh supporting linework and edge accents as a close companion piece",
            "Shift subtle pose angle and secondary element count on the same surface",
        ],
    },
    "style_only": {
        "id": "style_only",
        "label": "Pure Style DNA",
        "badge": "LOOSE",
        "description": "Tự do nhất: chỉ mượn bút pháp nghệ thuật, hạt chất liệu & bảng màu để dựng chủ thể và khung cảnh mới hoàn toàn",
        "recommended_categories": [],
        "instruction_template": (
            'Create a brand-new "{theme}" visual borrowing ONLY the artistic medium, '
            "surface texture, lighting mood, and color palette from the attached reference image ({carrier_clause}), "
            "freely staging a fresh subject arrangement and setting."
        ),
        "custom_axis_label": "Creative scene staging",
        "compositions": [
            "Wide environmental composition with strong foreground-to-background depth",
            "Rule-of-thirds editorial placement in a fresh setting",
            "Dynamic diagonal perspective with expressive negative space",
            "Intimate close-up crop highlighting tactile medium and brushwork",
            "Symmetrical hero framing in an imaginative new environment",
            "Layered storytelling arrangement with distinct silhouette",
        ],
        "lighting": [
            "Atmospheric lighting mood and color harmony inspired by the reference",
            "Warm directional glow paired with rich tonal shadow depth",
            "Soft diffused ambient illumination showcasing medium texture",
            "Dramatic rim and side lighting translated into the reference palette",
        ],
        "custom_axis": [
            "Invent a completely fresh scene, subject pose, and spatial story in the borrowed medium",
            "Explore a new perspective and environmental context using the reference's color DNA",
            "Stage a distinct focal subject and mood variation with zero layout repetition",
            "Combine fresh architectural or natural elements rendered in the exact reference craft",
        ],
    },
}


def normalize_reference_mode_profiles(raw_profiles: Any) -> Dict[str, Dict[str, Any]]:
    """Sanitizes user-customized reference mode overrides stored in `settings`."""
    if not isinstance(raw_profiles, dict):
        return {}
    cleaned: Dict[str, Dict[str, Any]] = {}
    for mode_id, entry in raw_profiles.items():
        if mode_id not in DEFAULT_REFERENCE_PROFILES or not isinstance(entry, dict):
            continue
        item: Dict[str, Any] = {}
        for str_key in ("label", "description", "instruction_template", "custom_axis_label"):
            if str_key in entry and entry[str_key] is not None:
                val = str(entry.get(str_key) or "").strip()
                if val or str_key in ("description", "custom_axis_label"):
                    item[str_key] = val[:600]
        for list_key in ("compositions", "lighting", "custom_axis"):
            raw_list = entry.get(list_key)
            if isinstance(raw_list, list):
                lines = [str(x).strip()[:200] for x in raw_list if str(x).strip()]
                if lines:
                    item[list_key] = lines[:20]
        if item:
            cleaned[mode_id] = item
    return cleaned


def get_effective_reference_profiles(
    custom_overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Merges user customizations over `DEFAULT_REFERENCE_PROFILES` and marks `is_customized`."""
    norm_custom = normalize_reference_mode_profiles(custom_overrides)
    merged: Dict[str, Dict[str, Any]] = {}
    for mode_id, factory in DEFAULT_REFERENCE_PROFILES.items():
        override = norm_custom.get(mode_id) or {}
        combined = {
            **factory,
            "compositions": list(override.get("compositions") or factory["compositions"]),
            "lighting": list(override.get("lighting") or factory["lighting"]),
            "custom_axis": list(override.get("custom_axis") or factory["custom_axis"]),
            "label": override.get("label") or factory["label"],
            "description": (
                override["description"]
                if "description" in override
                else factory["description"]
            ),
            "instruction_template": override.get("instruction_template") or factory["instruction_template"],
            "custom_axis_label": (
                override["custom_axis_label"]
                if "custom_axis_label" in override and override["custom_axis_label"]
                else factory["custom_axis_label"]
            ),
            "is_customized": bool(override),
        }
        merged[mode_id] = combined
    return merged

METADATA_PROVIDERS: List[str] = [
    "auto",
    "gemini",
    "openai",
    "openai_compatible",
    "browser_cdp",
    "template",
]

METADATA_VISION_MODES: List[str] = [
    "thumbnail_512",
    "text_only",
]


def normalize_filename_style(
    value: Optional[str],
    default: str = "picassy_slug",
    strict: bool = False,
) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return default
    if raw in FILENAME_STYLES:
        return raw
    if strict:
        raise ValueError(f"Unsupported filename_style '{value}'.")
    return default


def normalize_picassy_categories(raw_categories: Any) -> List[str]:
    if isinstance(raw_categories, str):
        items = [line.strip() for line in raw_categories.replace(",", "\n").splitlines()]
    elif isinstance(raw_categories, list):
        items = [str(item).strip() for item in raw_categories]
    else:
        items = []
    out: List[str] = []
    seen: set[str] = set()
    for item in items:
        if not item:
            continue
        low = item.lower()
        if low not in seen:
            seen.add(low)
            out.append(item)
    return out or list(DEFAULT_PICASSY_CATEGORIES)


def normalize_cdp_slots(raw_slots: Any) -> List[Dict[str, Any]]:
    by_id: Dict[int, Dict[str, Any]] = {}
    if isinstance(raw_slots, list):
        for entry in raw_slots:
            if not isinstance(entry, dict):
                continue
            try:
                sid = int(entry.get("slot_id") or 0)
            except Exception:
                continue
            if 1 <= sid <= MAX_CDP_SLOTS:
                by_id[sid] = entry

    normalized: List[Dict[str, Any]] = []
    for default_slot in DEFAULT_CDP_SLOTS:
        sid = int(default_slot["slot_id"])
        raw = by_id.get(sid) or {}
        label = str(raw.get("label") or default_slot["label"]).strip()[:48] or default_slot["label"]
        try:
            port = int(raw.get("port") or default_slot["port"])
        except Exception:
            port = int(default_slot["port"])
        if port < 9000 or port > 65000:
            port = int(default_slot["port"])
        profile_name = str(raw.get("profile_name") or default_slot["profile_name"]).strip()
        if not profile_name or "/" in profile_name or "\\" in profile_name or ".." in profile_name:
            profile_name = str(default_slot["profile_name"])
        enabled = bool(raw.get("enabled")) if "enabled" in raw else bool(default_slot["enabled"])
        normalized.append(
            {
                "slot_id": sid,
                "label": label,
                "port": port,
                "profile_name": profile_name,
                "enabled": enabled,
            }
        )
    return normalized


def get_slot_profile_dir(slot_cfg: Dict[str, Any]) -> Path:
    profile_name = str(slot_cfg.get("profile_name") or "chrome_ai_master").strip()
    if not profile_name or "/" in profile_name or "\\" in profile_name or ".." in profile_name:
        profile_name = "chrome_ai_master"
    return BROWSER_PROFILES_DIR / profile_name


def split_api_keys(raw_value: Optional[str]) -> List[str]:
    if not raw_value:
        return []
    parts = [
        tok.strip()
        for line in str(raw_value).splitlines()
        for tok in line.split(",")
    ]
    seen: set[str] = set()
    out: List[str] = []
    for p in parts:
        if p and "••••" not in p and p not in seen:
            seen.add(p)
            out.append(p)
    return out

# Supported Aspect Ratios
ASPECT_RATIOS: Dict[str, Tuple[int, int]] = {
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
    "2:3": (1000, 1500),
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "3:2": (1620, 1080),
}


def normalize_aspect_ratio_weights(
    raw_weights: Any,
    allowed_ratios: Optional[List[str]] = None,
) -> Dict[str, int]:
    """
    Normalizes percentage weights for multi-aspect-ratio rotation across valid keys in `ASPECT_RATIOS`
    (optionally filtered by `allowed_ratios`) so positive integers sum strictly to `100`.
    Returns `{}` when no valid positive entries exist (meaning single-ratio mode using `job.aspect_ratio`).
    """
    if isinstance(raw_weights, str):
        try:
            import json as _json
            raw_weights = _json.loads(raw_weights)
        except Exception:
            raw_weights = None
    if not isinstance(raw_weights, dict):
        return {}

    valid_keys = [
        k for k in ASPECT_RATIOS.keys()
        if allowed_ratios is None or k in allowed_ratios
    ]
    vals: Dict[str, float] = {}
    for k in valid_keys:
        if k not in raw_weights:
            continue
        try:
            v = float(raw_weights.get(k, 0.0))
        except Exception:
            v = 0.0
        if v > 0.0:
            vals[k] = v

    total = sum(vals.values())
    if total <= 0.0:
        return {}

    active_keys = [k for k in valid_keys if k in vals]
    exact = {k: (vals[k] * 100.0) / total for k in active_keys}
    floored = {k: int(exact[k]) for k in active_keys}
    remainder = 100 - sum(floored.values())
    if remainder > 0:
        ranked = sorted(active_keys, key=lambda k: (exact[k] - floored[k], exact[k]), reverse=True)
        for i in range(remainder):
            floored[ranked[i % len(ranked)]] += 1
    return {k: v for k, v in floored.items() if v > 0}

# Supported Metadata Languages (Title & Description)
METADATA_LANGUAGES: List[str] = [
    "English",
    "Vietnamese",
    "Japanese",
    "Korean",
    "French",
    "German",
    "Spanish",
]

_UPPER_ACRONYMS = {
    "ai", "seo", "3d", "2d", "4k", "8k", "hd", "ui", "ux", "tv", "diy", "led", "uv", "rgb", "y2k"
}


def format_picassy_keyword(raw_text: Optional[str]) -> str:
    """
    Normalizes any raw keyword, theme, or image filename into clean Title-Case words
    with zero hyphens/underscores (e.g. 'beautiful-image-1.png' -> 'Beautiful Image',
    '1989_nails' -> '1989 Nails', 'Sympathy Messages' -> 'Sympathy Messages').
    """
    s = str(raw_text or "").strip()
    if not s:
        return ""
    s = re.sub(r"\.(?:png|jpe?g|webp|gif|avif)$", "", s, flags=re.IGNORECASE).strip()
    if re.match(r"^\d{3}_[a-zA-Z]", s):
        s = re.sub(r"^\d{3}_+", "", s)
    elif re.search(r"[-_][a-zA-Z].*[-_]\d+$", s) or re.match(r"^[a-zA-Z][a-zA-Z0-9]*[-_]\d+$", s):
        s = re.sub(r"[-_]\d+$", "", s)

    s = re.sub(r"[-_]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return ""

    out_words: List[str] = []
    for word in s.split(" "):
        if not word:
            continue
        low = word.lower()
        if low in _UPPER_ACRONYMS:
            out_words.append(low.upper())
        elif len(word) >= 2 and word.isupper():
            out_words.append(word)
        elif re.match(r"^\d+[a-zA-Z]+$", word):
            out_words.append(word.lower())
        else:
            out_words.append(word[0].upper() + word[1:])
    return " ".join(out_words)


def format_picassy_keyword_prose(raw_text: Optional[str]) -> str:
    """
    Normalizes any raw keyword, theme, or image filename into natural lowercase prose words
    without hyphens/underscores (preserving true acronyms like AI, 3D, 4K, Y2K), suitable
    for mid-sentence use inside `description` and `alt_text`.
    e.g. 'beautiful-image-1.png' -> 'beautiful image', 'Accent Nails Designs' -> 'accent nails designs',
    'ai-prompts' -> 'AI prompts'.
    """
    titled = format_picassy_keyword(raw_text)
    if not titled:
        return ""
    out_words: List[str] = []
    for word in titled.split(" "):
        if not word:
            continue
        low = word.lower()
        if low in _UPPER_ACRONYMS:
            out_words.append(low.upper())
        else:
            out_words.append(low)
    return " ".join(out_words)


def format_picassy_sentence_case(raw_text: Optional[str]) -> str:
    """
    Converts prose (`description`, `alt_text`) into clean Sentence case:
    only the first word of each sentence (at string start or after `.`, `!`, `?`) has its
    first letter capitalized; all remaining words (including Title-Cased keywords) become
    natural lowercase while preserving true uppercase acronyms (`AI`, `3D`, `4K`, `Y2K`, etc.).
    """
    s = " ".join(str(raw_text or "").split())
    if not s:
        return ""

    tokens = s.split(" ")
    out_tokens: List[str] = []
    sentence_start = True

    for tok in tokens:
        if not tok:
            continue
        subparts = tok.split("-")
        rebuilt_subs: List[str] = []
        for idx, sub in enumerate(subparts):
            m = re.match(r"^([^\w]*)([\w]+)([^\w]*)$", sub, flags=re.UNICODE)
            if not m:
                rebuilt_subs.append(sub)
                continue
            lead, core, trail = m.group(1), m.group(2), m.group(3)
            low = core.lower()
            if low in _UPPER_ACRONYMS:
                formatted_core = low.upper()
                if idx == 0:
                    sentence_start = False
            elif sentence_start and idx == 0:
                formatted_core = low[0].upper() + low[1:] if low[0].isalpha() else low
                sentence_start = False
            else:
                formatted_core = low
            rebuilt_subs.append(f"{lead}{formatted_core}{trail}")

        rebuilt_tok = "-".join(rebuilt_subs)
        out_tokens.append(rebuilt_tok)

        stripped_end = rebuilt_tok.rstrip("\"'”’)]}")
        if stripped_end.endswith((".", "!", "?")):
            sentence_start = True

    return " ".join(out_tokens)


# Supported Post-Image Metadata Export Modes (Picassy CSV Only or Image Only)
# - "csv": Generate Picassy Title, Description & Alt Text -> export single `pin-import.csv` alongside images
# - "none": Skip post-image metadata and export images only (maximum speed)
METADATA_EXPORT_MODES: List[str] = [
    "csv",
    "none",
]

INCLUDE_PROMPT_CSV_POLICIES: List[str] = [
    "auto_ai_prompts",
    "always_off",
    "always_on",
]

DEFAULT_PROMPT_CSV_CATEGORIES: List[str] = [
    "AI Prompts",
]

METADATA_MODEL_PRESETS: List[Dict[str, str]] = [
    {
        "id": "gemini-3.1-flash-lite-preview",
        "label": "Gemini 3.1 Flash-Lite (Rẻ nhất · Chống lặp nhanh)",
        "provider": "gemini",
    },
    {
        "id": "gemini-3-flash-preview",
        "label": "Gemini 3 Flash (Sáng tạo cao)",
        "provider": "gemini",
    },
    {
        "id": "gemini-2.5-flash-lite",
        "label": "Gemini 2.5 Flash-Lite (Ổn định · Siêu tiết kiệm)",
        "provider": "gemini",
    },
    {
        "id": "gpt-4o-mini",
        "label": "OpenAI GPT-4o mini",
        "provider": "openai",
    },
]


def normalize_prompt_csv_categories(raw_categories: Any) -> List[str]:
    """
    Normalizes the list of categories where exporting the `prompt` column in `pin-import.csv`
    is enabled by default. Unlike `picassy_categories`, an explicit empty list `[]` is preserved
    when the user unchecks every category.
    """
    if raw_categories is None:
        return list(DEFAULT_PROMPT_CSV_CATEGORIES)
    if isinstance(raw_categories, str):
        items = [line.strip() for line in raw_categories.replace(",", "\n").splitlines()]
    elif isinstance(raw_categories, list):
        items = [str(item).strip() for item in raw_categories]
    else:
        return list(DEFAULT_PROMPT_CSV_CATEGORIES)
    out: List[str] = []
    seen: set[str] = set()
    for item in items:
        if not item:
            continue
        low = item.lower()
        if low not in seen:
            seen.add(low)
            out.append(item)
    return out


def normalize_include_prompt_policy(
    value: Optional[str],
    default: str = "auto_ai_prompts",
    strict: bool = False,
) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return default
    if raw in INCLUDE_PROMPT_CSV_POLICIES:
        return raw
    if strict:
        raise ValueError(
            f"Unsupported default_include_prompt_policy '{value}'. Expected one of: {', '.join(INCLUDE_PROMPT_CSV_POLICIES)}."
        )
    return default


def resolve_default_include_prompt_csv(
    category: Optional[str],
    policy: Optional[str] = "auto_ai_prompts",
    prompt_csv_categories: Optional[List[str]] = None,
) -> bool:
    pol = normalize_include_prompt_policy(policy, default="auto_ai_prompts")
    if pol == "always_on":
        return True
    if pol == "always_off":
        return False
    cat_low = (category or "").strip().lower()
    if not cat_low:
        return False
    allowed = normalize_prompt_csv_categories(prompt_csv_categories)
    return any(c.strip().lower() == cat_low for c in allowed)


def normalize_metadata_export_mode(
    value: Optional[str],
    default: str = "csv",
    strict: bool = False,
) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        if strict and value is not None:
            raise ValueError("Invalid metadata_export_mode.")
        return default
    if raw in METADATA_EXPORT_MODES:
        return raw
    if raw in ("json", "caption"):
        if strict:
            raise ValueError(
                f"Unsupported metadata_export_mode '{value}'. Expected one of: {', '.join(METADATA_EXPORT_MODES)}."
            )
        return "csv"
    if strict:
        raise ValueError(
            f"Unsupported metadata_export_mode '{value}'. Expected one of: {', '.join(METADATA_EXPORT_MODES)}."
        )
    return default

# Supported Exported Image Formats (per-set override or workspace default)
# - "original": Keep exact bytes & format returned by provider (preserves provenance)
# - "png": Re-encode atomically as lossless PNG (.png)
# - "jpg": Re-encode atomically as JPEG (.jpg, quality=95)
# - "webp": Re-encode atomically as WebP (.webp, quality=95)
EXPORT_IMAGE_FORMATS: List[str] = [
    "original",
    "png",
    "jpg",
    "webp",
]


def normalize_export_image_format(
    value: Optional[str],
    default: str = "original",
    strict: bool = False,
) -> str:
    """Normalize and validate an exported image format string."""
    raw = (value or "").strip().lower()
    if not raw:
        if strict and value is not None:
            raise ValueError("Invalid export_image_format.")
        return default
    if raw == "jpeg":
        raw = "jpg"
    if raw in EXPORT_IMAGE_FORMATS:
        return raw
    if strict:
        raise ValueError(
            f"Unsupported export_image_format '{value}'. Expected one of: {', '.join(EXPORT_IMAGE_FORMATS)}."
        )
    return default

DEFAULT_CAPTION_PROMPT: str = (
    "Write natural, grammatically clean SEO image metadata tailored to this image: "
    "a concise Title (max 60 chars, starting directly with the exact primary keyword), "
    "a natural Description (max 160 chars, containing the primary keyword naturally), "
    "and a faithful Screen-Reader Alt Text (100-125 chars, describing the visible scene)."
)

CAPTION_STYLE_PRESETS: List[Dict[str, str]] = [
    {
        "id": "picassy_standard",
        "label": "Picassy SEO (Default)",
        "prompt": DEFAULT_CAPTION_PROMPT,
    },
    {
        "id": "picassy_beauty_fashion",
        "label": "Beauty, Nails & Fashion",
        "prompt": (
            "Write natural Picassy SEO metadata highlighting finish, color harmony, and seasonal styling: "
            "Title <= 60 chars starting with exact keyword, Description <= 160 chars without hashtags, "
            "and truthful Alt Text strictly 100-125 chars."
        ),
    },
    {
        "id": "picassy_art_wallpaper",
        "label": "Art, Anime & Wallpaper",
        "prompt": (
            "Write evocative yet concise Picassy SEO metadata focusing on composition, lighting mood, and palette: "
            "Title <= 60 chars starting with exact keyword, Description <= 160 chars without hashtags, "
            "and vivid Alt Text strictly 100-125 chars."
        ),
    },
    {
        "id": "picassy_editorial_photo",
        "label": "Photography & Visuals",
        "prompt": (
            "Write editorial Picassy SEO metadata emphasizing camera perspective, texture, and atmosphere: "
            "Title <= 60 chars starting with exact keyword, Description <= 160 chars without hashtags, "
            "and screen-reader Alt Text strictly 100-125 chars."
        ),
    },
]

# Browser AI Engines (CDP :9222)
AI_ENGINES: Dict[str, Dict[str, str]] = {
    "gemini": {
        "label": "Gemini",
        "url": "https://gemini.google.com/app",
        "domain": "gemini.google.com",
    },
    "chatgpt": {
        "label": "ChatGPT",
        "url": "https://chatgpt.com/",
        "domain": "chatgpt.com",
    },
    "muse": {
        "label": "Muse",
        "url": "https://muse.ai/thread/new",
        "domain": "muse.ai",
    },
    "grok": {
        "label": "Grok",
        "url": "https://grok.com/",
        "domain": "grok.com",
    },
}

# Provider & Model Registry with Capability Declarations
PROVIDER_MODELS: Dict[str, Dict[str, Any]] = {
    "chrome-cdp/gemini": {
        "id": "chrome-cdp/gemini",
        "label": "Gemini · Browser CDP (:9222)",
        "provider": "chrome-cdp",
        "engine": "gemini",
        "mode": "browser_cdp",
        "supports_reference_image": True,
        "max_reference_images_per_turn": 1,
        "supported_aspect_ratios": ["1:1", "4:5", "2:3", "9:16", "16:9", "3:2"],
        "supported_formats": ["original", "png", "jpg", "webp"],
        "max_concurrency": 1,
        "rate_limit_note": "Sequential browser session (1 image/turn) · Requires signed-in Gemini tab on :9222",
        "cost_estimate": "Included in Google account session",
    },
    "chrome-cdp/chatgpt": {
        "id": "chrome-cdp/chatgpt",
        "label": "ChatGPT · Browser CDP (:9222)",
        "provider": "chrome-cdp",
        "engine": "chatgpt",
        "mode": "browser_cdp",
        "supports_reference_image": True,
        "max_reference_images_per_turn": 1,
        "supported_aspect_ratios": ["1:1", "4:5", "2:3", "9:16", "16:9", "3:2"],
        "supported_formats": ["original", "png", "jpg", "webp"],
        "max_concurrency": 1,
        "rate_limit_note": "Sequential browser session · Subject to ChatGPT web generation quota",
        "cost_estimate": "Included in OpenAI account session",
    },
    "chrome-cdp/muse": {
        "id": "chrome-cdp/muse",
        "label": "Muse · Browser CDP (:9222)",
        "provider": "chrome-cdp",
        "engine": "muse",
        "mode": "browser_cdp",
        "supports_reference_image": True,
        "max_reference_images_per_turn": 1,
        "supported_aspect_ratios": ["1:1", "4:5", "2:3", "9:16", "16:9", "3:2"],
        "supported_formats": ["original", "png", "jpg", "webp"],
        "max_concurrency": 1,
        "rate_limit_note": "Sequential browser session (~2K native, ~15–25s/img) · Requires signed-in muse.ai tab",
        "cost_estimate": "Included in Muse account session",
    },
    "chrome-cdp/grok": {
        "id": "chrome-cdp/grok",
        "label": "Grok · Browser CDP (:9222)",
        "provider": "chrome-cdp",
        "engine": "grok",
        "mode": "browser_cdp",
        "supports_reference_image": True,
        "max_reference_images_per_turn": 1,
        "supported_aspect_ratios": ["1:1", "4:5", "2:3", "9:16", "16:9", "3:2"],
        "supported_formats": ["original", "png", "jpg", "webp"],
        "max_concurrency": 1,
        "rate_limit_note": "Sequential browser session · Subject to Grok web quota",
        "cost_estimate": "Included in X/Grok account session",
    },
    "gemini-api/imagen-3": {
        "id": "gemini-api/imagen-3",
        "label": "Google Gemini / Imagen API",
        "provider": "gemini-api",
        "engine": "gemini_api",
        "mode": "official_api",
        "supports_reference_image": True,
        "max_reference_images_per_turn": 1,
        "supported_aspect_ratios": ["1:1", "4:5", "2:3", "9:16", "16:9"],
        "supported_formats": ["original", "png", "jpg", "webp"],
        "max_concurrency": 1,
        "rate_limit_note": "Requires Gemini API Key in Settings · Quota governed by Google AI Studio tier",
        "cost_estimate": "~$0.03–$0.04 per image",
    },
    "openai-api/gpt-image-1": {
        "id": "openai-api/gpt-image-1",
        "label": "OpenAI GPT-Image-1 API",
        "provider": "openai-api",
        "engine": "openai_api",
        "mode": "official_api",
        "supports_reference_image": True,
        "max_reference_images_per_turn": 1,
        "supported_aspect_ratios": ["1:1", "4:5", "2:3", "9:16", "16:9", "3:2"],
        "supported_formats": ["original", "png", "jpg", "webp"],
        "max_concurrency": 1,
        "rate_limit_note": "Requires OpenAI API Key in Settings · Quota governed by OpenAI tier",
        "cost_estimate": "~$0.04–$0.08 per image",
    },
}

# Built-in Variation & Fixed Element Presets for the Create / Plan Studio
STUDIO_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "auto_universal",
        "label": "Universal Adaptive (Default)",
        "description": "Versatile, subject-faithful variations that adapt naturally to any theme or reference image.",
        "fixed_elements": {
            "subject": "",
            "style": "High-resolution editorial photography, crisp focus, authentic texture",
            "color_palette": "Harmonious natural tones faithful to the theme",
            "brand_mood": "Refined, clean, cohesive visual storytelling",
        },
        "variation_axes": {
            "camera_angles": [
                "Close-up three-quarter angle focusing on primary subject details",
                "Overhead top-down flatlay perspective",
                "Intimate macro close-up highlighting fine surface texture and finish",
                "Soft eye-level editorial framing with shallow depth of field",
                "Angled profile view with clean background separation",
                "Balanced medium framing showing subject in natural context",
            ],
            "lighting": [
                "Soft diffused natural window light with gentle highlights",
                "Warm golden-hour sunlight with luminous surface tones",
                "Clean studio softbox lighting with crisp specular reflections",
                "Bright airy daylight with soft shadow roll-off",
                "Warm ambient indoor glow with subtle rim lighting",
                "High-clarity editorial key light emphasizing gloss and texture",
            ],
            "compositions": [
                "Centered hero framing with clean negative space",
                "Rule-of-thirds placement with subtle complementary styling",
                "Tight detail crop emphasizing form, finish, and craftsmanship",
                "Diagonal dynamic composition with soft foreground depth",
                "Symmetrical editorial balance",
                "Layered close-up composition with creamy bokeh background",
            ],
            "atmospheres": [
                "Authentic environment naturally suited to the subject",
                "Clean minimalist backdrop with subtle tonal depth",
                "Warm contemporary setting with balanced depth",
                "Refined editorial backdrop with subtle tonal gradient",
                "Natural daylight setting with organic textures",
                "Polished atmospheric environment with soft reflections",
            ],
        },
    },
    {
        "id": "apparel_lookbook",
        "label": "Apparel & Outfit Lookbook",
        "description": "Sweaters, pants, dresses, and street/studio outfit framing with true fabric drape and clean background.",
        "fixed_elements": {
            "subject": "Wearable garment silhouette and natural outfit styling",
            "style": "Candid 35mm and natural lookbook fashion photography, honest fabric weave and skin texture",
            "color_palette": "True garment dye fidelity paired with understated neutral companion tones",
            "brand_mood": "Effortless everyday style, clear garment readability",
        },
        "variation_axes": {
            "camera_angles": [
                "Standing eye-level three-quarter fashion framing",
                "Waist-up medium portrait highlighting upper garment fit and neckline",
                "Full-length standing street or indoor mirror angle showing full silhouette",
                "Relaxed mid-stride walking perspective capturing natural fabric movement",
                "Clean straight-on lookbook framing with uncluttered margin",
                "Slightly angled side-three-quarter view showing garment cut and drape",
            ],
            "lighting": [
                "Soft natural window daylight revealing knit weave and seam construction",
                "Even overcast outdoor street daylight with accurate fabric colors",
                "Warm indoor afternoon light with gentle natural shadow falloff",
                "Clean diffused studio daylight without harsh plastic specular glare",
                "Candid indoor ambient glow with soft tonal contrast",
                "Morning directional daylight accentuating textile fold and drape",
            ],
            "compositions": [
                "Centered hero garment framing occupying primary visual weight",
                "Rule-of-thirds standing lookbook placement against calm wall",
                "Clean vertical full-silhouette framing with breathing room",
                "Medium torso-to-hip crop emphasizing weave, collar, and waist fit",
                "Waist-to-ankle lower-body framing showcasing trouser/skirt drape",
                "Tactile garment detail crop highlighting fabric pattern and tailoring",
            ],
            "atmospheres": [
                "Clean matte plaster apartment wall in natural window light",
                "Uncluttered minimalist dressing mirror corner",
                "Quiet sunlit sidewalk against muted stone facade",
                "Calm neutral studio cyclorama with soft floor contact shadow",
                "Warm timber and linen home interior softly out of focus",
                "Simple architectural doorway in diffused daylight",
            ],
        },
    },
    {
        "id": "beauty_fashion",
        "label": "Beauty & Nails Macro",
        "description": "Close-up manicure, hand poses, cosmetics, and fine jewelry with natural skin & gloss lighting.",
        "fixed_elements": {
            "subject": "Close-up beauty / manicure / styling detail",
            "style": "High-end beauty editorial photography, 100mm macro lens, luminous skin and gloss finish",
            "color_palette": "Flattering warm skin tones, rich pigment fidelity, soft neutral backdrop",
            "brand_mood": "Polished, modern luxury, effortless elegance",
        },
        "variation_axes": {
            "camera_angles": [
                "Intimate macro close-up on hands and nail artistry",
                "Elegant three-quarter hand pose resting on soft fabric",
                "Overhead flatlay hand composition against minimalist surface",
                "Close-up side profile highlighting gloss and contour",
                "Relaxed candid gesture holding a delicate ceramic or glass object",
                "Symmetrical dual-hand editorial beauty pose",
            ],
            "lighting": [
                "Soft diffused beauty dish lighting with crisp gloss catchlights",
                "Warm sunlit window glow across skin and polished surfaces",
                "Bright clean studio daylight with zero harsh shadows",
                "Golden-hour warm rim light with soft fill",
                "Luminous high-key beauty lighting",
                "Subtle dramatic studio spotlight emphasizing rich color depth",
            ],
            "compositions": [
                "Tight macro framing focused on nail finish and detail",
                "Graceful diagonal hand placement with negative space",
                "Rule-of-thirds beauty crop with soft blurred background",
                "Centered editorial composition with tactilesilk or stone prop",
                "Layered foreground-to-background hand pose",
                "Minimalist close-up with clean geometric balance",
            ],
            "atmospheres": [
                "Clean ivory silk and cashmere studio surface",
                "Sunlit travertine vanity with subtle botanical shadow",
                "Warm minimalist salon sanctuary",
                "Soft neutral stone backdrop with diffused daylight",
                "Modern editorial lookbook set with warm tones",
                "Quiet luxury dressing table in morning light",
            ],
        },
    },
    {
        "id": "editorial_product",
        "label": "Product Studio",
        "description": "Tactile studio product photography with controlled directional lighting and clean geometry.",
        "fixed_elements": {
            "subject": "Hero product form and material texture",
            "style": "High-end editorial studio photography, 85mm prime lens, crisp micro-contrast",
            "color_palette": "Warm travertine stone, brushed aluminum, muted charcoal shadows",
            "brand_mood": "Quiet precision, tactile minimalism",
        },
        "variation_axes": {
            "camera_angles": [
                "Three-quarter hero angle at 35 degrees",
                "Top-down 90-degree architectural flatlay",
                "Low-angle monolithic silhouette view",
                "Extreme macro detail on surface texture and edges",
                "Eye-level symmetrical pedestal composition",
                "Off-center diagonal perspective with shallow depth of field",
            ],
            "lighting": [
                "Hard morning side-light casting long geometric shadows",
                "Diffused overhead softbox with subtle rim highlight",
                "Warm golden-hour window shaft across textured stone",
                "High-contrast chiaroscuro spotlight on dark graphite ground",
                "Soft overcast studio bounce with crisp specular reflections",
                "Backlit translucent glow emphasizing silhouette contour",
            ],
            "compositions": [
                "Rule-of-thirds placement balanced by raw mineral prop",
                "Centered monolithic framing with generous negative space",
                "Dynamic diagonal arrangement on stepped plinths",
                "Layered foreground blur leading to sharp hero subject",
                "Minimalist diptych balance with geometric shadow play",
                "Close-cropped asymmetric corner framing",
            ],
            "atmospheres": [
                "Sunlit gallery plinth with travertine and raw linen",
                "Dark basalt studio surface with subtle mist",
                "Brushed concrete workshop bench at dawn",
                "Warm cedar and handmade ceramic backdrop",
                "Monochrome architectural alcove with soft dust motes",
                "Minimalist glass and anodized metal laboratory surface",
            ],
        },
    },
    {
        "id": "architectural_interior",
        "label": "Architecture & Interior",
        "description": "Spatial studies across angles, natural daylight shifts, and material compositions.",
        "fixed_elements": {
            "subject": "Architectural space and curated interior furniture",
            "style": "Editorial architectural digest photography, tilt-shift 24mm rectilinearity",
            "color_palette": "Warm oak, raw plaster, limewash ivory, deep olive foliage",
            "brand_mood": "Serene, lived-in calm, timeless craftsmanship",
        },
        "variation_axes": {
            "camera_angles": [
                "Wide-angle establishing view down the central axis",
                "Intimate corner vignette focused on seating and window light",
                "Framing through an open doorway into an adjacent room",
                "Low tabletop perspective looking toward high ceiling beams",
                "Detail study of joinery, plaster wall, and ceramic vessel",
                "Exterior-to-interior courtyard view at dusk",
            ],
            "lighting": [
                "Crisp early morning sun streaming through linen curtains",
                "Zenithal skylight illumination on textured limewash",
                "Late afternoon amber light raking across floorboards",
                "Soft overcast daylight with warm recessed accent lamps",
                "Blue-hour twilight balanced by warm pendant glow",
                "Dappled courtyard tree shadows across raw stone floor",
            ],
            "compositions": [
                "Symmetrical one-point perspective with deep sightline",
                "Asymmetrical foreground table leading into open lounge",
                "Vertical framing emphasizing floor-to-ceiling aperture",
                "Layered spatial depth across foreground, midground, and courtyard",
                "Minimalist still-life corner with single sculptural chair",
                "Wide panoramic balance of built-in shelving and workspace",
            ],
            "atmospheres": [
                "Quiet morning stillness before the studio opens",
                "Rainy afternoon warmth with soft reflections on wood",
                "Breezy Mediterranean summer noon with open shutters",
                "Autumnal study with dried botanicals and tactile textiles",
                "Nordic winter clarity with pale low-angle sun",
                "Evening sanctuary with sculptural paper lanterns lit",
            ],
        },
    },
    {
        "id": "lifestyle_editorial",
        "label": "Editorial Lifestyle",
        "description": "Candid human-scale moments, natural environments, and cinematic film grain.",
        "fixed_elements": {
            "subject": "Authentic lifestyle moment and artisanal objects",
            "style": "35mm medium-format analog film aesthetic, Kodak Portra tonal range",
            "color_palette": "Earth tones, warm skin highlights, muted sage and espresso",
            "brand_mood": "Unstaged authenticity, tactile storytelling",
        },
        "variation_axes": {
            "camera_angles": [
                "Over-the-shoulder documentary perspective on hands at work",
                "Medium environmental portrait in natural workspace",
                "Close-up tactile interaction with tools and materials",
                "Wide environmental shot anchoring subject in architecture",
                "High-angle café table view capturing movement",
                "Candid profile framed through café window glass",
            ],
            "lighting": [
                "Natural window side-lighting with gentle shadow roll-off",
                "Golden-hour backlight with subtle lens halation",
                "Open shade outdoor clarity with soft ambient fill",
                "Warm tungsten café interior against cool rainy street",
                "Bright morning terrace sunlight with crisp contrast",
                "Dusk ambient glow with soft practical table lamp",
            ],
            "compositions": [
                "Subject in lower-right third with expansive environment",
                "Tight framing on hands, linen apron, and raw craft",
                "Frame-within-a-frame through archway or window",
                "Balanced foreground coffee cup and background artisan",
                "Dynamic candid motion with crisp focal point",
                "Serene negative-space composition against textured wall",
            ],
            "atmospheres": [
                "Bustling morning roastery with steam and natural wood",
                "Quiet ceramic workshop lined with drying bisque ware",
                "Sun-drenched courtyard table with sketchbook and espresso",
                "Rain-streaked window seat in an independent bookshop",
                "Late afternoon studio wrap-up with warm long shadows",
                "Weekend farmers market stall with organic textures",
            ],
        },
    },
    {
        "id": "cinematic_concept",
        "label": "Cinematic Concept",
        "description": "Atmospheric world-building with anamorphic framing, volumetric light, and rich depth.",
        "fixed_elements": {
            "subject": "Core thematic environment and focal motif",
            "style": "Anamorphic cinema lens, 65mm film stock, fine atmospheric depth",
            "color_palette": "Deep slate, warm amber tungsten, muted cyan shadows",
            "brand_mood": "Evocative, narrative-driven, high visual drama",
        },
        "variation_axes": {
            "camera_angles": [
                "Ultra-wide establishing vista with tiny scale figure",
                "Low-angle heroic perspective looking up at structure",
                "Eye-level corridor tracking shot with deep vanishing point",
                "High crane perspective looking down through mist",
                "Intimate close-up on weathered artifact in foreground",
                "Silhouette profile against illuminated horizon",
            ],
            "lighting": [
                "Volumetric god-rays piercing through high clerestory windows",
                "Cold moonlight contrasted with warm amber brazier glow",
                "Diffused fog illumination with soft silhouette separation",
                "Harsh zenithal beam in a dark subterranean chamber",
                "Break of dawn horizon light reflecting on wet stone",
                "Bioluminescent and practical warm lantern interplay",
            ],
            "compositions": [
                "Extreme scale contrast between monolithic architecture and foreground",
                "Leading lines converging on illuminated central threshold",
                "Foreground silhouette framing distant atmospheric vista",
                "Symmetrical monumental framing with water reflection",
                "Layered depth planes separated by rolling ground mist",
                "Asymmetrical cliffside perch overlooking vast expanse",
            ],
            "atmospheres": [
                "Dawn mist rising over ancient Brutalist sanctuary",
                "After-rain stillness with mirror-like basalt puddles",
                "High-altitude observatory under clearing storm clouds",
                "Sunbeams cutting through a towering botanical conservatory",
                "Twilight coastal monolith with calm tidal reflections",
                "Quiet library archive illuminated by warm reading lamps",
            ],
            "enabled_axes": {
                "camera_angles": True,
                "compositions": True,
                "lighting": True,
                "atmospheres": True,
                "custom_axis": False,
            },
            "custom_axis_label": "Scene Detail",
            "custom_axis": [],
        },
    },
    {
        "id": "wallpaper_abstract",
        "label": "Wallpaper & Screen Art",
        "description": "Phone/desktop wallpapers, tactile surfaces & calm lockscreen scenes. Camera Angles disabled by default for clean edge-to-edge fill.",
        "fixed_elements": {
            "subject": "Full-bleed edge-to-edge tactile wallpaper with calm upper negative space",
            "style": "Candid 35mm film and real physical surface photography, honest matte grain, natural daylight",
            "color_palette": "Muted chalky bone white, soft sage, faded ochre, warm raw stone neutrals",
            "brand_mood": "Calm, organic, understated lockscreen simplicity",
        },
        "variation_axes": {
            "camera_angles": [
                "Pure straight-on full-bleed wallpaper framing",
            ],
            "lighting": [
                "Diagonal morning window sunbeam casting soft natural shadows across the surface",
                "Even flat overcast daylight revealing crisp matte surface grain",
                "Warm late-afternoon slant sunlight with gentle natural shadow falloff",
                "Quiet north-facing window wash without harsh specular highlights",
                "Muted cloudy outdoor natural light preserving honest subtle tones",
                "Gentle indirect indoor daylight with soft ambient tonal depth",
            ],
            "compositions": [
                "Upper 55% calm negative space for lockscreen clock with subject rising from lower third",
                "Minimal asymmetrical lower-corner anchor with clean open upper frame",
                "Gentle diagonal natural shadow sweep across open matte ground",
                "Sparse organic arrangement settled neatly along the bottom third",
                "Quiet low horizon band transitioning into airy uncluttered upper half",
                "Full-bleed edge-to-edge tactile surface study with balanced breathing space",
            ],
            "atmospheres": [
                "Matte off-white limewash plaster wall full-bleed",
                "Seamless raw warm cream handmade cotton paper grain full-bleed",
                "Sunlit sheer natural white linen fabric with soft folds",
                "Pale weathered travertine stone with soft natural leaf shadows",
                "Cold-press textured rag paper full-bleed in soft window light",
                "Calm overcast pale sky backdrop with understated natural depth",
            ],
            "enabled_axes": {
                "camera_angles": False,
                "compositions": True,
                "lighting": True,
                "atmospheres": True,
                "custom_axis": True,
            },
            "custom_axis_label": "Tactile Medium & Visual Archetype",
            "custom_axis": [
                "Candid 35mm sun-shadow plaster wall snapshot with quiet organic detail",
                "Full-bleed flat scan of pressed botanicals on seamless handmade cotton paper",
                "Matte hand-painted gouache study filling cold-press watercolor paper",
                "Quiet morning window-light still life against sheer natural linen",
                "Misty overcast outdoor 35mm film photograph with generous airy space",
                "Soft natural sun-cast silhouette shadows across raw matte travertine stone",
            ],
        },
    },
    {
        "id": "fine_art_painting",
        "label": "Painting, Charcoal & Art",
        "description": "Charcoal sketches, watercolor, oil & gouache paintings. Disables rigid camera angles in favor of brushwork, canvas & composition.",
        "fixed_elements": {
            "subject": "Expressive traditional fine art study focusing on form, tonal contrast, and soul",
            "style": "Authentic hand-crafted fine art painting/drawing, visible brush & charcoal grain on cold-press rag paper",
            "color_palette": "Deep velvety charcoal black, warm raw umber, unbleached ivory paper, muted sepia midtones",
            "brand_mood": "Evocative, timeless atelier mastery, raw tactile emotion",
        },
        "variation_axes": {
            "camera_angles": [
                "Flat straight-on frontal artwork view filling the entire canvas",
            ],
            "lighting": [
                "Classical chiaroscuro chiaroscuro side-illumination carving deep shadow planes",
                "Soft north-facing atelier skylight revealing subtle midtone gradations",
                "Warm candlelight rim glow picking out textured highlight strokes",
                "High-key luminous wash leaving generous untouched ivory highlights",
                "Moody stormy diffused light with velvety dark tonal depth",
                "Crisp late-afternoon raking light across impasto & paper tooth",
            ],
            "compositions": [
                "Classical triangular study anchored near center canvas with fading vignette edges",
                "Off-center expressive portrait crop fading organically into raw paper grain",
                "Sweeping diagonal gesture study balancing dense charcoal strokes with negative space",
                "Intimate close crop emphasizing eyes, hand gesture, or core focal brushwork",
                "Minimalist zenith balance with delicate unfinished pencil construction lines",
                "Tall vertical scroll balance with atmospheric ink & pigment fade",
            ],
            "atmospheres": [
                "Raw cold-press heavyweight cotton paper grain with dusty charcoal smudges",
                "Aged warm parchment tone with subtle sepia wash undertones",
                "Expressive textured linen canvas showing rich palette-knife underpainting",
                "Mist-softened tonal ground evoking romantic impressionist stillness",
                "High-contrast monochrome gallery study with crisp dry-brush edges",
                "Translucent wet-on-wet watercolor bleed softening outer contours",
            ],
            "enabled_axes": {
                "camera_angles": False,
                "compositions": True,
                "lighting": True,
                "atmospheres": True,
                "custom_axis": True,
            },
            "custom_axis_label": "Medium, Stroke & Texture",
            "custom_axis": [
                "Bold willow charcoal sweeps blended softly with fingertip sfumato",
                "Fine cross-hatched graphite and compressed charcoal linework accents",
                "Expressive impasto oil brushstrokes with crisp palette-knife ridges",
                "Delicate translucent watercolor glazes layered over loose ink contours",
                "Loose dry-brush gouache highlights lifting off raw toned paper",
                "Velvety konte crayon tonal rubbing paired with sharp white chalk highlights",
            ],
        },
    },
    {
        "id": "front_facing_portrait",
        "label": "Front-Facing & Symmetrical",
        "description": "Locks strict straight-on front perspective (for lookbooks, avatars, posters & symmetrical icons) while varying lighting, styling & backdrop.",
        "fixed_elements": {
            "subject": "Strict straight-on front-facing eye-level hero subject aligned cleanly along central vertical axis",
            "style": "Clean straight-on studio portrait & editorial lookbook photography, 85mm rectilinear prime, zero lens distortion",
            "color_palette": "True-to-life skin/material fidelity, balanced highlights, refined tonal harmony",
            "brand_mood": "Confident, iconic, balanced straight-on visual clarity",
        },
        "variation_axes": {
            "camera_angles": [
                "Strict straight-on 0-degree front-facing eye-level symmetrical view",
            ],
            "lighting": [
                "Symmetrical butterfly beauty key light with crisp eye catchlights",
                "Soft giant octabox frontal wrap with clean backdrop falloff",
                "Warm golden window cross-light sculpted by white bounce fill",
                "Minimalist high-key white sweep studio illumination",
                "Editorial duo-tone rim separation against deep slate studio wall",
                "Gentle overcast daylight clarity with zero harsh nose shadows",
            ],
            "compositions": [
                "Tight symmetrical head-and-shoulders central crop",
                "Balanced medium bust framing centered with generous headroom",
                "Clean full vertical symmetrical hero pose centered frame",
                "Tight frontal detail crop highlighting central symmetry and expression",
                "Editorial central frame with minimalist symmetrical border air",
                "Waist-up frontal lookbook framing centered dead-on",
            ],
            "atmospheres": [
                "Seamless matte oatmeal plaster studio cyclorama",
                "Warm walnut wood & travertine architectural backdrop",
                "Crisp cool dove-grey minimalist gallery wall",
                "Deep moody charcoal backdrop with subtle velvet texture",
                "Sun-washed linen curtain studio corner softly out of focus",
                "Muted sage plaster studio background in natural morning light",
            ],
            "enabled_axes": {
                "camera_angles": False,
                "compositions": True,
                "lighting": True,
                "atmospheres": True,
                "custom_axis": True,
            },
            "custom_axis_label": "Expression, Pose & Styling",
            "custom_axis": [
                "Serene poised expression with relaxed shoulders and subtle wardrobe texture",
                "Warm understated confident gaze with clean minimalist collar styling",
                "Editorial high-fashion neutral poise showcasing fine fabric drape",
                "Approachable natural smile resting hands symmetrically near frame edge",
                "Artistic sculptural stillness with wind-kissed natural hair silhouette",
                "Crisp modern luxury styling with subtle jewelry/material accent",
            ],
        },
    },
    {
        "id": "ecommerce_clean",
        "label": "E-Commerce Clean Plinth",
        "description": "Commercial hero angles, top-down flatlays & clean product surfaces with customizable prop styling.",
        "fixed_elements": {
            "subject": "Clean commercial hero product centered cleanly for effortless visual merchandising",
            "style": "Clean commercial catalog & studio product photography, 90mm prime lens, true-to-life material texture",
            "color_palette": "Crisp neutral limestone, pure porcelain white, subtle warm oak and soft slate shadows",
            "brand_mood": "Trustworthy, crisp, modern retail clarity",
        },
        "variation_axes": {
            "camera_angles": [
                "Straight-on catalog front elevation on clean plinth",
                "Crisp 35-degree three-quarter commercial product angle",
                "Clean 90-degree overhead flatlay arrangement",
                "Macro close-up highlighting packaging finish, seal, and embossing",
                "Slightly elevated 20-degree tabletop lifestyle perspective",
                "Clean profile silhouette showing sculptural bottle/product contour",
            ],
            "lighting": [
                "Clean diffused commercial softbox wrap eliminating glare",
                "Crisp directional morning sunbeams casting clean shadow lines",
                "Bright studio high-key sweep with soft ground contact shadow",
                "Subtle rim glow tracing translucent packaging edges",
                "Warm natural lifestyle window light with creamy soft fill",
                "Gradient studio cyclorama overhead strip light",
            ],
            "compositions": [
                "Clean central pedestal placement with 35% clean breathing margin",
                "Minimalist staggered pair layout using depth separation",
                "Rule-of-thirds flatlay balanced with crisp ingredient accent",
                "Stepped travertine riser composition anchored lower left",
                "Symmetrical podium hero shot with soft surface reflection",
                "Tight detail crop paired with subtle background brand prop",
            ],
            "atmospheres": [
                "Clean matte porcelain pedestal against warm ivory sweep",
                "Brushed cream limestone tabletop in airy daylight studio",
                "Refined frosted acrylic surface with crisp minimalist shadow",
                "Warm pale oak display counter in contemporary boutique light",
                "Cool slate stone surface with subtle water droplets",
                "Minimalist terracotta and raw travertine architectural corner",
            ],
            "enabled_axes": {
                "camera_angles": True,
                "compositions": True,
                "lighting": True,
                "atmospheres": True,
                "custom_axis": True,
            },
            "custom_axis_label": "Surface Prop & Accent",
            "custom_axis": [
                "Paired with minimal raw botanical sprig and clean stone block",
                "Set beside subtle frosted glass dish and raw ceramic tray",
                "Framed by crisp geometric paper shadow and single mineral stone",
                "Styled cleanly on folded neutral linen with zero visual clutter",
                "Resting on rippled clear water mirror plinth",
                "Minimalist pure pedestal with zero extra props for catalog clarity",
            ],
        },
    },
]

# Default Studio Settings stored in SQLite `settings`
DEFAULT_SETTINGS: Dict[str, Any] = {
    "default_model": "chrome-cdp/gemini",
    "default_target_count": 6,
    "default_batch_size": 4,
    "default_session_cap": 20,
    "default_aspect_ratio": "1:1",
    "default_metadata_language": "English",
    "default_metadata_export_mode": "csv",  # csv | none
    "default_include_prompt_policy": "auto_ai_prompts",  # auto_ai_prompts | always_off | always_on
    "prompt_csv_categories": list(DEFAULT_PROMPT_CSV_CATEGORIES),
    "default_filename_style": "picassy_slug",  # picassy_slug | studio_seq
    "default_caption_prompt": DEFAULT_CAPTION_PROMPT,
    "use_ai_caption_prompt": True,
    "metadata_provider": "auto",  # auto | gemini | openai | openai_compatible | browser_cdp | template
    "metadata_model": "gemini-3.1-flash-lite-preview",
    "metadata_api_base_url": "",
    "metadata_api_key": "",
    "metadata_vision_mode": "thumbnail_512",  # thumbnail_512 | text_only
    "picassy_categories": list(DEFAULT_PICASSY_CATEGORIES),
    "tag_mapping_enabled": True,
    "tag_mapping_max_tags": 5,
    "tag_mapping_keep_primary": True,
    "tag_mapping_ai_rerank": True,
    "cdp_slots": [dict(slot) for slot in DEFAULT_CDP_SLOTS],
    "allow_shared_job_multi_slot": True,
    "pinterest_cdp_enabled": True,
    "pinterest_cdp_port": PINTEREST_CDP_PORT,
    "pinterest_auto_curate_engine": "muse_cdp",
    "optimize_prompt_english": True,
    "default_realism_mode": "real_world",
    "natural_sensor_grain": True,
    "realism_finish_preset": "natural_matte",
    "realism_finish_strength": 1.0,
    "remove_watermark": True,
    "fresh_chat_per_turn": True,
    "max_turn_retries": 2,
    "cdp_turn_watchdog_sec": 30,
    "cdp_recycle_tab_interval": 20,
    "reference_similarity_check": True,
    "drop_ref_on_similarity_retry": False,
    "reference_mode_profiles": {},
    "export_root_dir": str(EXPORTS_DIR),
    "export_image_format": "original",   # original | png | jpg | webp
    "max_concurrency": 4,
    "dhash_warning_threshold": 6,
    "gemini_api_key": "",
    "openai_api_key": "",
    "pinterest_access_token": "",
}

SENSITIVE_SETTING_KEYS = {
    "gemini_api_key",
    "openai_api_key",
    "pinterest_access_token",
    "metadata_api_key",
}


# =============================================================================
# Browser Detection Utilities (for Chrome CDP :9222)
# =============================================================================
def _browser_candidates(kind: str = "chrome") -> List[str]:
    system = platform.system().lower()
    home = os.path.expanduser("~")
    if system == "darwin":
        apps = {
            "chrome": ["Google Chrome.app/Contents/MacOS/Google Chrome"],
            "brave": ["Brave Browser.app/Contents/MacOS/Brave Browser"],
            "edge": ["Microsoft Edge.app/Contents/MacOS/Microsoft Edge"],
        }.get(kind, [])
        return [p for rel in apps for p in (f"/Applications/{rel}", f"{home}/Applications/{rel}")]
    if system == "windows":
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        rel = {
            "chrome": [os.path.join("Google", "Chrome", "Application", "chrome.exe")],
            "brave": [os.path.join("BraveSoftware", "Brave-Browser", "Application", "brave.exe")],
            "edge": [os.path.join("Microsoft", "Edge", "Application", "msedge.exe")],
        }.get(kind, [])
        return [os.path.join(root, r) for r in rel for root in (pf, pf86, local) if root]
    names = {
        "chrome": ["google-chrome", "google-chrome-stable", "chromium-browser", "chromium"],
        "brave": ["brave-browser", "brave"],
        "edge": ["microsoft-edge", "microsoft-edge-stable"],
    }.get(kind, [])
    return [found for n in names if (found := shutil.which(n))]


def find_browser_executable(kind: str = "chrome") -> Optional[str]:
    if kind == "chrome":
        env_override = os.environ.get("CHROME_EXECUTABLE_PATH")
        if env_override and os.path.exists(env_override):
            return env_override
    for path in _browser_candidates(kind):
        if path and os.path.exists(path):
            return path
    return None


def get_chrome_executable_path() -> str:
    for kind in ("chrome", "brave", "edge"):
        path = find_browser_executable(kind)
        if path:
            return path
    return "chrome.exe" if platform.system().lower() == "windows" else "google-chrome"
