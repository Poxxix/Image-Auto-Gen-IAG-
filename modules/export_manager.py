from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import csv
from datetime import datetime
from io import BytesIO, StringIO
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional
import zipfile
from PIL import Image

from config import (
    EXPORTS_DIR,
    format_picassy_keyword,
    format_picassy_keyword_prose,
    format_picassy_sentence_case,
    get_recommended_realism_mode_for_category,
    normalize_export_image_format,
    normalize_filename_style,
    normalize_metadata_export_mode,
    normalize_realism_mode,
    resolve_default_include_prompt_csv,
)
from database.db_manager import db, slugify_theme
from modules.app_logging import logger
from modules.realism_finisher import (
    apply_natural_realism_finish_bytes,
    normalize_realism_finish_preset,
)
from modules.reference_sources.image_utils import inspect_image_bytes

CSV_FILENAME = "pin-import.csv"
CSV_HEADERS: List[str] = [
    "File name",
    "title",
    "description",
    "alt_text",
    "categories",
    "tags",
    "Peak of Picassy",
    "prompt",
]
CSV_HEADERS_NO_PROMPT: List[str] = CSV_HEADERS[:-1]


def should_job_include_prompt_csv(job: Dict[str, Any]) -> bool:
    if "include_prompt_csv" in job and job["include_prompt_csv"] is not None:
        return bool(job["include_prompt_csv"])
    try:
        cur_s = db.get_settings(include_secrets=False)
    except Exception:
        cur_s = {}
    return resolve_default_include_prompt_csv(
        job.get("category"),
        policy=cur_s.get("default_include_prompt_policy"),
        prompt_csv_categories=cur_s.get("prompt_csv_categories"),
    )

_MANIFEST_LOCK = threading.Lock()
_MANIFEST_LAST_WRITE: Dict[int, float] = {}
_JOB_SYNC_LOCKS: Dict[int, threading.RLock] = {}


def _get_job_sync_lock(job_id: int) -> threading.RLock:
    with _MANIFEST_LOCK:
        lock = _JOB_SYNC_LOCKS.get(job_id)
        if lock is None:
            lock = threading.RLock()
            _JOB_SYNC_LOCKS[job_id] = lock
        return lock


def build_generation_file_prefix(job: Dict[str, Any], index_num: int) -> str:
    """
    Returns file basename prefix for an image turn:
    - `picassy_slug` (default): `<keyword-slug>-<1,2,3...>` e.g. `beautiful-image-1`
    - `studio_seq` (legacy): `<001>_<theme-slug>` e.g. `001_cafe-mua-thu`
    """
    idx = int(index_num)
    style = normalize_filename_style(job.get("filename_style"), default="picassy_slug")
    if style == "studio_seq":
        return f"{idx:03d}_{job['slug']}"
    raw_kw = (job.get("primary_tag") or job.get("theme") or job.get("slug") or "image").strip()
    kw_slug = slugify_theme(raw_kw, max_len=72)
    return f"{kw_slug}-{idx}"


def _safe_mkdir(directory: Path) -> None:
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, PermissionError, OSError):
        pass


def _safe_replace(src: Path, dst: Path, retries: int = 6) -> None:
    """
    Cross-platform atomic file replace with short backoff retries for transient
    Windows Defender / Explorer / HTTP FileResponse read locks (`WinError 5` / `WinError 32`).
    """
    last_exc: Optional[Exception] = None
    for attempt in range(max(1, retries)):
        try:
            os.replace(src, dst)
            return
        except (PermissionError, OSError) as exc:
            last_exc = exc
            if attempt >= retries - 1:
                break
            time.sleep(0.06 * (attempt + 1))
    if last_exc is not None:
        raise last_exc


def _ensure_writable_export_dir(job: Dict[str, Any]) -> Path:
    """
    Ensures `job['export_dir']` exists and is writable. If a copied database points to an
    unwritable folder from another machine (e.g. `/Users/other/Downloads/...`), falls back to
    `EXPORTS_DIR/<folder_name>` and persists the repaired path in SQLite.
    """
    raw_export = str(job.get("export_dir") or "").strip()
    candidate = Path(raw_export) if raw_export else (EXPORTS_DIR / str(job.get("slug") or f"set-{job.get('id', 'export')}"))
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=str(candidate), prefix=".probe_", delete=True):
            pass
        return candidate
    except (PermissionError, OSError) as orig_exc:
        fallback_name = candidate.name or str(job.get("slug") or f"set-{job.get('id', 'export')}")
        fallback_dir = EXPORTS_DIR / fallback_name
        fallback_dir.mkdir(parents=True, exist_ok=True)
        logger.warning(
            "Export dir '%s' is not writable on this machine (%s); falling back to '%s'.",
            candidate,
            orig_exc,
            fallback_dir,
        )
        job["export_dir"] = str(fallback_dir)
        job_id = job.get("id")
        if job_id:
            try:
                db.update_job(int(job_id), export_dir=str(fallback_dir))
                db.log_activity(
                    f"Export folder '{candidate}' was not writable on this machine — switched to '{fallback_dir}'.",
                    level="WARN",
                    stage="EXPORT",
                    job_id=int(job_id),
                )
            except Exception:
                pass
        return fallback_dir


def _atomic_write_bytes(dest_path: Path, data: bytes, sync_disk: bool = False) -> None:
    _safe_mkdir(dest_path.parent)
    tmp_path = dest_path.parent / f".{dest_path.name}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_path, "wb") as f:
            f.write(data)
            f.flush()
            if sync_disk:
                os.fsync(f.fileno())
        _safe_replace(tmp_path, dest_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def _atomic_write_text(dest_path: Path, text: str) -> None:
    # Pure UTF-8 without BOM so bulk importers parse header `File name` cleanly
    _atomic_write_bytes(dest_path, text.encode("utf-8"))


def _sanitize_single_line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _clean_slug_tokens_in_copy(text: str, raw_theme: str, replacement: str) -> str:
    s = re.sub(r"(?:^|\s)#[^\s#]+", " ", str(text or ""))
    s = _sanitize_single_line(s)
    if not s or not replacement:
        return s
    if raw_theme and ("-" in raw_theme or "_" in raw_theme) and raw_theme.lower() != replacement.lower():
        s = re.sub(re.escape(raw_theme), replacement, s, flags=re.IGNORECASE)
    return s


def save_generated_image_atomically(
    job: Dict[str, Any],
    index_num: int,
    raw_bytes: bytes,
    preferred_format: str = "original",
    precomputed_info: Optional[Dict[str, Any]] = None,
    apply_realism_finish: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Saves a generated image atomically inside `job['export_dir']` using the active filename style
    (`picassy_slug` -> `<keyword-slug>-<1,2,3...>.<ext>` or `studio_seq` -> `<001>_<slug>.<ext>`).
    When `realism_mode == 'real_world'` and `natural_sensor_grain` is enabled in Settings,
    applies subtle optical micro-grain & highlight roll-off to break waxy AI smoothness.
    """
    export_dir = _ensure_writable_export_dir(job)
    slug = job["slug"]
    idx = int(index_num)
    prefix = build_generation_file_prefix(job, idx)

    should_finish = apply_realism_finish
    eff_preset = "natural_matte"
    eff_strength = 1.0
    try:
        cur_settings = db.get_settings(include_secrets=False)
        eff_preset = str(cur_settings.get("realism_finish_preset") or "natural_matte").strip().lower()
        raw_st = cur_settings.get("realism_finish_strength")
        if raw_st is not None:
            eff_strength = max(0.25, min(1.8, float(raw_st)))
    except Exception:
        cur_settings = {}

    if should_finish is None:
        eff_rm = normalize_realism_mode(
            job.get("realism_mode"),
            default=get_recommended_realism_mode_for_category(
                job.get("category"), theme=job.get("theme")
            ),
        )
        grain_enabled = bool(cur_settings.get("natural_sensor_grain", True))
        should_finish = grain_enabled and (eff_rm == "real_world") and (eff_preset != "off")

    target_fmt = normalize_export_image_format(preferred_format)
    is_muse_source = "muse" in str(job.get("model") or "").lower()
    working_bytes = raw_bytes
    working_info = precomputed_info
    already_encoded_target = False
    if should_finish and eff_preset != "off":
        try:
            working_bytes = apply_natural_realism_finish_bytes(
                raw_bytes,
                strength=eff_strength,
                seed=int(job.get("id") or 1) * 997 + idx,
                target_format=(None if target_fmt in ("original", "") else target_fmt),
                de_mush=is_muse_source,
                preset=eff_preset,
            )
            working_info = None
            already_encoded_target = True
        except Exception:
            working_bytes = raw_bytes

    orig_info = (
        working_info
        if working_info
        and working_info.get("width")
        and working_info.get("ext")
        and working_info.get("md5")
        else inspect_image_bytes(working_bytes)
    )

    if already_encoded_target or target_fmt in ("original", "", orig_info["ext"]):
        final_bytes = working_bytes
        ext = orig_info["ext"]
        final_info = orig_info
    else:
        with Image.open(BytesIO(working_bytes)) as im:
            exif_bytes = im.info.get("exif")
            out_buf = BytesIO()
            if target_fmt == "jpg":
                ext = "jpg"
                rgb = im.convert("RGB")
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
            elif target_fmt == "webp":
                ext = "webp"
                webp_im = im
                if im.mode == "P":
                    webp_im = im.convert("RGBA" if "transparency" in im.info else "RGB")
                elif im.mode not in ("RGB", "RGBA"):
                    webp_im = im.convert("RGB")
                save_kw_webp: Dict[str, Any] = {"format": "WEBP", "quality": 95}
                if exif_bytes:
                    save_kw_webp["exif"] = exif_bytes
                try:
                    webp_im.save(out_buf, **save_kw_webp)
                except (ValueError, OSError):
                    out_buf = BytesIO()
                    save_kw_webp.pop("exif", None)
                    webp_im.save(out_buf, **save_kw_webp)
            else:
                ext = "png"
                png_im = im
                if im.mode not in ("RGB", "RGBA", "L", "LA", "P"):
                    png_im = im.convert("RGBA")
                png_im.save(out_buf, format="PNG")
            final_bytes = out_buf.getvalue()
        final_info = inspect_image_bytes(final_bytes)

    image_file = f"{prefix}.{ext}"
    image_path = export_dir / image_file

    legacy_prefix = f"{idx:03d}_{slug}"
    for cand_prefix in {prefix, legacy_prefix}:
        for old_ext in ("png", "jpg", "jpeg", "webp"):
            candidate_old = export_dir / f"{cand_prefix}.{old_ext}"
            if candidate_old != image_path and candidate_old.exists():
                try:
                    candidate_old.unlink()
                except Exception:
                    pass

    _atomic_write_bytes(image_path, final_bytes, sync_disk=True)

    return {
        "image_file": image_file,
        "image_path": str(image_path),
        "sidecar_file": "",
        "caption_file": "",
        "mime_type": final_info["mime_type"],
        "width": final_info["width"],
        "height": final_info["height"],
        "file_size": final_info["file_size"],
        "md5": final_info["md5"],
        "dhash": final_info["dhash"],
    }


def _generation_has_saved_image(export_dir: Path, gen: Dict[str, Any]) -> bool:
    img_file = str(gen.get("image_file") or "").strip()
    if not img_file:
        return False
    img_path_str = str(gen.get("image_path") or "").strip()
    if img_path_str and Path(img_path_str).exists():
        return True
    return (export_dir / img_file).exists()


def build_generation_csv_row(
    job: Dict[str, Any],
    generation: Dict[str, Any],
    include_prompt: Optional[bool] = None,
) -> List[str]:
    """
    Builds a single Picassy CSV row:
    - When `include_prompt` is True (`AI Prompts` or toggled ON): 8 columns ending with `prompt`
    - When `include_prompt` is False (default for non-AI-Prompts categories): 7 columns (`prompt` column omitted completely)
    """
    raw_theme = str(job.get("theme") or "").strip()
    raw_tag_src = str(job.get("primary_tag") or raw_theme or generation.get("image_file") or "").strip()
    clean_tag = format_picassy_keyword(raw_tag_src) or raw_tag_src
    prose_tag = format_picassy_keyword_prose(raw_tag_src) or clean_tag.lower()

    image_file = _sanitize_single_line(generation.get("image_file"))
    raw_title = _clean_slug_tokens_in_copy(generation.get("title") or "", raw_theme, clean_tag)
    if not raw_title:
        raw_title = clean_tag[:60]
    elif clean_tag and not raw_title.lower().startswith(clean_tag.lower()):
        tail = re.sub(re.escape(clean_tag), "", raw_title, flags=re.IGNORECASE).strip(" :-–—|.,")
        raw_title = f"{clean_tag} {tail}".strip()[:60] if tail else clean_tag[:60]
    else:
        # Ensure exact Title-Case prefix on title
        raw_title = f"{clean_tag}{raw_title[len(clean_tag):]}"[:60].strip()

    desc = format_picassy_sentence_case(
        _clean_slug_tokens_in_copy(generation.get("description") or "", raw_theme, prose_tag)[:160].strip()
    )
    alt_text = format_picassy_sentence_case(
        _clean_slug_tokens_in_copy(generation.get("alt_text") or "", raw_theme, prose_tag)[:125].strip()
    )
    category = _sanitize_single_line(job.get("category"))
    row_tags = _sanitize_single_line(generation.get("tags")) or clean_tag
    peak_flag = "TRUE" if bool(generation.get("is_peak")) else "FALSE"

    inc = should_job_include_prompt_csv(job) if include_prompt is None else bool(include_prompt)
    row = [
        image_file,
        raw_title,
        desc,
        alt_text,
        category,
        row_tags,
        peak_flag,
    ]
    if inc:
        row.append(_sanitize_single_line(generation.get("prompt_final")))
    return row


def format_job_csv_text(job: Dict[str, Any]) -> str:
    """
    Serializes all saved images in `job` into RFC-4180 CSV (`UTF-8` no BOM, `\r\n` CRLF):
    8 columns when `include_prompt_csv` is enabled, or 7 columns (`prompt` dropped completely) when disabled.
    """
    export_dir = Path(job["export_dir"])
    inc = should_job_include_prompt_csv(job)
    buf = StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    writer.writerow(CSV_HEADERS if inc else CSV_HEADERS_NO_PROMPT)
    for gen in job.get("generations") or []:
        if _generation_has_saved_image(export_dir, gen):
            writer.writerow(build_generation_csv_row(job, gen, include_prompt=inc))
    return buf.getvalue()


def _prune_legacy_sidecars(export_dir: Path, remove_csv: bool = False) -> None:
    if not export_dir.exists():
        return
    drop_exts = {".json", ".txt"}
    if remove_csv:
        drop_exts.add(".csv")
    for child in export_dir.iterdir():
        if child.is_file() and child.suffix.lower() in drop_exts:
            try:
                child.unlink()
            except Exception:
                pass


def sync_job_manifest(
    job_id: int,
    job: Optional[Dict[str, Any]] = None,
    rewrite_all_sidecars: bool = True,
) -> Optional[Path]:
    """
    Synchronizes the export directory on disk according to `job['metadata_export_mode']` (`csv` | `none`):
    - `csv`: cleans any legacy `.json`/`.txt` files and atomically writes `pin-import.csv`
    - `none`: cleans `.json`/`.txt`/`.csv` files so the folder contains pure images only
    """
    del rewrite_all_sidecars
    with _get_job_sync_lock(job_id):
        job_data = job or db.get_job(job_id)
        if not job_data:
            return None

        export_dir = Path(job_data["export_dir"])
        _safe_mkdir(export_dir)
        export_mode = normalize_metadata_export_mode(
            job_data.get("metadata_export_mode"), default="csv"
        )
        csv_path = export_dir / CSV_FILENAME

        try:
            if export_mode == "none":
                _prune_legacy_sidecars(export_dir, remove_csv=True)
                return None

            _prune_legacy_sidecars(export_dir, remove_csv=False)
            csv_text = format_job_csv_text(job_data)
            _atomic_write_text(csv_path, csv_text)
            return csv_path
        except (PermissionError, OSError):
            return None


def ensure_job_csv_synced_on_disk(job: Dict[str, Any]) -> bool:
    """
    Fast (<0.5ms) check ensuring an existing `pin-import.csv` on disk matches the job's
    active `include_prompt_csv` column contract (7 columns vs 8 columns).
    Automatically heals legacy 8-column CSV files on disk when `include_prompt_csv` is False.
    """
    if not job:
        return False
    export_mode = normalize_metadata_export_mode(job.get("metadata_export_mode"), default="csv")
    export_dir_str = str(job.get("export_dir") or "").strip()
    if not export_dir_str:
        return False
    export_dir = Path(export_dir_str)
    csv_path = export_dir / CSV_FILENAME
    if export_mode == "none":
        if csv_path.exists():
            sync_job_manifest(int(job["id"]), job=job)
            return True
        return False

    if not csv_path.exists():
        return False

    want_prompt = should_job_include_prompt_csv(job)
    expected_header = ",".join(CSV_HEADERS if want_prompt else CSV_HEADERS_NO_PROMPT)
    try:
        with open(csv_path, "r", encoding="utf-8", errors="ignore") as f:
            first_line = f.readline().lstrip("\ufeff").strip()
        if first_line != expected_header:
            full_job = job if job.get("generations") else db.get_job(int(job["id"]))
            if full_job:
                sync_job_manifest(int(full_job["id"]), job=full_job)
                return True
    except OSError:
        pass
    return False


def sync_all_jobs_prompt_csv_policy(apply_category_defaults: bool = True) -> Dict[str, int]:
    """
    Applies the workspace's active Category Prompt CSV rules across existing jobs and
    rewrites `pin-import.csv` on disk so every exported folder strictly matches 7-col vs 8-col.
    """
    cur_s = db.get_settings(include_secrets=False)
    policy = cur_s.get("default_include_prompt_policy")
    allowed_cats = cur_s.get("prompt_csv_categories")
    jobs = db.list_jobs(limit=500, include_generations=True)
    updated_jobs = 0
    rewritten_csvs = 0

    for j in jobs:
        jid = int(j["id"])
        target_inc = (
            resolve_default_include_prompt_csv(
                j.get("category"),
                policy=policy,
                prompt_csv_categories=allowed_cats,
            )
            if apply_category_defaults
            else should_job_include_prompt_csv(j)
        )
        if bool(j.get("include_prompt_csv")) != target_inc:
            j = db.update_job(jid, include_prompt_csv=target_inc) or j
            updated_jobs += 1

        exp_dir = Path(str(j.get("export_dir") or ""))
        if exp_dir.exists() and normalize_metadata_export_mode(j.get("metadata_export_mode"), default="csv") == "csv":
            if any(_generation_has_saved_image(exp_dir, g) for g in (j.get("generations") or [])) or (exp_dir / CSV_FILENAME).exists():
                if sync_job_manifest(jid, job=j) is not None:
                    rewritten_csvs += 1

    return {
        "scanned_jobs": len(jobs),
        "updated_jobs": updated_jobs,
        "rewritten_csvs": rewritten_csvs,
    }


def get_or_build_job_csv_bytes(job_id: int) -> tuple[bytes, str]:
    """Returns `(utf8_bytes, download_filename)` for `GET /api/jobs/{job_id}/csv`, reconciling folder deletions first."""
    reconcile_job_export_folder(job_id)
    job = db.get_job(job_id)
    if not job:
        raise ValueError(f"Job #{job_id} not found.")
    csv_text = format_job_csv_text(job)
    if normalize_metadata_export_mode(job.get("metadata_export_mode"), default="csv") == "csv":
        try:
            export_dir = Path(job["export_dir"])
            if export_dir.exists():
                _atomic_write_text(export_dir / CSV_FILENAME, csv_text)
        except OSError:
            pass
    dl_name = f"{job['slug']}-pin-import.csv" if job.get("slug") else CSV_FILENAME
    return csv_text.encode("utf-8"), dl_name


def sync_generation_and_manifest(
    job_id: int,
    generation_id: int,
    force_manifest: bool = False,
) -> None:
    """
    Throttles full `pin-import.csv` rewrites on huge 100–1000 image sets while flushing
    immediately for sets <= 40 items or explicit metadata/Peak edits.
    """
    del generation_id
    job = db.get_job(job_id)
    if not job:
        return
    gens = job.get("generations") or []
    now = time.time()
    with _MANIFEST_LOCK:
        last_ts = _MANIFEST_LAST_WRITE.get(job_id, 0.0)
        should_write = force_manifest or len(gens) <= 40 or (now - last_ts) >= 3.5
        if should_write:
            _MANIFEST_LAST_WRITE[job_id] = now

    if should_write:
        sync_job_manifest(job_id, job=job)


def _apply_reindexed_file_renames(
    job: Dict[str, Any],
    reindexed: List[Dict[str, Any]],
) -> None:
    """
    Two-phase collision-safe file rename (`old -> .reseq.tmp -> new`) across `export_dir`
    so re-sequenced sibling images (`-3 -> -2`, `-4 -> -3`) never overwrite one another.
    """
    if not reindexed:
        return
    export_dir = Path(job["export_dir"])
    staged: List[tuple[int, Path, Path, str, str]] = []

    for item in reindexed:
        gen_id = int(item["id"])
        old_idx = int(item["old_index"])
        new_idx = int(item["new_index"])
        old_prefix = build_generation_file_prefix(job, old_idx)
        new_prefix = build_generation_file_prefix(job, new_idx)
        old_img_file = str(item.get("image_file") or "").strip()
        old_img_path_str = str(item.get("image_path") or "").strip()

        for old_aux in (f"{old_prefix}.json", f"{old_prefix}.txt"):
            aux_path = export_dir / old_aux
            if aux_path.exists():
                try:
                    aux_path.unlink()
                except Exception:
                    pass

        if not old_img_file and not old_img_path_str:
            continue

        src_path = export_dir / old_img_file if old_img_file else Path(old_img_path_str)
        if not src_path.exists() and old_img_path_str:
            alt_p = Path(old_img_path_str)
            if alt_p.exists():
                src_path = alt_p

        ext = Path(old_img_file or src_path.name).suffix.lstrip(".") or "png"
        new_img_file = f"{new_prefix}.{ext}"
        new_img_path = export_dir / new_img_file

        if src_path.exists() and src_path != new_img_path:
            tmp_stage = export_dir / f".reseq_{gen_id}_{new_idx}.{ext}.tmp"
            try:
                _safe_replace(src_path, tmp_stage)
                staged.append((gen_id, tmp_stage, new_img_path, new_img_file, str(new_img_path)))
                continue
            except Exception:
                pass

        db.update_generation(
            gen_id,
            image_file=new_img_file,
            image_path=str(new_img_path),
            sidecar_file="",
            caption_file="",
        )

    for gen_id, tmp_stage, new_img_path, new_img_file, new_img_path_str in staged:
        try:
            if tmp_stage.exists():
                _safe_replace(tmp_stage, new_img_path)
        except Exception:
            pass
        db.update_generation(
            gen_id,
            image_file=new_img_file,
            image_path=new_img_path_str,
            sidecar_file="",
            caption_file="",
        )


def cleanup_and_resequence_after_delete_generation(
    job_id: int,
    delete_result: Dict[str, Any],
) -> None:
    """
    Removes the deleted generation(s)' files on disk, renames re-indexed sibling images
    (`-2 -> -1`), and re-syncs `pin-import.csv` so `File name` entries stay 100% matched.
    """
    with _get_job_sync_lock(job_id):
        job = db.get_job(job_id)
        if not job:
            return
        export_dir = Path(job["export_dir"])

        deleted_list = delete_result.get("deleted_items") or (
            [delete_result["deleted"]] if delete_result.get("deleted") else []
        )
        for deleted in deleted_list:
            if not deleted:
                continue
            for fname_key in ("image_file", "sidecar_file", "caption_file"):
                fname = deleted.get(fname_key)
                if fname:
                    fpath = export_dir / fname
                    if fpath.exists():
                        try:
                            fpath.unlink()
                        except Exception:
                            pass
            if deleted.get("image_path"):
                p = Path(deleted["image_path"])
                if p.exists():
                    try:
                        p.unlink()
                    except Exception:
                        pass

        _apply_reindexed_file_renames(job, delete_result.get("reindexed") or [])
        sync_job_manifest(job_id)


def reconcile_job_export_folder(
    job_id: int,
    allow_when_running: bool = False,
) -> Dict[str, Any]:
    """
    2-Way Folder & CSV Synchronizer:
    If the user deleted bad images directly inside Finder (`export_dir`), detects missing
    image files on disk, removes their orphaned DB records, re-sequences remaining images
    cleanly (`-1, -2, -3...`) on disk + DB, updates job counts/status, and rewrites `pin-import.csv`.
    """
    with _get_job_sync_lock(job_id):
        job = db.get_job(job_id)
        if not job:
            return {"removed_missing": 0, "reindexed": 0, "job": None}

        export_dir = Path(job["export_dir"])
        if not export_dir.exists():
            return {"removed_missing": 0, "reindexed": 0, "job": job}

        if job.get("status") == "running" and not allow_when_running:
            sync_job_manifest(job_id, job=job)
            return {"removed_missing": 0, "reindexed": 0, "job": job}

        missing_gen_ids: List[int] = []
        for gen in job.get("generations") or []:
            has_recorded_file = bool(str(gen.get("image_file") or "").strip())
            if (
                has_recorded_file
                and gen.get("status") in ("completed", "metadata_pending")
                and not _generation_has_saved_image(export_dir, gen)
            ):
                missing_gen_ids.append(int(gen["id"]))

        removed_count = 0
        reindexed_count = 0
        if missing_gen_ids:
            del_res = db.delete_generations_bulk_with_resequence(job_id, missing_gen_ids)
            if del_res:
                removed_count = len(del_res.get("deleted_items") or [])
                reindexed_list = del_res.get("reindexed") or []
                reindexed_count = len(reindexed_list)
                fresh_job = db.get_job(job_id) or job
                _apply_reindexed_file_renames(fresh_job, reindexed_list)

        # Also verify every remaining saved image filename matches its current `index_num`
        fresh_job = db.get_job(job_id) or job
        extra_renames: List[Dict[str, Any]] = []
        for gen in fresh_job.get("generations") or []:
            cur_file = str(gen.get("image_file") or "").strip()
            if not cur_file or not _generation_has_saved_image(export_dir, gen):
                continue
            ext = Path(cur_file).suffix.lstrip(".") or "png"
            expected_file = f"{build_generation_file_prefix(fresh_job, int(gen['index_num']))}.{ext}"
            if cur_file != expected_file:
                extra_renames.append(
                    {
                        "id": gen["id"],
                        "old_index": gen["index_num"],
                        "new_index": gen["index_num"],
                        "image_file": cur_file,
                        "image_path": gen.get("image_path") or "",
                    }
                )
        if extra_renames:
            _apply_reindexed_file_renames(fresh_job, extra_renames)
            reindexed_count += len(extra_renames)

        sync_job_manifest(job_id)
        return {
            "removed_missing": removed_count,
            "reindexed": reindexed_count,
            "job": db.get_job(job_id),
        }


def build_job_zip_file(job_id: int) -> tuple[Path, str]:
    """
    Packages all exported images (plus `pin-import.csv` in `csv` mode) inside `job['export_dir']`
    into a temporary ZIP file on disk using `ZIP_STORED`.
    """
    reconcile_job_export_folder(job_id)
    job = db.get_job(job_id)
    if not job:
        raise ValueError(f"Job #{job_id} not found.")

    sync_job_manifest(job_id, job=job)
    export_dir = Path(job["export_dir"])
    folder_name = export_dir.name

    tmp = tempfile.NamedTemporaryFile(prefix=f"_studio_zip_{job_id}_", suffix=".zip", delete=False)
    tmp_path = Path(tmp.name)
    tmp.close()

    with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        if export_dir.exists():
            for file_path in sorted(export_dir.iterdir()):
                if file_path.is_file() and not file_path.name.startswith("."):
                    zf.write(file_path, arcname=f"{folder_name}/{file_path.name}")
    return tmp_path, f"{folder_name}.zip"


def build_job_zip_bytes(job_id: int) -> tuple[bytes, str]:
    tmp_path, filename = build_job_zip_file(job_id)
    try:
        return tmp_path.read_bytes(), filename
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


def open_export_folder_in_os(job_id: int) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise ValueError(f"Job #{job_id} not found.")
    export_dir = _ensure_writable_export_dir(job)
    sync_job_manifest(job_id, job=job)

    sys_name = platform.system().lower()
    if sys_name == "darwin":
        subprocess.Popen(["open", str(export_dir)])
    elif sys_name == "windows":
        subprocess.Popen(["explorer", str(export_dir)])
    else:
        subprocess.Popen(["xdg-open", str(export_dir)])

    return {
        "opened": True,
        "export_dir": str(export_dir),
    }


def pick_folder_via_os_dialog(prompt_label: str = "Select Export Folder for Image Sets:") -> Optional[str]:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        script = f'POSIX path of (choose folder with prompt "{prompt_label}")'
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if res.returncode == 0 and res.stdout.strip():
            chosen = str(Path(res.stdout.strip()).expanduser().resolve())
            Path(chosen).mkdir(parents=True, exist_ok=True)
            return chosen
        return None
    if sys_name == "windows":
        safe_label = prompt_label.replace("'", "''")
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
            f"$dlg.Description = '{safe_label}'; "
            "$dlg.ShowNewFolderButton = $true; "
            "if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dlg.SelectedPath }"
        )
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if res.returncode == 0 and res.stdout.strip():
                chosen = str(Path(res.stdout.strip().splitlines()[-1].strip()).expanduser().resolve())
                Path(chosen).mkdir(parents=True, exist_ok=True)
                return chosen
        except Exception:
            return None
    return None


def relocate_job_export_dir(job_id: int, new_root_dir: str) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise ValueError(f"Job #{job_id} not found.")

    clean_root = Path(new_root_dir.strip()).expanduser().resolve()
    clean_root.mkdir(parents=True, exist_ok=True)

    old_dir = Path(job["export_dir"]).resolve()
    subfolder_name = old_dir.name
    new_dir = clean_root if clean_root.name == subfolder_name else (clean_root / subfolder_name)
    new_dir.mkdir(parents=True, exist_ok=True)

    if old_dir.exists() and old_dir != new_dir:
        for item in list(old_dir.iterdir()):
            dest_item = new_dir / item.name
            if dest_item.exists():
                dest_item.unlink()
            shutil.move(str(item), str(dest_item))
        try:
            if not any(old_dir.iterdir()):
                old_dir.rmdir()
        except Exception:
            pass

    for gen in job.get("generations") or []:
        if gen.get("image_file"):
            new_img_path = str(new_dir / gen["image_file"])
            db.update_generation(gen["id"], image_path=new_img_path)

    updated_job = db.update_job(job_id, export_dir=str(new_dir))
    sync_job_manifest(job_id, job=updated_job)
    return updated_job or db.get_job(job_id)  # type: ignore


def open_path_in_os(target_path: Path) -> Dict[str, Any]:
    """Opens a folder or reveals a file in the host OS file manager."""
    resolved = Path(target_path).expanduser().resolve()
    if not resolved.exists():
        raise ValueError(f"Path does not exist: {resolved}")

    sys_name = platform.system().lower()
    if sys_name == "darwin":
        cmd = ["open", "-R", str(resolved)] if resolved.is_file() else ["open", str(resolved)]
    elif sys_name == "windows":
        cmd = [f"explorer", f"/select,{resolved}"] if resolved.is_file() else ["explorer", str(resolved)]
    else:
        cmd = ["xdg-open", str(resolved.parent if resolved.is_file() else resolved)]
    subprocess.Popen(cmd)
    return {"opened": True, "path": str(resolved)}


def _resolve_writable_output_root(output_root_dir: Optional[str]) -> Path:
    raw_root = str(output_root_dir or "").strip()
    if not raw_root:
        try:
            raw_root = str(db.get_settings(include_secrets=False).get("export_root_dir") or "").strip()
        except Exception:
            raw_root = ""
    candidate = Path(raw_root).expanduser() if raw_root else EXPORTS_DIR
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=str(candidate), prefix=".probe_", delete=True):
            pass
        return candidate.resolve()
    except (PermissionError, OSError) as exc:
        logger.warning(
            "Batch export root '%s' is not writable (%s); falling back to '%s'.",
            candidate,
            exc,
            EXPORTS_DIR,
        )
        EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
        return EXPORTS_DIR.resolve()


def _sanitize_bundle_stem(raw_name: Optional[str], fallback: str) -> str:
    txt = str(raw_name or "").strip()
    if not txt:
        return fallback
    txt = txt.replace("\\", "/").split("/")[-1]
    if txt.lower().endswith(".zip"):
        txt = txt[:-4]
    txt = txt.replace("..", "-")
    txt = re.sub(r"[^A-Za-z0-9._-]+", "-", txt)
    txt = re.sub(r"-{2,}", "-", txt).strip(".-_ ")
    if not txt:
        return fallback
    return txt[:120]


def run_batch_filter_and_package(
    job_ids: List[int],
    realism_preset: str = "off",
    realism_strength: float = 1.0,
    overwrite_originals: bool = False,
    output_mode: str = "zip",
    bundle_name: Optional[str] = None,
    output_root_dir: Optional[str] = None,
    include_prompt_csv: Optional[bool] = None,
    max_workers: int = 4,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """
    Batch-applies an anti-AI realism filter (optional) and packages images from multiple
    jobs into ONE flat bundle (`.zip` with ZIP64/`ZIP_STORED` OR uncompressed folder) with
    a single unified `pin-import.csv` whose `File name` entries match 1:1.

    - `realism_preset == "off"`: fast zero-decode copy/pack directly into ZIP or folder.
    - `overwrite_originals == False` (default): non-destructive filter-into-package only.
    - `overwrite_originals == True` (when preset != "off"): updates originals on disk and
      refreshes `width`/`height`/`file_size`/`md5`/`dhash` in SQLite.
    """
    t0 = time.time()
    eff_preset = normalize_realism_finish_preset(realism_preset, default="off")
    eff_strength = round(max(0.25, min(1.8, float(realism_strength))), 2)
    eff_mode = str(output_mode or "zip").strip().lower()
    if eff_mode not in ("zip", "folder"):
        raise ValueError(f"Unsupported output_mode '{output_mode}'. Expected 'zip' or 'folder'.")
    eff_overwrite = bool(overwrite_originals) and (eff_preset != "off")

    seen_jids: set[int] = set()
    valid_jobs: List[Dict[str, Any]] = []
    for raw_jid in job_ids or []:
        try:
            jid = int(raw_jid)
        except (TypeError, ValueError):
            continue
        if jid in seen_jids:
            continue
        seen_jids.add(jid)
        job = db.get_job(jid)
        if job:
            valid_jobs.append(job)

    if not valid_jobs:
        raise ValueError("Không tìm thấy job hợp lệ nào trong danh sách đã chọn.")

    if include_prompt_csv is not None:
        eff_include_prompt = bool(include_prompt_csv)
    else:
        eff_include_prompt = any(should_job_include_prompt_csv(j) for j in valid_jobs)

    def _emit(payload: Dict[str, Any]) -> None:
        if progress_cb is not None:
            try:
                progress_cb(payload)
            except Exception:
                pass

    _emit(
        {
            "phase": "scanning",
            "processed": 0,
            "total": 0,
            "packaged": 0,
            "filtered": 0,
            "overwritten": 0,
            "failed": 0,
            "current_job_id": None,
            "current_job_theme": "",
            "current_file": "",
        }
    )

    items: List[Dict[str, Any]] = []
    used_names_lower: set[str] = set()
    order_idx = 0

    for job in valid_jobs:
        jid = int(job["id"])
        export_dir = Path(str(job.get("export_dir") or ""))
        gens = sorted(
            job.get("generations") or [],
            key=lambda g: int(g.get("index_num") or 0),
        )
        for gen in gens:
            if not _generation_has_saved_image(export_dir, gen):
                continue
            img_path_str = str(gen.get("image_path") or "").strip()
            src_path = Path(img_path_str) if img_path_str and Path(img_path_str).exists() else (export_dir / str(gen.get("image_file") or ""))
            if not src_path.is_file():
                continue

            raw_fname = Path(str(gen.get("image_file") or src_path.name)).name
            unique_name = raw_fname
            if unique_name.lower() in used_names_lower:
                p_name = Path(raw_fname)
                stem_base = p_name.stem
                suffix = p_name.suffix
                cand = f"{stem_base}-j{jid}{suffix}"
                k = 2
                while cand.lower() in used_names_lower:
                    cand = f"{stem_base}-j{jid}-{k}{suffix}"
                    k += 1
                unique_name = cand
            used_names_lower.add(unique_name.lower())

            csv_row = build_generation_csv_row(job, gen, include_prompt=eff_include_prompt)
            csv_row[0] = unique_name

            items.append(
                {
                    "order": order_idx,
                    "job_id": jid,
                    "job_theme": str(job.get("theme") or f"Job #{jid}"),
                    "gen_id": int(gen["id"]),
                    "index_num": int(gen.get("index_num") or 0),
                    "src_path": src_path,
                    "unique_name": unique_name,
                    "csv_row": csv_row,
                }
            )
            order_idx += 1

    total = len(items)
    if total == 0:
        raise ValueError("Không tìm thấy ảnh hợp lệ nào trong các job đã chọn.")

    out_root = _resolve_writable_output_root(output_root_dir)
    ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    cats = {str(j.get("category") or "").strip() for j in valid_jobs if str(j.get("category") or "").strip()}
    cat_slug = slugify_theme(next(iter(cats)), max_len=24) if len(cats) == 1 else "batch"
    auto_stem = f"yolo-batch-{ts}-{cat_slug}-{len(valid_jobs)}jobs"
    base_stem = _sanitize_bundle_stem(bundle_name, fallback=auto_stem)

    bundle_stem = base_stem
    collision_idx = 2
    while True:
        cand_path = (out_root / f"{bundle_stem}.zip") if eff_mode == "zip" else (out_root / bundle_stem)
        if not cand_path.exists():
            final_path = cand_path
            break
        bundle_stem = f"{base_stem}-{collision_idx}"
        collision_idx += 1

    tid = threading.get_ident()
    tmp_zip_path: Optional[Path] = None
    staging_dir: Optional[Path] = None
    zf: Optional[zipfile.ZipFile] = None

    processed = 0
    packaged = 0
    filtered = 0
    overwritten = 0
    failed = 0
    total_written_bytes = 0
    errors: List[str] = []
    succeeded_rows_ordered: List[tuple[int, List[str]]] = []
    modified_job_counts: Dict[int, int] = {}

    def _cleanup_staging() -> None:
        nonlocal zf
        if zf is not None:
            try:
                zf.close()
            except Exception:
                pass
            zf = None
        if tmp_zip_path is not None and tmp_zip_path.exists():
            try:
                tmp_zip_path.unlink(missing_ok=True)
            except Exception:
                pass
        if staging_dir is not None and staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)

    def _cancelled_result() -> Dict[str, Any]:
        _cleanup_staging()
        elapsed = round(time.time() - t0, 2)
        return {
            "status": "cancelled",
            "output_mode": eff_mode,
            "output_path": "",
            "output_name": "",
            "output_dir": str(out_root),
            "file_size": 0,
            "total_jobs": len(valid_jobs),
            "total_images": total,
            "packaged_images": packaged,
            "filtered_images": filtered,
            "overwritten_images": overwritten,
            "failed_images": failed,
            "csv_rows": 0,
            "include_prompt_csv": eff_include_prompt,
            "realism_preset": eff_preset,
            "realism_strength": eff_strength,
            "overwrite_originals": eff_overwrite,
            "elapsed_sec": elapsed,
            "errors": errors[:50],
        }

    def _progress_snapshot(phase: str, item: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return {
            "phase": phase,
            "processed": processed,
            "total": total,
            "packaged": packaged,
            "filtered": filtered,
            "overwritten": overwritten,
            "failed": failed,
            "current_job_id": item["job_id"] if item else None,
            "current_job_theme": item["job_theme"] if item else "",
            "current_file": item["unique_name"] if item else "",
        }

    try:
        if eff_mode == "zip":
            tmp_zip_path = out_root / f".{bundle_stem}.{tid}.tmp.zip"
            zf = zipfile.ZipFile(
                tmp_zip_path,
                "w",
                compression=zipfile.ZIP_STORED,
                allowZip64=True,
            )
        else:
            staging_dir = out_root / f".{bundle_stem}.{tid}.staging"
            staging_dir.mkdir(parents=True, exist_ok=True)

        phase_name = "packaging" if eff_preset == "off" else "filtering"
        _emit(_progress_snapshot(phase_name, items[0]))

        if eff_preset == "off":
            for item in items:
                if cancel_event is not None and cancel_event.is_set():
                    return _cancelled_result()
                src_path: Path = item["src_path"]
                unique_name: str = item["unique_name"]
                try:
                    if zf is not None:
                        zf.write(src_path, arcname=f"{bundle_stem}/{unique_name}")
                    elif staging_dir is not None:
                        shutil.copy2(src_path, staging_dir / unique_name)
                    total_written_bytes += src_path.stat().st_size
                    succeeded_rows_ordered.append((item["order"], item["csv_row"]))
                    packaged += 1
                except Exception as exc:
                    failed += 1
                    if len(errors) < 50:
                        errors.append(f"#{item['job_id']} {unique_name}: {exc}")
                processed += 1
                if processed == 1 or processed == total or (processed % 5 == 0):
                    _emit(_progress_snapshot(phase_name, item))
        else:
            workers = max(1, min(6, int(max_workers or 4)))
            max_in_flight = workers * 3

            def _filter_one(it: Dict[str, Any]) -> tuple[Dict[str, Any], bytes, Optional[Dict[str, Any]]]:
                raw_bytes = it["src_path"].read_bytes()
                out_bytes = apply_natural_realism_finish_bytes(
                    raw_bytes,
                    strength=eff_strength,
                    seed=int(it["job_id"]) * 997 + int(it["index_num"]),
                    target_format=None,
                    de_mush=False,
                    preset=eff_preset,
                )
                info = inspect_image_bytes(out_bytes) if eff_overwrite else None
                return it, out_bytes, info

            item_iter = iter(items)
            exhausted = False
            cancelled = False

            with ThreadPoolExecutor(max_workers=workers) as executor:
                in_flight: Dict[Any, Dict[str, Any]] = {}

                while not exhausted and len(in_flight) < max_in_flight:
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        break
                    try:
                        nxt = next(item_iter)
                    except StopIteration:
                        exhausted = True
                        break
                    fut = executor.submit(_filter_one, nxt)
                    in_flight[fut] = nxt

                while in_flight:
                    done_set, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
                    for fut in done_set:
                        it = in_flight.pop(fut)
                        if cancel_event is not None and cancel_event.is_set():
                            cancelled = True
                            continue
                        try:
                            res_item, out_bytes, info = fut.result()
                            unique_name = res_item["unique_name"]
                            src_path = res_item["src_path"]

                            if zf is not None:
                                zf.writestr(f"{bundle_stem}/{unique_name}", out_bytes)
                            elif staging_dir is not None:
                                _atomic_write_bytes(staging_dir / unique_name, out_bytes)
                            total_written_bytes += len(out_bytes)

                            if eff_overwrite:
                                _atomic_write_bytes(src_path, out_bytes)
                                db_updates: Dict[str, Any] = {}
                                if info:
                                    for key in ("width", "height", "file_size", "md5", "dhash"):
                                        if key in info:
                                            db_updates[key] = info[key]
                                if db_updates:
                                    db.update_generation(int(res_item["gen_id"]), **db_updates)
                                overwritten += 1
                                jid = int(res_item["job_id"])
                                modified_job_counts[jid] = modified_job_counts.get(jid, 0) + 1

                            succeeded_rows_ordered.append((res_item["order"], res_item["csv_row"]))
                            packaged += 1
                            filtered += 1
                            del out_bytes
                        except Exception as exc:
                            failed += 1
                            if len(errors) < 50:
                                errors.append(f"#{it['job_id']} {it['unique_name']}: {exc}")
                        processed += 1
                        _emit(_progress_snapshot(phase_name, it))

                    if cancelled or (cancel_event is not None and cancel_event.is_set()):
                        cancelled = True
                        continue

                    while not exhausted and len(in_flight) < max_in_flight:
                        if cancel_event is not None and cancel_event.is_set():
                            cancelled = True
                            break
                        try:
                            nxt = next(item_iter)
                        except StopIteration:
                            exhausted = True
                            break
                        fut = executor.submit(_filter_one, nxt)
                        in_flight[fut] = nxt

            if cancelled:
                return _cancelled_result()

        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()

        _emit(_progress_snapshot("finalizing"))

        succeeded_rows_ordered.sort(key=lambda pair: pair[0])
        buf = StringIO()
        writer = csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
        writer.writerow(CSV_HEADERS if eff_include_prompt else CSV_HEADERS_NO_PROMPT)
        for _, row in succeeded_rows_ordered:
            writer.writerow(row)
        csv_bytes = buf.getvalue().encode("utf-8")

        if zf is not None and tmp_zip_path is not None:
            zf.writestr(f"{bundle_stem}/{CSV_FILENAME}", csv_bytes)
            zf.close()
            zf = None
            _safe_replace(tmp_zip_path, final_path)
            tmp_zip_path = None
            final_size = final_path.stat().st_size
        elif staging_dir is not None:
            _atomic_write_bytes(staging_dir / CSV_FILENAME, csv_bytes)
            os.replace(staging_dir, final_path)
            staging_dir = None
            final_size = total_written_bytes + len(csv_bytes)
        else:
            final_size = 0

        if eff_overwrite and modified_job_counts:
            for jid, cnt in modified_job_counts.items():
                try:
                    db.log_activity(
                        f"Batch filter overwritten {cnt} images ({eff_preset} · {eff_strength:.2f}x).",
                        level="INFO",
                        stage="EXPORT",
                        job_id=jid,
                    )
                except Exception:
                    pass

        elapsed = round(time.time() - t0, 2)
        return {
            "status": "completed",
            "output_mode": eff_mode,
            "output_path": str(final_path),
            "output_name": final_path.name,
            "output_dir": str(out_root),
            "file_size": int(final_size),
            "total_jobs": len(valid_jobs),
            "total_images": total,
            "packaged_images": packaged,
            "filtered_images": filtered,
            "overwritten_images": overwritten,
            "failed_images": failed,
            "csv_rows": len(succeeded_rows_ordered),
            "include_prompt_csv": eff_include_prompt,
            "realism_preset": eff_preset,
            "realism_strength": eff_strength,
            "overwrite_originals": eff_overwrite,
            "elapsed_sec": elapsed,
            "errors": errors[:50],
        }
    except Exception:
        _cleanup_staging()
        raise
