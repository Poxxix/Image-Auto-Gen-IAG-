from io import BytesIO
from typing import Any, Dict, List, Optional, Set
import zlib
import numpy as np
from PIL import Image, ImageFilter

REALISM_FINISH_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "natural_matte",
        "label": "Natural Matte",
        "description": "Khử bóng da YCbCr cân bằng + hạt phim 2 tầng hữu cơ + nén highlight nhẹ.",
        "skin_matte": 0.55,
        "skin_desat": 0.06,
        "grain_sigma": 3.2,
        "coarse_ratio": 0.65,
        "black_lift": 5.0,
        "hi_knee": 198.0,
        "hi_roll": 0.11,
        "vignette": 0.06,
        "edge_ca": 0.45,
        "halation": 0.0,
        "de_mush_mult": 0.28,
    },
    {
        "id": "editorial_matte_strong",
        "label": "Editorial Matte Strong",
        "description": "Trị mạnh da bóng dầu/sáp nhựa + hạt phim đậm hơn + lifted blacks nhẹ.",
        "skin_matte": 0.82,
        "skin_desat": 0.09,
        "grain_sigma": 4.0,
        "coarse_ratio": 0.68,
        "black_lift": 8.0,
        "hi_knee": 188.0,
        "hi_roll": 0.14,
        "vignette": 0.08,
        "edge_ca": 0.50,
        "halation": 0.0,
        "de_mush_mult": 0.22,
    },
    {
        "id": "film_35mm_candid",
        "label": "Film 35mm Candid",
        "description": "Chất phim 35mm thật: hạt cụm hữu cơ rõ, lifted blacks, halation & CA rìa nhẹ.",
        "skin_matte": 0.60,
        "skin_desat": 0.05,
        "grain_sigma": 4.8,
        "coarse_ratio": 0.72,
        "black_lift": 10.5,
        "hi_knee": 192.0,
        "hi_roll": 0.14,
        "vignette": 0.10,
        "edge_ca": 0.65,
        "halation": 0.12,
        "de_mush_mult": 0.20,
    },
    {
        "id": "clean_studio",
        "label": "Clean Studio",
        "description": "Khử bóng da nhẹ, hạt cực mảnh, giữ nền trắng sạch cho lookbook / headshot.",
        "skin_matte": 0.38,
        "skin_desat": 0.04,
        "grain_sigma": 1.9,
        "coarse_ratio": 0.55,
        "black_lift": 2.0,
        "hi_knee": 208.0,
        "hi_roll": 0.08,
        "vignette": 0.02,
        "edge_ca": 0.0,
        "halation": 0.0,
        "de_mush_mult": 0.32,
    },
    {
        "id": "off",
        "label": "Off",
        "description": "Không áp filter quang học (giữ nguyên pixel gốc).",
        "skin_matte": 0.0,
        "skin_desat": 0.0,
        "grain_sigma": 0.0,
        "coarse_ratio": 0.0,
        "black_lift": 0.0,
        "hi_knee": 255.0,
        "hi_roll": 0.0,
        "vignette": 0.0,
        "edge_ca": 0.0,
        "halation": 0.0,
        "de_mush_mult": 0.0,
    },
]

_PRESET_MAP: Dict[str, Dict[str, Any]] = {p["id"]: p for p in REALISM_FINISH_PRESETS}
VALID_REALISM_FINISH_PRESETS: Set[str] = set(_PRESET_MAP.keys())


def normalize_realism_finish_preset(raw: Any, default: str = "natural_matte") -> str:
    val = str(raw or "").strip().lower()
    if val in _PRESET_MAP:
        return val
    return default if default in _PRESET_MAP else "natural_matte"


def _encode_pil_image(
    rgba_or_rgb: Image.Image,
    target_format: str,
    exif_bytes: Optional[bytes] = None,
) -> bytes:
    out_buf = BytesIO()
    fmt = (target_format or "WEBP").strip().upper()
    if fmt in ("JPG", "JPEG"):
        rgb = rgba_or_rgb.convert("RGB")
        save_kw: Dict[str, Any] = {
            "format": "JPEG",
            "quality": 95,
            "subsampling": 0,
            "optimize": True,
        }
        if exif_bytes:
            save_kw["exif"] = exif_bytes
        try:
            rgb.save(out_buf, **save_kw)
        except (ValueError, OSError):
            out_buf = BytesIO()
            save_kw.pop("exif", None)
            rgb.save(out_buf, **save_kw)
    elif fmt == "PNG":
        rgba_or_rgb.save(out_buf, format="PNG")
    else:
        im_out = rgba_or_rgb if rgba_or_rgb.mode in ("RGB", "RGBA") else rgba_or_rgb.convert("RGB")
        save_kw_webp: Dict[str, Any] = {"format": "WEBP", "quality": 95}
        if exif_bytes:
            save_kw_webp["exif"] = exif_bytes
        try:
            im_out.save(out_buf, **save_kw_webp)
        except (ValueError, OSError):
            out_buf = BytesIO()
            save_kw_webp.pop("exif", None)
            im_out.save(out_buf, **save_kw_webp)
    return out_buf.getvalue()


def _smooth_band(x: np.ndarray, lo: float, hi: float, ramp: float = 8.0) -> np.ndarray:
    up = np.clip((x - (lo - ramp)) / ramp, 0.0, 1.0)
    down = np.clip(((hi + ramp) - x) / ramp, 0.0, 1.0)
    return up * down


def _compute_soft_skin_mask(rgb: np.ndarray) -> np.ndarray:
    """
    Fast BT.601 YCbCr soft skin-tone mask with 1/4-res Gaussian feathering so
    forehead/nose/cheek specular matte suppression has zero hard edge seams.
    """
    h, w = rgb.shape[:2]
    r = rgb[:, :, 0]
    g = rgb[:, :, 1]
    b = rgb[:, :, 2]

    cb = 128.0 - 0.168736 * r - 0.331264 * g + 0.5 * b
    cr = 128.0 + 0.5 * r - 0.418688 * g - 0.081312 * b

    cb_w = _smooth_band(cb, 82.0, 126.0, ramp=9.0)
    cr_w = _smooth_band(cr, 133.0, 173.0, ramp=9.0)
    # Warm skin guard: R > G and R > B softly ramped so neutral whites/greys stay 0.0
    rg_w = np.clip((r - g) / 14.0, 0.0, 1.0)
    rb_w = np.clip((r - b) / 18.0, 0.0, 1.0)
    raw_mask = cb_w * cr_w * rg_w * rb_w

    mw = max(16, w // 4)
    mh = max(16, h // 4)
    m_u8 = np.clip(np.round(raw_mask * 255.0), 0.0, 255.0).astype(np.uint8)
    m_im = Image.fromarray(m_u8, mode="L")
    m_small = m_im.resize((mw, mh), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius=3))
    m_blur = m_small.resize((w, h), Image.Resampling.BILINEAR)
    return np.array(m_blur, dtype=np.float32) / 255.0


def _apply_skin_matte_suppression(
    rgb: np.ndarray,
    luma: np.ndarray,
    skin_mask_3d: np.ndarray,
    skin_matte: float,
    skin_desat: float,
    amt: float,
) -> np.ndarray:
    if skin_matte <= 0.0 and skin_desat <= 0.0:
        return rgb
    # Target lit/shiny skin highlights (Y > 148) while keeping deep shadows & non-skin intact
    spec_w = np.clip((luma - 148.0) / 68.0, 0.0, 1.0) * skin_mask_3d
    if skin_matte > 0.0:
        roll_strength = min(0.34, 0.19 * skin_matte * amt)
        rgb = rgb - np.maximum(0.0, rgb - 148.0) * (roll_strength * spec_w)
    if skin_desat > 0.0:
        desat_strength = min(0.18, skin_desat * amt)
        rgb = rgb + (luma - rgb) * (desat_strength * spec_w)
    return np.clip(rgb, 0.0, 255.0)


def _apply_filmic_tone_and_optics(
    rgb: np.ndarray,
    luma: np.ndarray,
    cfg: Dict[str, Any],
    amt: float,
) -> np.ndarray:
    h, w = rgb.shape[:2]

    # 1. Subtle lifted matte blacks (breaks harsh synthetic CGI black crush)
    black_lift = min(16.0, float(cfg.get("black_lift") or 0.0) * amt)
    if black_lift > 0.05:
        rgb = black_lift + rgb * ((255.0 - black_lift) / 255.0)

    # 2. Gentle highlight shoulder compression
    hi_knee = float(cfg.get("hi_knee") or 200.0)
    hi_roll = min(0.28, float(cfg.get("hi_roll") or 0.10) * amt)
    if hi_roll > 0.0 and hi_knee < 254.0:
        hi_excess = np.maximum(0.0, rgb - hi_knee)
        rgb = rgb - hi_excess * hi_roll

    # 3. Subtle anti-neon saturation roll-off on hyper-saturated synthetic pixels
    chroma = np.max(rgb, axis=2, keepdims=True) - np.min(rgb, axis=2, keepdims=True)
    over_sat = np.clip((chroma - 132.0) / 123.0, 0.0, 1.0)
    rgb = rgb + (luma - rgb) * (min(0.18, 0.055 * amt) * over_sat)

    # 4. Optional soft warm halation around extreme light sources (film_35mm_candid)
    halation = float(cfg.get("halation") or 0.0)
    if halation > 0.0:
        bright_2d = np.clip((luma[:, :, 0] - 226.0) / 29.0, 0.0, 1.0)
        bw = max(16, w // 6)
        bh = max(16, h // 6)
        b_im = Image.fromarray(np.round(bright_2d * 255.0).astype(np.uint8), mode="L")
        b_glow = b_im.resize((bw, bh), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius=4))
        glow_2d = (np.array(b_glow.resize((w, h), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0)[:, :, None]
        tint = np.array([[[1.0, 0.45, 0.16]]], dtype=np.float32)
        rgb = rgb + glow_2d * tint * (255.0 * min(0.12, halation * 0.22 * amt))

    vignette = float(cfg.get("vignette") or 0.0)
    edge_ca = float(cfg.get("edge_ca") or 0.0)
    if vignette > 0.0 or edge_ca > 0.0:
        yy = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
        xx = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
        r_norm = np.sqrt(xx * xx + yy * yy)

        # 5. Micro radial edge CA strictly in outer 28% (center 72% stays razor-sharp)
        if edge_ca > 0.0:
            ca_mask = (np.clip((r_norm - 0.72) / 0.28, 0.0, 1.0) ** 2) * min(0.65, edge_ca * 0.7 * amt)
            r_shift = np.roll(rgb[:, :, 0], shift=1, axis=1)
            b_shift = np.roll(rgb[:, :, 2], shift=-1, axis=1)
            r_shift[:, 0] = rgb[:, 0, 0]
            b_shift[:, -1] = rgb[:, -1, 2]
            rgb[:, :, 0] = rgb[:, :, 0] * (1.0 - ca_mask) + r_shift * ca_mask
            rgb[:, :, 2] = rgb[:, :, 2] * (1.0 - ca_mask) + b_shift * ca_mask

        # 6. Gentle natural corner vignette
        if vignette > 0.0:
            vig_mask = (np.clip((r_norm - 0.55) / 0.65, 0.0, 1.0) ** 2) * min(0.16, vignette * amt)
            rgb = rgb * (1.0 - vig_mask[:, :, None])

    return np.clip(rgb, 0.0, 255.0)


def _generate_multiscale_grain(
    h: int,
    w: int,
    sigma: float,
    coarse_ratio: float,
    rng: np.random.Generator,
) -> np.ndarray:
    """
    2-scale organic film/sensor grain:
    - Blends ~65-72% half-res upscaled organic clusters (~2px) with fine 1x1 micro-grain
      plus subtle low-amplitude half-res chroma texture.
    """
    cr = max(0.0, min(1.0, float(coarse_ratio)))
    ch = max(16, h // 2)
    cw = max(16, w // 2)

    coarse_raw = rng.normal(0.0, sigma, size=(ch, cw)).astype(np.float32)
    c_u8 = np.clip(np.round(coarse_raw * 6.0 + 128.0), 0.0, 255.0).astype(np.uint8)
    coarse_up = (
        np.array(Image.fromarray(c_u8, mode="L").resize((w, h), Image.Resampling.BILINEAR), dtype=np.float32)
        - 128.0
    ) / 6.0

    fine = rng.normal(0.0, sigma, size=(h, w)).astype(np.float32)
    mono = (coarse_up * cr + fine * (1.0 - cr))[:, :, None]

    # Subtle half-res chroma grain
    chr_small = rng.normal(0.0, sigma * 0.22, size=(ch, cw, 3)).astype(np.float32)
    chr_u8 = np.clip(np.round(chr_small * 6.0 + 128.0), 0.0, 255.0).astype(np.uint8)
    chr_up = (
        np.array(Image.fromarray(chr_u8, mode="RGB").resize((w, h), Image.Resampling.BILINEAR), dtype=np.float32)
        - 128.0
    ) / 6.0

    return mono * 0.88 + chr_up * 0.12


def apply_natural_realism_finish_bytes(
    raw_bytes: bytes,
    strength: float = 1.0,
    seed: Optional[int] = None,
    target_format: Optional[str] = None,
    de_mush: bool = False,
    preset: str = "natural_matte",
) -> bytes:
    """
    5-Preset Anti-AI Optical Realism Engine (~60-100ms pure PIL + NumPy on 1280x1920):
    1. Skin-aware YCbCr matte specular suppressor (removes waxy forehead/cheek glare while
       preserving white backgrounds, fabrics, and eye sharpness).
    2. Optional halo-free luminance de-mush (`de_mush=True`) attenuated on skin & highlights.
    3. Filmic tone curve (subtle lifted blacks + highlight shoulder + anti-neon roll-off).
    4. Subtle lens optics (gentle vignette, outer-edge micro CA, optional 35mm halation).
    5. 2-scale organic film/sensor grain weighted to midtones & lit skin.
    """
    if not raw_bytes or len(raw_bytes) < 512:
        return raw_bytes

    eff_preset = normalize_realism_finish_preset(preset, default="natural_matte")
    cfg = _PRESET_MAP[eff_preset]

    with Image.open(BytesIO(raw_bytes)) as im:
        orig_format = (im.format or "PNG").upper()
        exif_bytes = im.info.get("exif")
        has_alpha = im.mode in ("RGBA", "LA") or ("transparency" in im.info)
        work_im = im.convert("RGBA") if has_alpha else im.convert("RGB")
        arr = np.array(work_im, dtype=np.uint8)

    norm_target = (target_format or "").strip().upper()
    if norm_target in ("", "ORIGINAL"):
        eff_format = orig_format
    elif norm_target in ("JPG", "JPEG"):
        eff_format = "JPEG"
    else:
        eff_format = norm_target

    if eff_preset == "off":
        if eff_format == orig_format:
            return raw_bytes
        return _encode_pil_image(work_im, target_format=eff_format, exif_bytes=exif_bytes)

    h, w = arr.shape[:2]
    if h < 32 or w < 32:
        return raw_bytes

    amt = max(0.2, min(2.0, float(strength)))
    rgb = arr[:, :, :3].astype(np.float32)

    # 0. Soft YCbCr skin mask for selective matte specular control & de-mush attenuation
    skin_mask_2d = _compute_soft_skin_mask(rgb)
    skin_mask_3d = skin_mask_2d[:, :, None]

    # 1. Gentle halo-free luminance de-mush for compressed WEBP sources (suppressed on skin & highlights!)
    de_mush_mult = float(cfg.get("de_mush_mult") or 0.0)
    if de_mush and de_mush_mult > 0.0:
        luma_2d = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
        luma_im = Image.fromarray(np.clip(np.round(luma_2d), 0.0, 255.0).astype(np.uint8), mode="L")
        blur_2d = np.array(luma_im.filter(ImageFilter.GaussianBlur(radius=1.1)), dtype=np.float32)
        detail = luma_2d - blur_2d
        soft_gate = np.clip((np.abs(detail) - 2.8) / 2.6, 0.0, 1.0)
        hi_damp = np.clip((215.0 - luma_2d) / 55.0, 0.25, 1.0)
        skin_damp = 1.0 - 0.85 * skin_mask_2d
        boost = np.clip(detail * soft_gate * hi_damp * skin_damp * de_mush_mult, -11.0, 11.0)[:, :, None]
        rgb = np.clip(rgb + boost, 0.0, 255.0)

    # 2. Compute luminance & suppress shiny specular skin glare selectively
    luma = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2])[:, :, None]
    rgb = _apply_skin_matte_suppression(
        rgb,
        luma,
        skin_mask_3d,
        skin_matte=float(cfg.get("skin_matte") or 0.0),
        skin_desat=float(cfg.get("skin_desat") or 0.0),
        amt=amt,
    )

    # 3. Recompute luminance, apply filmic tone curve & subtle lens optics
    luma = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2])[:, :, None]
    rgb = _apply_filmic_tone_and_optics(rgb, luma, cfg, amt)

    # 4. 2-scale organic film/sensor grain concentrated in midtones & skin
    sigma = float(cfg.get("grain_sigma") or 0.0) * amt
    if sigma > 0.05:
        y_norm = np.clip(luma / 255.0, 0.0, 1.0)
        midtone_weight = np.power(np.clip(4.0 * y_norm * (1.0 - y_norm), 0.0, 1.0), 0.82)
        skin_boost = 1.0 + 0.35 * skin_mask_3d
        eff_seed = (
            int(seed)
            if seed is not None
            else int(zlib.adler32(raw_bytes[:4096]) ^ (w * 131 + h * 17))
        )
        rng = np.random.default_rng(eff_seed)
        grain = _generate_multiscale_grain(
            h, w, sigma=sigma, coarse_ratio=float(cfg.get("coarse_ratio") or 0.65), rng=rng
        ) * midtone_weight * skin_boost
        rgb = rgb + grain

    finished_rgb = np.clip(np.round(rgb), 0.0, 255.0).astype(np.uint8)
    if has_alpha:
        out_arr = arr.copy()
        out_arr[:, :, :3] = finished_rgb
        out_im = Image.fromarray(out_arr, mode="RGBA")
    else:
        out_im = Image.fromarray(finished_rgb, mode="RGB")

    return _encode_pil_image(out_im, target_format=eff_format, exif_bytes=exif_bytes)
