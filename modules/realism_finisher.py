from io import BytesIO
from typing import Any, Dict, Optional
import zlib
import numpy as np
from PIL import Image, ImageFilter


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


def apply_natural_realism_finish_bytes(
    raw_bytes: bytes,
    strength: float = 1.0,
    seed: Optional[int] = None,
    target_format: Optional[str] = None,
    de_mush: bool = False,
) -> bytes:
    """
    Structure 1 Optical Sensor Micro-Grain & Anti-Plastic Tone Roll-off Finisher (~35ms pure PIL + NumPy):
    1. Optionally applies halo-free luminance micro-sharpening (`de_mush=True`) for soft lossy WEBP sources.
    2. Gently rolls off harsh clipped digital highlights (>212 luma) and tames synthetic neon oversaturation.
    3. Injects subtle (~1.2% amplitude) luminance-weighted organic sensor/paper micro-grain concentrated in
       smooth midtones (preserving crisp black tattoo/charcoal linework and clean white margins).
    4. Encodes directly in one pass into `target_format` (or preserves `orig_format` when omitted).
    """
    if not raw_bytes or len(raw_bytes) < 512:
        return raw_bytes

    amt = max(0.15, min(2.5, float(strength)))
    with Image.open(BytesIO(raw_bytes)) as im:
        orig_format = (im.format or "PNG").upper()
        exif_bytes = im.info.get("exif")
        has_alpha = im.mode in ("RGBA", "LA") or ("transparency" in im.info)
        work_im = im.convert("RGBA") if has_alpha else im.convert("RGB")
        arr = np.array(work_im, dtype=np.uint8)

    h, w = arr.shape[:2]
    if h < 32 or w < 32:
        return raw_bytes

    rgb = arr[:, :, :3].astype(np.float32)

    # 0. Gentle halo-free luminance de-mush for heavily compressed WEBP sources (e.g. Muse)
    if de_mush:
        luma_2d = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
        luma_im = Image.fromarray(np.clip(np.round(luma_2d), 0.0, 255.0).astype(np.uint8), mode="L")
        blur_2d = np.array(luma_im.filter(ImageFilter.GaussianBlur(radius=1.1)), dtype=np.float32)
        detail = luma_2d - blur_2d
        soft_gate = np.clip((np.abs(detail) - 2.8) / 2.6, 0.0, 1.0)
        hi_damp = np.clip((215.0 - luma_2d) / 55.0, 0.25, 1.0)
        boost = np.clip(detail * soft_gate * hi_damp * 0.30, -12.0, 12.0)[:, :, None]
        rgb = np.clip(rgb + boost, 0.0, 255.0)

    # 1. Compute luminance Y in [0..255]
    luma = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2])[:, :, None]

    # 2. Gentle highlight knee compression above Y=196 to eliminate waxy specular skin sheen
    hi_excess = np.maximum(0.0, rgb - 196.0)
    rgb = rgb - hi_excess * min(0.24, 0.11 * amt)

    # 3. Subtle anti-neon saturation roll-off on hyper-saturated synthetic pixels
    chroma = (np.max(rgb, axis=2, keepdims=True) - np.min(rgb, axis=2, keepdims=True))
    over_sat = np.clip((chroma - 132.0) / 123.0, 0.0, 1.0)
    rgb = rgb + (luma - rgb) * (min(0.18, 0.055 * amt) * over_sat)

    # 4. Midtone-weighted organic luminance micro-grain (peaks in waxy smooth midtones, 0 at pure black/white)
    y_norm = np.clip(luma / 255.0, 0.0, 1.0)
    midtone_weight = np.power(np.clip(4.0 * y_norm * (1.0 - y_norm), 0.0, 1.0), 0.85)

    eff_seed = (
        int(seed)
        if seed is not None
        else int(zlib.adler32(raw_bytes[:4096]) ^ (w * 131 + h * 17))
    )
    rng = np.random.default_rng(eff_seed)
    sigma = 3.4 * amt
    mono_grain = rng.normal(0.0, sigma, size=(h, w, 1)).astype(np.float32)
    chroma_grain = rng.normal(0.0, sigma * 0.22, size=(h, w, 3)).astype(np.float32)
    grain = (mono_grain * 0.88 + chroma_grain * 0.12) * midtone_weight

    finished_rgb = np.clip(np.round(rgb + grain), 0.0, 255.0).astype(np.uint8)
    if has_alpha:
        out_arr = arr.copy()
        out_arr[:, :, :3] = finished_rgb
        out_im = Image.fromarray(out_arr, mode="RGBA")
    else:
        out_im = Image.fromarray(finished_rgb, mode="RGB")

    norm_target = (target_format or "").strip().upper()
    if norm_target in ("", "ORIGINAL"):
        eff_format = orig_format
    elif norm_target in ("JPG", "JPEG"):
        eff_format = "JPEG"
    else:
        eff_format = norm_target

    return _encode_pil_image(out_im, target_format=eff_format, exif_bytes=exif_bytes)
