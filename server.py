from contextlib import asynccontextmanager
from pathlib import Path
import re
import shutil
import threading
import time
from typing import Any, Dict, List, Optional
import uuid

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from config import (
    ASPECT_RATIOS,
    BASE_DIR,
    CAPTION_STYLE_PRESETS,
    CARRIER_OVERRIDE_MODES,
    DEFAULT_CAPTION_PROMPT,
    DEFAULT_PICASSY_CATEGORIES,
    DEFAULT_REFERENCE_PROFILES,
    DEFAULT_SUBJECT_FOCUS_WEIGHTS,
    EXPORT_IMAGE_FORMATS,
    EXPORTS_DIR,
    FILENAME_STYLES,
    INCLUDE_PROMPT_CSV_POLICIES,
    MAX_CDP_SLOTS,
    METADATA_EXPORT_MODES,
    METADATA_LANGUAGES,
    METADATA_MODEL_PRESETS,
    METADATA_PROVIDERS,
    METADATA_VISION_MODES,
    PINTEREST_AUTO_CURATE_ENGINES,
    PINTEREST_CDP_PORT,
    PROVIDER_MODELS,
    REALISM_MODES,
    REFERENCE_STRENGTH_MODES,
    REFERENCES_DIR,
    STUDIO_PRESETS,
    SUBJECT_FOCUS_MODES,
    ensure_directories,
    format_picassy_keyword,
    get_effective_reference_profiles,
    get_recommended_realism_mode_for_category,
    normalize_aspect_ratio_weights,
    normalize_carrier_override,
    normalize_cdp_slots,
    normalize_export_image_format,
    normalize_filename_style,
    normalize_include_prompt_policy,
    normalize_metadata_export_mode,
    normalize_picassy_categories,
    normalize_prompt_csv_categories,
    normalize_realism_mode,
    normalize_reference_mode_profiles,
    normalize_reference_strength,
    normalize_subject_focus,
    normalize_subject_focus_weights,
    resolve_default_include_prompt_csv,
)
from database.db_manager import db, slugify_theme
from modules.app_logging import logger
from modules.export_manager import (
    build_job_zip_file,
    cleanup_and_resequence_after_delete_generation,
    ensure_job_csv_synced_on_disk,
    get_or_build_job_csv_bytes,
    open_export_folder_in_os,
    open_path_in_os,
    pick_folder_via_os_dialog,
    reconcile_job_export_folder,
    relocate_job_export_dir,
    run_batch_filter_and_package,
    sync_all_jobs_prompt_csv_policy,
    sync_generation_and_manifest,
    sync_job_manifest,
)
from modules.image_providers import (
    check_cdp_status,
    get_idle_online_cdp_ports,
    get_preferred_online_cdp_port,
    launch_chrome_slot,
    list_available_providers,
    list_cdp_slots_status,
)


def _get_busy_cdp_slots() -> set[int]:
    rt = runner.get_slot_runtime_map()
    return {
        int(sid)
        for sid, info in rt.items()
        if isinstance(info, dict) and info.get("active_job_id")
    }
from modules.job_runner import runner
from modules.metadata_writer import test_metadata_writer_sample, write_generation_metadata
from modules.prompt_planner import (
    _apply_focus_tier_axes_override,
    build_aspect_ratio_schedule,
    build_external_master_prompt,
    build_focus_tier_schedule,
    compose_prompt_from_axes,
    parse_external_axes_import,
    plan_job_variations,
    resolve_axes_and_fixed,
    rewrite_job_prompts_narrative,
    suggest_axes_for_theme,
)
from modules.realism_finisher import (
    REALISM_FINISH_PRESETS,
    apply_natural_realism_finish_bytes,
    normalize_realism_finish_preset,
)
from modules.reverse_prompt import (
    DEFAULT_REVERSE_PROMPT_CONFIG,
    REVERSE_PROMPT_PRESETS,
    build_job_reverse_prompts,
    normalize_reverse_prompt_config,
)
from modules.reference_sources import (
    auto_discover_and_curate_references,
    check_pinterest_cdp_status,
    discover_pinterest_references,
    launch_pinterest_chrome,
    save_uploaded_reference,
)
from modules.tag_mapper import (
    TAG_DOMAIN_OPTIONS,
    VALID_TAG_DOMAINS,
    get_tag_taxonomy_stats,
    map_tags_for_generation,
    save_uploaded_tag_taxonomy_csv,
    search_taxonomy_tags,
    should_job_auto_map_tags,
)
from modules.reference_sources.image_utils import inspect_image_bytes
from modules.watermark_remover import (
    inpaint_image_bytes,
    remove_gemini_watermark_bytes,
    remove_watermarks_for_job,
    replace_generation_image_on_disk,
    trim_image_edges_bytes,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_directories()
    runner.recover_interrupted_jobs()
    runner.start_worker()
    logger.info("Theme Image Set Studio server started.")
    try:
        yield
    finally:
        db.close()


app = FastAPI(
    title="Theme Image Set Studio",
    version="4.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =============================================================================
# Request Schemas
# =============================================================================
class LaunchCDPRequest(BaseModel):
    engine: str = "gemini"
    force_restart: bool = False
    slot_id: int = Field(default=1, ge=1, le=MAX_CDP_SLOTS)


class PinterestDiscoverRequest(BaseModel):
    query_or_url: str
    limit: int = Field(default=10, ge=1)


class UpdateReferenceRequest(BaseModel):
    title: str


class BulkDeleteReferencesRequest(BaseModel):
    reference_ids: List[int] = Field(default_factory=list)
    source_type: Optional[str] = None
    delete_all: bool = False


class BulkDeleteGenerationsRequest(BaseModel):
    generation_ids: List[int] = Field(default_factory=list)


class CreateJobRequest(BaseModel):
    theme: str
    base_prompt: str = ""
    reference_mode: str = "prompt_only"          # prompt_only | local_upload | pinterest
    reference_strength: str = "balanced"         # balanced | fashion_vibe | character_lock | layout_map | subject_keep | style_only
    carrier_override: str = "auto"               # auto | flat_2d | in_situ
    realism_mode: Optional[str] = None           # real_world | studio_clean | creative_fantasy
    subject_focus: str = "balanced"              # balanced | hero_spotlight | detail_flatlay | weighted_mix
    subject_focus_weights: Optional[Dict[str, Any]] = None
    run_mode: str = "fixed"                      # fixed | continuous
    target_count: int = Field(default=6, ge=1)
    batch_size: int = Field(default=4, ge=1)
    session_cap: int = Field(default=20, ge=1)
    cycle_references: bool = True
    aspect_ratio: str = "1:1"
    aspect_ratio_weights: Optional[Dict[str, Any]] = None
    metadata_language: str = "English"
    metadata_export_mode: str = "csv"            # csv | none
    include_prompt_csv: Optional[bool] = None    # None = auto (ON for 'AI Prompts', OFF otherwise)
    export_image_format: Optional[str] = None    # original | png | jpg | webp
    primary_tag: Optional[str] = None
    subject_tags: List[str] = Field(default_factory=list)
    tag_domain: str = "auto"
    auto_map_tags: Optional[bool] = None
    reverse_prompt_config: Optional[Dict[str, Any]] = None
    category: Optional[str] = None
    filename_style: Optional[str] = None         # picassy_slug | studio_seq
    preferred_cdp_slot: int = Field(default=0, ge=0, le=MAX_CDP_SLOTS)
    caption_prompt: str = DEFAULT_CAPTION_PROMPT
    use_ai_caption_prompt: bool = True
    optimize_prompt_english: bool = True
    model: str = "chrome-cdp/gemini"
    export_root_dir: Optional[str] = None
    preset_id: str = ""
    fixed_elements: Optional[Dict[str, Any]] = None
    variation_axes: Optional[Dict[str, Any]] = None
    reference_ids: List[int] = Field(default_factory=list)
    auto_start: bool = False


class UpdateJobRequest(BaseModel):
    theme: Optional[str] = None
    base_prompt: Optional[str] = None
    reference_mode: Optional[str] = None
    reference_strength: Optional[str] = None
    carrier_override: Optional[str] = None
    realism_mode: Optional[str] = None
    subject_focus: Optional[str] = None
    subject_focus_weights: Optional[Dict[str, Any]] = None
    run_mode: Optional[str] = None
    target_count: Optional[int] = None
    batch_size: Optional[int] = None
    session_cap: Optional[int] = None
    cycle_references: Optional[bool] = None
    aspect_ratio: Optional[str] = None
    aspect_ratio_weights: Optional[Dict[str, Any]] = None
    metadata_language: Optional[str] = None
    metadata_export_mode: Optional[str] = None
    include_prompt_csv: Optional[bool] = None
    export_image_format: Optional[str] = None
    primary_tag: Optional[str] = None
    subject_tags: Optional[List[str]] = None
    tag_domain: Optional[str] = None
    auto_map_tags: Optional[bool] = None
    reverse_prompt_config: Optional[Dict[str, Any]] = None
    category: Optional[str] = None
    filename_style: Optional[str] = None
    preferred_cdp_slot: Optional[int] = None
    caption_prompt: Optional[str] = None
    use_ai_caption_prompt: Optional[bool] = None
    optimize_prompt_english: Optional[bool] = None
    model: Optional[str] = None
    export_root_dir: Optional[str] = None
    preset_id: Optional[str] = None
    fixed_elements: Optional[Dict[str, Any]] = None
    variation_axes: Optional[Dict[str, Any]] = None
    reference_ids: Optional[List[int]] = None
    replan_unlocked: bool = False


class AddGenerationRequest(BaseModel):
    prompt_final: Optional[str] = None
    reference_id: Optional[int] = None
    variation_axes: Optional[Dict[str, Any]] = None


class UpdateGenerationRequest(BaseModel):
    prompt_final: Optional[str] = None
    reference_id: Optional[int] = None
    clear_reference: bool = False
    is_locked: Optional[bool] = None
    is_peak: Optional[bool] = None
    title: Optional[str] = None
    caption: Optional[str] = None
    description: Optional[str] = None
    alt_text: Optional[str] = None
    hashtags: Optional[str] = None
    tags: Optional[str] = None
    variation_axes: Optional[Dict[str, Any]] = None
    fixed_elements: Optional[Dict[str, Any]] = None
    aspect_ratio: Optional[str] = None


class RetryGenerationRequest(BaseModel):
    mutate_axes: bool = False
    strong_anti_clone: bool = False
    reference_strength_override: Optional[str] = None
    drop_reference: bool = False
    reference_id: Optional[int] = None
    prompt_final: Optional[str] = None


class SyncPromptCsvRequest(BaseModel):
    apply_category_defaults: bool = True


class TestMetadataWriterRequest(BaseModel):
    primary_tag: str = "Chunky Knit Sweater"
    category: str = "Fashions"
    metadata_language: str = "English"
    settings_override: Optional[Dict[str, Any]] = None


class RetryMetadataRequest(BaseModel):
    use_browser_turn: Optional[bool] = None


class ResetWorkspaceRequest(BaseModel):
    clear_references: bool = False
    delete_exports: bool = False


class PickFolderRequest(BaseModel):
    job_id: Optional[int] = None
    save_as_default: bool = True


class ChangeFolderRequest(BaseModel):
    export_root_dir: str
    save_as_default: bool = True


class SuggestAxesRequest(BaseModel):
    theme: str
    base_prompt: str = ""
    model: str = "chrome-cdp/gemini"
    reference_ids: List[int] = Field(default_factory=list)
    use_browser_turn: bool = True
    category: str = ""
    realism_mode: Optional[str] = None


class SamplePromptRequest(BaseModel):
    theme: str = ""
    base_prompt: str = ""
    template_kind: str = "adaptive"
    target_count: int = Field(default=20, ge=1)
    metadata_language: str = "English"
    category: str = ""
    realism_mode: str = "real_world"


class ImportAxesRequest(BaseModel):
    raw_text: str


class EditGenerationImageRequest(BaseModel):
    operation: str = "inpaint"                   # inpaint | force_star | trim | commit_base64
    source_base64: Optional[str] = None          # Optional working image dataURL/base64 for chained edits
    mask_base64: Optional[str] = None            # PNG mask dataURL/base64 for freehand brush
    boxes: Optional[List[Dict[str, float]]] = None  # Normalized [0..1] {x, y, w, h}
    trim_percent: float = Field(default=3.0, ge=0.5, le=15.0)
    trim_anchor: str = "bottom_right"            # bottom_right | center
    realism_preset: Optional[str] = None         # natural_matte | editorial_matte_strong | film_35mm_candid | clean_studio | off
    realism_strength: Optional[float] = None     # 0.25 .. 1.8
    save_to_disk: bool = False                   # False = return preview base64; True = overwrite export file atomically


def _build_enriched_cdp_slots(settings: Dict[str, Any]) -> List[Dict[str, Any]]:
    slots = normalize_cdp_slots(settings.get("cdp_slots"))
    statuses = list_cdp_slots_status(slots=slots, force=False)
    runtime_map = runner.get_slot_runtime_map()
    for st in statuses:
        rt = runtime_map.get(int(st["slot_id"])) or {}
        st["active_job_id"] = rt.get("active_job_id")
        st["active_generation_id"] = rt.get("active_generation_id")
    return statuses


# =============================================================================
# System & Provider Endpoints
# =============================================================================
@app.get("/api/system/status")
def get_system_status() -> Dict[str, Any]:
    settings = db.get_settings(include_secrets=False)
    slots_info = _build_enriched_cdp_slots(settings)
    primary_cdp = slots_info[0] if slots_info else check_cdp_status()
    pin_port = int(settings.get("pinterest_cdp_port") or PINTEREST_CDP_PORT)
    return {
        "ok": True,
        "cdp": primary_cdp,
        "cdp_slots": slots_info,
        "pinterest_cdp": check_pinterest_cdp_status(port=pin_port, force=False),
        "providers": list_available_providers(),
        "presets": STUDIO_PRESETS,
        "caption_style_presets": CAPTION_STYLE_PRESETS,
        "default_caption_prompt": DEFAULT_CAPTION_PROMPT,
        "aspect_ratios": list(ASPECT_RATIOS.keys()),
        "metadata_languages": METADATA_LANGUAGES,
        "metadata_export_modes": METADATA_EXPORT_MODES,
        "include_prompt_policies": INCLUDE_PROMPT_CSV_POLICIES,
        "export_image_formats": EXPORT_IMAGE_FORMATS,
        "filename_styles": FILENAME_STYLES,
        "reference_strength_modes": REFERENCE_STRENGTH_MODES,
        "carrier_override_modes": CARRIER_OVERRIDE_MODES,
        "realism_modes": REALISM_MODES,
        "realism_finish_presets": REALISM_FINISH_PRESETS,
        "subject_focus_modes": SUBJECT_FOCUS_MODES,
        "default_subject_focus_weights": DEFAULT_SUBJECT_FOCUS_WEIGHTS,
        "reference_profiles": get_effective_reference_profiles(
            settings.get("reference_mode_profiles")
        ),
        "factory_reference_profiles": DEFAULT_REFERENCE_PROFILES,
        "reverse_prompt_presets": REVERSE_PROMPT_PRESETS,
        "default_reverse_prompt_config": DEFAULT_REVERSE_PROMPT_CONFIG,
        "metadata_providers": METADATA_PROVIDERS,
        "metadata_model_presets": METADATA_MODEL_PRESETS,
        "metadata_vision_modes": METADATA_VISION_MODES,
        "picassy_categories": normalize_picassy_categories(
            settings.get("picassy_categories") or DEFAULT_PICASSY_CATEGORIES
        ),
        "settings": settings,
        "summary": db.get_system_summary(),
    }


@app.get("/api/providers")
def get_providers() -> Dict[str, Any]:
    settings = db.get_settings(include_secrets=False)
    slots_info = _build_enriched_cdp_slots(settings)
    return {
        "providers": list_available_providers(),
        "cdp": slots_info[0] if slots_info else check_cdp_status(),
        "cdp_slots": slots_info,
    }


def _ensure_cdp_slot_enabled(slot_id: int) -> bool:
    """Enables `slot_id` inside persisted settings when operator launches or binds an online slot."""
    sid = int(slot_id or 1)
    settings = db.get_settings(include_secrets=False)
    slots = normalize_cdp_slots(settings.get("cdp_slots"))
    changed = False
    for s in slots:
        if int(s["slot_id"]) == sid and not s.get("enabled", False):
            s["enabled"] = True
            changed = True
    if changed:
        db.update_settings({"cdp_slots": slots})
        runner.wake_workers()
    return changed


@app.post("/api/providers/cdp/launch")
def api_launch_cdp(req: LaunchCDPRequest) -> Dict[str, Any]:
    res = launch_chrome_slot(
        slot_id=req.slot_id,
        engine=req.engine,
        force_restart=req.force_restart,
    )
    st = res.get("status") or {}
    if res.get("launched") or st.get("connected"):
        was_auto_enabled = _ensure_cdp_slot_enabled(req.slot_id)
        if was_auto_enabled:
            res["auto_enabled"] = True
            res["message"] = f"{res.get('message', '')} Worker enabled for Slot #{req.slot_id}.".strip()
        if isinstance(res.get("status"), dict):
            res["status"]["enabled"] = True
        runner.wake_workers()
    return res


@app.post("/api/axes/suggest")
def api_suggest_axes(req: SuggestAxesRequest) -> Dict[str, Any]:
    try:
        res = suggest_axes_for_theme(
            theme=req.theme,
            base_prompt=req.base_prompt,
            model=req.model,
            reference_ids=req.reference_ids,
            use_browser_turn=req.use_browser_turn,
            category=req.category,
            realism_mode=req.realism_mode,
        )
        db.log_activity(
            f"Suggested custom Continuity & 4 Variation Axes for '{req.theme.strip()}' via {res.get('source_label')}.",
            stage="PLANNER",
        )
        return res
    except ValueError as verr:
        raise HTTPException(status_code=400, detail=str(verr))
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to suggest variation axes: {exc}",
        )


@app.post("/api/axes/sample-prompt")
def api_axes_sample_prompt(req: SamplePromptRequest) -> Dict[str, Any]:
    return {
        "prompt": build_external_master_prompt(
            theme=req.theme,
            base_prompt=req.base_prompt,
            template_kind=req.template_kind,
            target_count=req.target_count,
            metadata_language=req.metadata_language,
            category=req.category,
            realism_mode=req.realism_mode,
        )
    }


@app.post("/api/axes/import")
def api_import_axes(req: ImportAxesRequest) -> Dict[str, Any]:
    parsed = parse_external_axes_import(req.raw_text)
    if not parsed:
        raise HTTPException(
            status_code=400,
            detail=(
                "Could not parse valid Studio JSON from the pasted text. "
                "Make sure your AI output includes a JSON block with `fixed_elements` and/or `variation_axes` lists."
            ),
        )
    va = parsed.get("variation_axes") or {}
    enabled = va.get("enabled_axes") or {}
    active_counts = {
        k: len(va.get(k) or [])
        for k in ("camera_angles", "compositions", "lighting", "atmospheres", "color_palettes", "surface_mediums", "custom_axis", "custom_axis_2")
        if enabled.get(k, True) and len(va.get(k) or []) > 0
    }
    db.log_activity(
        f"Imported external AI Studio configuration ({sum(active_counts.values())} options across {len(active_counts)} active axes).",
        stage="PLANNER",
    )
    return {
        **parsed,
        "source": "external_import",
        "source_label": "External AI JSON Import",
        "active_counts": active_counts,
    }


# =============================================================================
# Reference Endpoints (Local Upload & Pinterest Discovery)
# =============================================================================
@app.get("/api/references")
def api_list_references(
    source_type: Optional[str] = Query(default=None),
    limit: int = Query(default=1000, ge=1),
) -> Dict[str, Any]:
    return {
        "references": db.list_references(source_type=source_type, limit=limit),
    }


@app.post("/api/references/upload")
async def api_upload_references(
    files: List[UploadFile] = File(...),
    usage_rights: str = Form(default="user_provided_confirmed"),
) -> Dict[str, Any]:
    saved: List[Dict[str, Any]] = []
    errors: List[str] = []
    for up in files:
        try:
            raw = await up.read()
            rec = save_uploaded_reference(
                raw_bytes=raw,
                original_filename=up.filename or "reference.jpg",
                usage_rights=usage_rights,
            )
            saved.append(rec)
        except Exception as exc:
            errors.append(f"{up.filename}: {exc}")

    if not saved and errors:
        raise HTTPException(status_code=400, detail="; ".join(errors))

    return {
        "uploaded": len(saved),
        "references": saved,
        "errors": errors,
    }


class LaunchPinterestCDPRequest(BaseModel):
    force_restart: bool = False
    port: Optional[int] = None


class AutoCurateReferencesRequest(BaseModel):
    query_or_url: str
    theme: str = ""
    category: str = ""
    limit: int = Field(default=10, ge=1)
    curate: bool = True
    curator_engine: Optional[str] = None
    reuse_local_pool: bool = False
    include_related: bool = True


@app.get("/api/references/pinterest/cdp/status")
def api_get_pinterest_cdp_status(force: bool = False) -> Dict[str, Any]:
    s = db.get_settings(include_secrets=False)
    port = int(s.get("pinterest_cdp_port") or PINTEREST_CDP_PORT)
    return {
        "pinterest_cdp": check_pinterest_cdp_status(port=port, force=force),
        "enabled": bool(s.get("pinterest_cdp_enabled", True)),
        "curator_engine": str(s.get("pinterest_auto_curate_engine") or "muse_cdp"),
    }


@app.post("/api/references/pinterest/cdp/launch")
def api_launch_pinterest_cdp(req: Optional[LaunchPinterestCDPRequest] = None) -> Dict[str, Any]:
    eff = req or LaunchPinterestCDPRequest()
    s = db.get_settings(include_secrets=False)
    port = int(eff.port or s.get("pinterest_cdp_port") or PINTEREST_CDP_PORT)
    return launch_pinterest_chrome(port=port, force_restart=eff.force_restart)


@app.post("/api/references/auto-curate")
def api_auto_curate_references(req: AutoCurateReferencesRequest) -> Dict[str, Any]:
    if not (req.query_or_url or req.theme).strip():
        raise HTTPException(
            status_code=400,
            detail="Enter a theme, keyword, Pin URL, or Board URL.",
        )
    busy = _get_busy_cdp_slots()
    idle_ports = get_idle_online_cdp_ports(busy_slots=busy, include_busy_fallback=False)
    if not idle_ports:
        idle_ports = get_idle_online_cdp_ports(busy_slots=busy, include_busy_fallback=True)
    result = auto_discover_and_curate_references(
        query_or_url=req.query_or_url.strip() or req.theme.strip(),
        theme=req.theme.strip(),
        category=req.category.strip(),
        limit=req.limit,
        curate=req.curate,
        curator_engine=req.curator_engine,
        reuse_local_pool=req.reuse_local_pool,
        include_related=req.include_related,
        ai_cdp_ports=idle_ports,
        log_fn=lambda m: db.log_activity(m, stage="PINTEREST"),
    )
    return result


@app.post("/api/references/pinterest/discover")
def api_discover_pinterest(req: PinterestDiscoverRequest) -> Dict[str, Any]:
    if not req.query_or_url or not req.query_or_url.strip():
        raise HTTPException(status_code=400, detail="Enter a Pinterest keyword, Pin URL, or Board URL.")
    result = discover_pinterest_references(
        query_or_url=req.query_or_url.strip(),
        limit=req.limit,
        log_fn=lambda m: db.log_activity(m, stage="PINTEREST"),
    )
    return result


@app.get("/api/references/{ref_id}/image")
def api_get_reference_image(ref_id: int):
    ref = db.get_reference(ref_id)
    if not ref or not ref.get("exists_on_disk"):
        raise HTTPException(status_code=404, detail="Reference image not found on disk.")
    return FileResponse(
        ref["file_path"],
        media_type=ref.get("mime_type") or "image/jpeg",
        filename=ref.get("filename") or f"reference_{ref_id}.jpg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.patch("/api/references/{ref_id}")
def api_update_reference(ref_id: int, req: UpdateReferenceRequest) -> Dict[str, Any]:
    updated = db.update_reference(ref_id, title=req.title)
    if not updated:
        raise HTTPException(status_code=404, detail="Reference not found.")
    return {"reference": updated}


@app.delete("/api/references/{ref_id}")
def api_delete_reference(ref_id: int) -> Dict[str, Any]:
    deleted = db.delete_reference(ref_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Reference not found.")
    path_obj = Path(deleted.get("file_path") or "")
    if path_obj.exists():
        try:
            path_obj.unlink()
        except Exception:
            pass
    return {"deleted": True, "id": ref_id}


@app.post("/api/references/bulk-delete")
def api_bulk_delete_references(req: BulkDeleteReferencesRequest) -> Dict[str, Any]:
    deleted_list = db.delete_references_bulk(
        ref_ids=req.reference_ids or None,
        source_type=req.source_type,
        delete_all=req.delete_all,
    )
    deleted_ids: List[int] = []
    for item in deleted_list:
        deleted_ids.append(int(item["id"]))
        path_obj = Path(item.get("file_path") or "")
        if path_obj.exists():
            try:
                path_obj.unlink()
            except Exception:
                pass
    return {
        "deleted": True,
        "deleted_count": len(deleted_ids),
        "deleted_ids": deleted_ids,
    }


# =============================================================================
# Jobs & Variation Planning Endpoints
# =============================================================================
@app.get("/api/jobs")
def api_list_jobs(
    limit: int = Query(default=200, ge=1, le=500),
    include_generations: bool = Query(default=True),
) -> Dict[str, Any]:
    jobs = db.list_jobs(limit=limit, include_generations=include_generations)
    for j in jobs[:12]:
        ensure_job_csv_synced_on_disk(j)
    return {"jobs": jobs}


class BatchPackageRequest(BaseModel):
    job_ids: List[int]
    realism_preset: str = "off"
    realism_strength: float = Field(default=1.0, ge=0.25, le=1.8)
    overwrite_originals: bool = False
    output_mode: str = "zip"
    bundle_name: Optional[str] = None
    include_prompt_csv: Optional[bool] = None


_BATCH_PACKAGE_LOCK = threading.Lock()
_BATCH_PACKAGE_TASKS: Dict[str, Dict[str, Any]] = {}
_BATCH_PACKAGE_ORDER: List[str] = []


def _serialize_batch_task(entry: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in entry.items() if k != "cancel_event"}


def _prune_batch_package_tasks_locked() -> None:
    if len(_BATCH_PACKAGE_ORDER) <= 20:
        return
    keep: List[str] = []
    drop_candidates: List[str] = []
    for tid in _BATCH_PACKAGE_ORDER:
        t = _BATCH_PACKAGE_TASKS.get(tid)
        if not t:
            continue
        if t.get("status") == "running":
            keep.append(tid)
        else:
            drop_candidates.append(tid)
    excess = max(0, len(keep) + len(drop_candidates) - 20)
    to_drop = set(drop_candidates[:excess])
    for tid in to_drop:
        _BATCH_PACKAGE_TASKS.pop(tid, None)
    _BATCH_PACKAGE_ORDER[:] = [tid for tid in _BATCH_PACKAGE_ORDER if tid in _BATCH_PACKAGE_TASKS]


@app.post("/api/jobs/batch-package")
def api_start_batch_package(req: BatchPackageRequest) -> Dict[str, Any]:
    clean_ids: List[int] = []
    seen: set[int] = set()
    for raw in req.job_ids or []:
        jid = int(raw)
        if jid not in seen:
            seen.add(jid)
            clean_ids.append(jid)
    if not clean_ids:
        raise HTTPException(status_code=400, detail="Chọn ít nhất 1 job để đóng gói.")

    eff_mode = str(req.output_mode or "zip").strip().lower()
    if eff_mode not in ("zip", "folder"):
        raise HTTPException(status_code=400, detail="output_mode phải là 'zip' hoặc 'folder'.")

    eff_preset = normalize_realism_finish_preset(req.realism_preset, default="off")
    eff_strength = round(max(0.25, min(1.8, float(req.realism_strength))), 2)
    eff_overwrite = bool(req.overwrite_originals) and (eff_preset != "off")

    with _BATCH_PACKAGE_LOCK:
        for tid in _BATCH_PACKAGE_ORDER:
            existing = _BATCH_PACKAGE_TASKS.get(tid)
            if existing and existing.get("status") == "running":
                raise HTTPException(
                    status_code=409,
                    detail=f"Đang có tiến trình đóng gói #{tid} đang chạy. Vui lòng đợi hoàn tất hoặc hủy trước.",
                )

        task_id = uuid.uuid4().hex[:12]
        cancel_ev = threading.Event()
        now_ts = time.time()
        entry: Dict[str, Any] = {
            "task_id": task_id,
            "status": "running",
            "cancel_requested": False,
            "cancel_event": cancel_ev,
            "created_at": now_ts,
            "updated_at": now_ts,
            "finished_at": None,
            "request": {
                "job_ids": clean_ids,
                "realism_preset": eff_preset,
                "realism_strength": eff_strength,
                "overwrite_originals": eff_overwrite,
                "output_mode": eff_mode,
                "bundle_name": req.bundle_name or "",
                "include_prompt_csv": req.include_prompt_csv,
            },
            "progress": {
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
            },
            "result": None,
            "error": None,
        }
        _BATCH_PACKAGE_TASKS[task_id] = entry
        _BATCH_PACKAGE_ORDER.append(task_id)
        _prune_batch_package_tasks_locked()
        snapshot = _serialize_batch_task(entry)

    def _on_progress(prog: Dict[str, Any]) -> None:
        with _BATCH_PACKAGE_LOCK:
            cur = _BATCH_PACKAGE_TASKS.get(task_id)
            if cur is not None:
                cur["progress"] = dict(prog)
                cur["updated_at"] = time.time()

    def _bg_package_worker() -> None:
        try:
            res = run_batch_filter_and_package(
                job_ids=clean_ids,
                realism_preset=eff_preset,
                realism_strength=eff_strength,
                overwrite_originals=eff_overwrite,
                output_mode=eff_mode,
                bundle_name=req.bundle_name,
                include_prompt_csv=req.include_prompt_csv,
                max_workers=4,
                cancel_event=cancel_ev,
                progress_cb=_on_progress,
            )
            final_status = "cancelled" if res.get("status") == "cancelled" else "completed"
            with _BATCH_PACKAGE_LOCK:
                cur = _BATCH_PACKAGE_TASKS.get(task_id)
                if cur is not None:
                    cur["status"] = final_status
                    cur["result"] = res
                    cur["error"] = None
                    cur["updated_at"] = time.time()
                    cur["finished_at"] = time.time()
                    if cur.get("progress"):
                        cur["progress"]["phase"] = final_status
        except Exception as exc:
            logger.exception("Batch filter & package task %s failed", task_id)
            with _BATCH_PACKAGE_LOCK:
                cur = _BATCH_PACKAGE_TASKS.get(task_id)
                if cur is not None:
                    cur["status"] = "failed"
                    cur["error"] = str(exc)
                    cur["updated_at"] = time.time()
                    cur["finished_at"] = time.time()
                    if cur.get("progress"):
                        cur["progress"]["phase"] = "failed"

    threading.Thread(
        target=_bg_package_worker,
        name=f"BatchPackage-{task_id}",
        daemon=True,
    ).start()
    return {"started": True, "task": snapshot}


@app.get("/api/jobs/batch-package/status")
def api_get_batch_package_status(
    task_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    with _BATCH_PACKAGE_LOCK:
        target: Optional[Dict[str, Any]] = None
        if task_id:
            found = _BATCH_PACKAGE_TASKS.get(task_id)
            target = _serialize_batch_task(found) if found else None
        elif _BATCH_PACKAGE_ORDER:
            latest_id = _BATCH_PACKAGE_ORDER[-1]
            found = _BATCH_PACKAGE_TASKS.get(latest_id)
            target = _serialize_batch_task(found) if found else None

        recent: List[Dict[str, Any]] = []
        for tid in reversed(_BATCH_PACKAGE_ORDER):
            item = _BATCH_PACKAGE_TASKS.get(tid)
            if item and item.get("status") in ("completed", "cancelled", "failed"):
                recent.append(_serialize_batch_task(item))
                if len(recent) >= 5:
                    break

    return {"task": target, "recent": recent}


@app.post("/api/jobs/batch-package/{task_id}/cancel")
def api_cancel_batch_package(task_id: str) -> Dict[str, Any]:
    with _BATCH_PACKAGE_LOCK:
        entry = _BATCH_PACKAGE_TASKS.get(task_id)
        if not entry:
            raise HTTPException(status_code=404, detail=f"Batch package task '{task_id}' not found.")
        cancel_ev = entry.get("cancel_event")
        if cancel_ev is not None:
            cancel_ev.set()
        entry["cancel_requested"] = True
        entry["updated_at"] = time.time()
        snapshot = _serialize_batch_task(entry)
    return {"cancelled": True, "task": snapshot}


@app.get("/api/jobs/batch-package/{task_id}/download")
def api_download_batch_package(task_id: str):
    with _BATCH_PACKAGE_LOCK:
        entry = _BATCH_PACKAGE_TASKS.get(task_id)
        if not entry:
            raise HTTPException(status_code=404, detail=f"Batch package task '{task_id}' not found.")
        res = entry.get("result") or {}
    if res.get("output_mode") != "zip":
        raise HTTPException(status_code=400, detail="Gói này được xuất ở chế độ thư mục, không phải file ZIP.")
    out_path = Path(str(res.get("output_path") or ""))
    if not out_path.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy file ZIP trên ổ cứng.")
    return FileResponse(
        path=str(out_path),
        media_type="application/zip",
        filename=out_path.name,
    )


@app.post("/api/jobs/batch-package/{task_id}/open-folder")
def api_open_batch_package_folder(task_id: str) -> Dict[str, Any]:
    with _BATCH_PACKAGE_LOCK:
        entry = _BATCH_PACKAGE_TASKS.get(task_id)
        if not entry:
            raise HTTPException(status_code=404, detail=f"Batch package task '{task_id}' not found.")
        res = entry.get("result") or {}
    out_path_str = str(res.get("output_path") or "").strip()
    if not out_path_str:
        raise HTTPException(status_code=404, detail="Chưa có đường dẫn đầu ra cho tiến trình này.")
    try:
        return open_path_in_os(Path(out_path_str))
    except ValueError as verr:
        raise HTTPException(status_code=404, detail=str(verr))


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: int) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    ensure_job_csv_synced_on_disk(job)
    return {"job": job}


@app.post("/api/jobs/sync-prompt-csv")
def api_sync_all_jobs_prompt_csv(req: SyncPromptCsvRequest) -> Dict[str, Any]:
    stats = sync_all_jobs_prompt_csv_policy(
        apply_category_defaults=req.apply_category_defaults
    )
    return {"ok": True, **stats}


class BulkQueueJobsRequest(BaseModel):
    tags: List[str] = Field(default_factory=list)
    category: str = "Models"
    target_count: int = Field(default=40, ge=1, le=500)
    model: str = "chrome-cdp/muse"
    aspect_ratio: str = "9:16"
    aspect_ratio_weights: Optional[Dict[str, Any]] = None
    export_image_format: str = "jpg"
    auto_map_tags: bool = False
    metadata_language: str = "English"
    metadata_export_mode: str = "csv"
    include_prompt_csv: Optional[bool] = None
    realism_mode: Optional[str] = "real_world"
    preferred_cdp_slot: int = Field(default=0, ge=0, le=MAX_CDP_SLOTS)
    reverse_prompt_config: Optional[Dict[str, Any]] = None
    skip_existing: bool = True
    max_jobs: int = Field(default=0, ge=0)
    auto_start: bool = True


class ResumeAllJobsRequest(BaseModel):
    job_ids: Optional[List[int]] = None
    only_yolo_auto: bool = True


def _create_single_job_from_request(
    req: CreateJobRequest,
    *,
    auto_register_category: bool = False,
) -> Dict[str, Any]:
    if not req.theme or not req.theme.strip():
        raise HTTPException(status_code=400, detail="Theme is required.")

    model_info = PROVIDER_MODELS.get(req.model)
    if not model_info:
        raise HTTPException(status_code=400, detail=f"Unknown model provider: {req.model}")

    ref_ids = list(req.reference_ids) if req.reference_mode != "prompt_only" else []
    if ref_ids and req.reference_mode != "ref_to_prompt" and not model_info.get("supports_reference_image", True):
        raise HTTPException(
            status_code=400,
            detail=f"Model '{model_info['label']}' does not support reference images.",
        )

    settings = db.get_settings(include_secrets=True)
    explicit_root = bool(req.export_root_dir and req.export_root_dir.strip())
    raw_root = (
        req.export_root_dir.strip()
        if explicit_root
        else str(settings.get("export_root_dir") or EXPORTS_DIR)
    )
    try:
        resolved_root = Path(raw_root).expanduser().resolve()
        if not resolved_root.exists():
            resolved_root.mkdir(parents=True, exist_ok=True)
        export_root = str(resolved_root)
    except (PermissionError, OSError) as exc:
        if explicit_root:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid export folder path '{raw_root}': {exc}",
            )
        EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
        export_root = str(EXPORTS_DIR)
        logger.warning(
            "Default export_root_dir '%s' not writable (%s); falling back to '%s'.",
            raw_root,
            exc,
            export_root,
        )
        db.update_settings({"export_root_dir": export_root})
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid export folder path '{raw_root}': {exc}",
        )

    if explicit_root:
        db.update_settings({"export_root_dir": export_root})

    settings_snapshot = db.get_settings(include_secrets=False)
    allowed_cats = normalize_picassy_categories(
        settings_snapshot.get("picassy_categories") or DEFAULT_PICASSY_CATEGORIES
    )
    clean_category = (req.category or "").strip()
    if clean_category:
        matched_cat = next((c for c in allowed_cats if c.lower() == clean_category.lower()), None)
        if not matched_cat:
            if auto_register_category:
                updated_cats = normalize_picassy_categories(allowed_cats + [clean_category])
                db.update_settings({"picassy_categories": updated_cats})
                matched_cat = clean_category
            else:
                raise HTTPException(
                    status_code=400,
                    detail=f"Category '{clean_category}' is not in configured Picassy categories: {', '.join(allowed_cats)}.",
                )
        clean_category = matched_cat

    try:
        clean_realism = normalize_realism_mode(
            req.realism_mode,
            default=get_recommended_realism_mode_for_category(
                clean_category, theme=req.theme
            ),
            strict=req.realism_mode is not None and bool(str(req.realism_mode).strip()),
        )
        clean_subject_focus = normalize_subject_focus(
            req.subject_focus, default="balanced", strict=True
        )
    except ValueError as verr:
        raise HTTPException(status_code=400, detail=str(verr))

    clean_focus_weights = normalize_subject_focus_weights(req.subject_focus_weights)
    ref_strength = normalize_reference_strength(req.reference_strength, default="balanced")
    carrier_ov = normalize_carrier_override(req.carrier_override, default="auto")

    effective_preset_id = (
        req.preset_id
        if req.preset_id
        else ("reference_adaptive" if req.reference_mode not in ("prompt_only", "ref_to_prompt") else "")
    )
    resolved_fixed, resolved_axes = resolve_axes_and_fixed(
        preset_id=effective_preset_id,
        fixed_elements=req.fixed_elements,
        variation_axes=req.variation_axes,
        reference_mode=req.reference_mode,
        reference_strength=ref_strength,
    )

    initial_count = (
        req.batch_size if req.run_mode == "continuous" else req.target_count
    )
    if req.run_mode == "continuous":
        initial_count = min(initial_count, req.session_cap)

    clean_ratio_weights = normalize_aspect_ratio_weights(
        req.aspect_ratio_weights,
        allowed_ratios=model_info.get("supported_aspect_ratios"),
    )
    effective_primary_ratio = (
        max(clean_ratio_weights.items(), key=lambda kv: kv[1])[0]
        if clean_ratio_weights
        else (req.aspect_ratio if req.aspect_ratio in ASPECT_RATIOS else "1:1")
    )

    try:
        planned_turns = plan_job_variations(
            theme=req.theme,
            count=initial_count,
            start_index=1,
            base_prompt=req.base_prompt,
            aspect_ratio=effective_primary_ratio,
            model=req.model,
            reference_mode=req.reference_mode,
            reference_strength=ref_strength,
            carrier_override=carrier_ov,
            reference_ids=ref_ids,
            cycle_references=req.cycle_references,
            preset_id=effective_preset_id,
            fixed_elements=resolved_fixed,
            variation_axes=resolved_axes,
            category=clean_category,
            realism_mode=clean_realism,
            subject_focus=clean_subject_focus,
            subject_focus_weights=clean_focus_weights,
            aspect_ratio_weights=clean_ratio_weights,
            reverse_prompt_config=(
                normalize_reverse_prompt_config(req.reverse_prompt_config)
                if req.reverse_prompt_config is not None or req.reference_mode == "ref_to_prompt"
                else None
            ),
        )
    except ValueError as verr:
        raise HTTPException(status_code=400, detail=str(verr))

    try:
        export_mode = normalize_metadata_export_mode(
            req.metadata_export_mode, default="csv", strict=False
        )
    except ValueError as verr:
        raise HTTPException(status_code=400, detail=str(verr))

    default_fmt = settings_snapshot.get("export_image_format") or "original"
    try:
        image_format = normalize_export_image_format(
            req.export_image_format if req.export_image_format is not None else default_fmt,
            default=default_fmt,
            strict=req.export_image_format is not None,
        )
    except ValueError as verr:
        raise HTTPException(status_code=400, detail=str(verr))

    default_fname_style = settings_snapshot.get("default_filename_style") or "picassy_slug"
    try:
        fname_style = normalize_filename_style(
            req.filename_style if req.filename_style is not None else default_fname_style,
            default=default_fname_style,
            strict=req.filename_style is not None,
        )
    except ValueError as verr:
        raise HTTPException(status_code=400, detail=str(verr))

    raw_pt = (req.primary_tag or "").strip() or req.theme.strip()
    clean_primary_tag = format_picassy_keyword(raw_pt) or raw_pt

    clean_inc_prompt = (
        bool(req.include_prompt_csv)
        if req.include_prompt_csv is not None
        else resolve_default_include_prompt_csv(
            clean_category,
            policy=settings_snapshot.get("default_include_prompt_policy"),
            prompt_csv_categories=settings_snapshot.get("prompt_csv_categories"),
        )
    )

    clean_subject_tags = [str(x).strip() for x in (req.subject_tags or []) if str(x or "").strip()]
    raw_td = str(req.tag_domain or "auto").strip().lower()
    clean_tag_domain = raw_td if raw_td in VALID_TAG_DOMAINS else "auto"
    clean_auto_map_tags = (
        bool(req.auto_map_tags)
        if req.auto_map_tags is not None
        else bool(settings_snapshot.get("tag_mapping_enabled", True))
    )
    clean_rev_cfg = (
        normalize_reverse_prompt_config(req.reverse_prompt_config)
        if req.reverse_prompt_config is not None or req.reference_mode == "ref_to_prompt"
        else {}
    )

    job = db.create_job(
        theme=req.theme,
        base_prompt=req.base_prompt,
        reference_mode=req.reference_mode,
        reference_strength=ref_strength,
        carrier_override=carrier_ov,
        realism_mode=clean_realism,
        subject_focus=clean_subject_focus,
        subject_focus_weights=clean_focus_weights,
        run_mode=req.run_mode,
        target_count=req.target_count,
        batch_size=req.batch_size,
        session_cap=req.session_cap,
        cycle_references=req.cycle_references,
        aspect_ratio=effective_primary_ratio,
        aspect_ratio_weights=clean_ratio_weights,
        metadata_language=req.metadata_language,
        metadata_export_mode=export_mode,
        include_prompt_csv=clean_inc_prompt,
        export_image_format=image_format,
        primary_tag=clean_primary_tag,
        subject_tags=clean_subject_tags,
        tag_domain=clean_tag_domain,
        auto_map_tags=clean_auto_map_tags,
        reverse_prompt_config=clean_rev_cfg,
        category=clean_category,
        filename_style=fname_style,
        preferred_cdp_slot=req.preferred_cdp_slot,
        caption_prompt=req.caption_prompt,
        use_ai_caption_prompt=req.use_ai_caption_prompt,
        optimize_prompt_english=req.optimize_prompt_english,
        model=req.model,
        export_root_dir=export_root,
        preset_id=effective_preset_id,
        fixed_elements=resolved_fixed,
        variation_axes=resolved_axes,
        reference_ids=ref_ids,
    )

    db.create_generations_bulk(job["id"], planned_turns)

    sync_job_manifest(job["id"], rewrite_all_sidecars=False)
    db.log_activity(
        f"Created image set #{job['id']} '{job['theme']}' ({len(planned_turns)} shots · tag='{clean_primary_tag}' · cat='{clean_category or 'Auto'}' · export={export_mode} · format={image_format}).",
        stage="PLANNER",
        job_id=job["id"],
    )

    if req.preferred_cdp_slot > 0:
        slot_statuses = list_cdp_slots_status(
            slots=normalize_cdp_slots(settings_snapshot.get("cdp_slots")),
            force=False,
        )
        target_st = next((s for s in slot_statuses if int(s["slot_id"]) == int(req.preferred_cdp_slot)), None)
        if target_st and target_st.get("connected") and not target_st.get("enabled"):
            _ensure_cdp_slot_enabled(req.preferred_cdp_slot)

    if req.auto_start:
        job = runner.enqueue_job(job["id"]) or db.get_job(job["id"])  # type: ignore
    else:
        job = db.get_job(job["id"])  # type: ignore

    return job


@app.post("/api/jobs")
def api_create_job(req: CreateJobRequest) -> Dict[str, Any]:
    return {"job": _create_single_job_from_request(req, auto_register_category=False)}


def _parse_tag_csv_bytes(raw_bytes: bytes) -> List[Dict[str, Any]]:
    import csv as _csv
    from io import StringIO as _StringIO

    if not raw_bytes:
        return []
    try:
        raw_text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raw_text = raw_bytes.decode("latin-1", errors="replace")

    rows = [r for r in _csv.reader(_StringIO(raw_text)) if any(str(c or "").strip() for c in r)]
    if not rows:
        return []
    max_cols = max(len(r) for r in rows)
    columns: List[Dict[str, Any]] = []
    if max_cols == 1:
        # Single-column CSV or plain newline list
        first_cell = str(rows[0][0] or "").strip()
        is_header = first_cell.lower() in (
            "tag", "tags", "tag_name", "name", "keyword", "keywords", "people", "topic", "theme",
        ) or (len(rows) > 1 and first_cell.islower() and " " not in first_cell)
        col_name = first_cell if is_header else "tags"
        data_rows = rows[1:] if is_header else rows
        seen: set[str] = set()
        vals: List[str] = []
        for r in data_rows:
            v = " ".join(str(r[0] or "").split()).strip()
            if v and v.lower() not in seen:
                seen.add(v.lower())
                vals.append(v)
        if vals:
            columns.append({"name": col_name, "tags": vals})
    else:
        headers = [str(rows[0][i] if i < len(rows[0]) else f"col_{i+1}").strip() or f"col_{i+1}" for i in range(max_cols)]
        for col_i in range(max_cols):
            seen = set()
            vals = []
            for r in rows[1:]:
                if col_i >= len(r):
                    continue
                v = " ".join(str(r[col_i] or "").split()).strip()
                if v and v.lower() not in seen:
                    seen.add(v.lower())
                    vals.append(v)
            if vals:
                columns.append({"name": headers[col_i], "tags": vals})
    return columns


def _get_existing_job_tag_keys() -> set[str]:
    existing: set[str] = set()
    for j in db.list_jobs(limit=1000, include_generations=False):
        if str(j.get("status") or "") not in ("completed", "completed_with_errors", "running", "paused"):
            continue
        t = str(j.get("theme") or "").strip().lower()
        pt = str(j.get("primary_tag") or "").strip().lower()
        if t:
            existing.add(t)
        if pt:
            existing.add(pt)
    return existing


@app.post("/api/jobs/parse-tag-csv")
async def api_parse_tag_csv(file: UploadFile = File(...)) -> Dict[str, Any]:
    raw_bytes = await file.read()
    columns = _parse_tag_csv_bytes(raw_bytes)
    existing_keys = sorted(_get_existing_job_tag_keys())
    return {
        "filename": str(file.filename or "tags.csv"),
        "columns": columns,
        "existing_tags_lower": existing_keys,
    }


@app.post("/api/jobs/bulk-queue")
def api_bulk_queue_jobs(req: BulkQueueJobsRequest) -> Dict[str, Any]:
    if not req.tags:
        raise HTTPException(status_code=400, detail="Provide at least one tag to queue.")
    if req.model not in PROVIDER_MODELS:
        raise HTTPException(status_code=400, detail=f"Unknown model provider: {req.model}")

    deduped_tags: List[str] = []
    seen_low: set[str] = set()
    for raw_t in req.tags:
        clean_t = " ".join(str(raw_t or "").split()).strip()
        if clean_t and clean_t.lower() not in seen_low:
            seen_low.add(clean_t.lower())
            deduped_tags.append(clean_t)

    existing_keys = _get_existing_job_tag_keys() if req.skip_existing else set()
    skipped_existing: List[str] = []
    to_create: List[str] = []
    for t in deduped_tags:
        if req.skip_existing and t.lower() in existing_keys:
            skipped_existing.append(t)
            continue
        to_create.append(t)
    if req.max_jobs > 0:
        to_create = to_create[: req.max_jobs]
    if not to_create:
        return {
            "created_count": 0,
            "skipped_existing": skipped_existing,
            "created_job_ids": [],
            "jobs": [],
        }

    base_rev = dict(DEFAULT_REVERSE_PROMPT_CONFIG)
    base_rev["auto_discover_refs"] = True
    base_rev["auto_discover_limit"] = 0
    base_rev["unique_ref_per_shot"] = True
    base_rev["auto_discover_curate"] = True
    if isinstance(req.reverse_prompt_config, dict):
        for k, v in req.reverse_prompt_config.items():
            if v is not None:
                base_rev[k] = v
    norm_rev = normalize_reverse_prompt_config(base_rev)
    norm_rev["auto_discover_refs"] = True
    norm_rev["auto_discover_query"] = ""

    created_ids: List[int] = []
    created_summaries: List[Dict[str, Any]] = []
    for tag in to_create:
        job_req = CreateJobRequest(
            theme=tag,
            primary_tag=tag,
            category=req.category.strip() or "Models",
            reference_mode="ref_to_prompt",
            cycle_references=False,
            target_count=req.target_count,
            model=req.model,
            aspect_ratio=req.aspect_ratio or "9:16",
            aspect_ratio_weights=req.aspect_ratio_weights,
            export_image_format=req.export_image_format or "jpg",
            metadata_language=req.metadata_language or "English",
            metadata_export_mode=req.metadata_export_mode or "csv",
            include_prompt_csv=req.include_prompt_csv,
            auto_map_tags=bool(req.auto_map_tags),
            realism_mode=req.realism_mode or "real_world",
            preferred_cdp_slot=req.preferred_cdp_slot,
            reverse_prompt_config=norm_rev,
            auto_start=req.auto_start,
        )
        created_job = _create_single_job_from_request(job_req, auto_register_category=True)
        created_ids.append(int(created_job["id"]))
        if len(created_summaries) < 30:
            compact = {k: v for k, v in created_job.items() if k != "generations"}
            created_summaries.append(compact)

    db.log_activity(
        f"YOLO Batch queued {len(created_ids)} job(s) ({req.target_count} shots/tag, cat='{req.category}', fmt={req.export_image_format}, 1-tag={'ON' if not req.auto_map_tags else 'OFF'}, skipped={len(skipped_existing)}).",
        stage="PLANNER",
    )
    return {
        "created_count": len(created_ids),
        "skipped_existing": skipped_existing,
        "created_job_ids": created_ids,
        "jobs": created_summaries,
    }


@app.post("/api/jobs/pause-all")
def api_pause_all_jobs() -> Dict[str, Any]:
    paused = runner.pause_all_running_jobs()
    return {"paused_count": len(paused), "paused_job_ids": paused}


@app.post("/api/jobs/resume-all")
def api_resume_all_jobs(req: Optional[ResumeAllJobsRequest] = None) -> Dict[str, Any]:
    resumed = runner.resume_all_paused_jobs(
        job_ids=(req.job_ids if req else None),
        only_yolo_auto=bool(req.only_yolo_auto if req else True),
    )
    return {"resumed_count": len(resumed), "resumed_job_ids": resumed}


@app.patch("/api/jobs/{job_id}")
def api_update_job(job_id: int, req: UpdateJobRequest) -> Dict[str, Any]:
    existing = db.get_job(job_id)
    if not existing:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    has_saved_images = any(
        (g.get("image_file") or g.get("image_path"))
        for g in (existing.get("generations") or [])
    )
    if "theme" in updates:
        clean_t = str(updates["theme"]).strip()
        if not clean_t:
            raise HTTPException(status_code=400, detail="Theme cannot be empty.")
        updates["theme"] = clean_t
        if not has_saved_images and "primary_tag" not in updates:
            updates["slug"] = slugify_theme(clean_t)

    if "tag_domain" in updates:
        td_val = str(updates["tag_domain"] or "auto").strip().lower()
        updates["tag_domain"] = td_val if td_val in VALID_TAG_DOMAINS else "auto"

    if "primary_tag" in updates:
        raw_pt_up = str(updates["primary_tag"]).strip()
        if not raw_pt_up:
            raise HTTPException(status_code=400, detail="Primary tag cannot be empty.")
        clean_pt = format_picassy_keyword(raw_pt_up) or raw_pt_up
        updates["primary_tag"] = clean_pt
        if not has_saved_images:
            updates["slug"] = slugify_theme(raw_pt_up)

    if "category" in updates:
        clean_cat = str(updates["category"]).strip()
        cur_settings_u = db.get_settings(include_secrets=False)
        if clean_cat:
            allowed_cats = normalize_picassy_categories(
                cur_settings_u.get("picassy_categories")
                or DEFAULT_PICASSY_CATEGORIES
            )
            matched = next((c for c in allowed_cats if c.lower() == clean_cat.lower()), None)
            if not matched:
                raise HTTPException(
                    status_code=400,
                    detail=f"Category '{clean_cat}' is not in configured Picassy categories.",
                )
            updates["category"] = matched
        else:
            updates["category"] = ""

        # If operator changed Category without explicitly passing include_prompt_csv,
        # auto-sync include_prompt_csv to the new Category's policy when previously on auto-default!
        if "include_prompt_csv" not in updates:
            old_cat = str(existing.get("category") or "").strip()
            old_default = resolve_default_include_prompt_csv(
                old_cat,
                policy=cur_settings_u.get("default_include_prompt_policy"),
                prompt_csv_categories=cur_settings_u.get("prompt_csv_categories"),
            )
            if bool(existing.get("include_prompt_csv")) == old_default:
                updates["include_prompt_csv"] = resolve_default_include_prompt_csv(
                    updates["category"],
                    policy=cur_settings_u.get("default_include_prompt_policy"),
                    prompt_csv_categories=cur_settings_u.get("prompt_csv_categories"),
                )

    if "filename_style" in updates:
        try:
            updates["filename_style"] = normalize_filename_style(
                updates["filename_style"], strict=True
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if "reference_strength" in updates:
        try:
            updates["reference_strength"] = normalize_reference_strength(
                updates["reference_strength"], strict=True
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if "carrier_override" in updates:
        try:
            updates["carrier_override"] = normalize_carrier_override(
                updates["carrier_override"], strict=True
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if "realism_mode" in updates:
        try:
            updates["realism_mode"] = normalize_realism_mode(
                updates["realism_mode"], strict=True
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if "subject_focus" in updates:
        try:
            updates["subject_focus"] = normalize_subject_focus(
                updates["subject_focus"], strict=True
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if "subject_focus_weights" in updates:
        updates["subject_focus_weights"] = normalize_subject_focus_weights(
            updates["subject_focus_weights"]
        )

    if "aspect_ratio_weights" in updates:
        target_model_info = PROVIDER_MODELS.get(
            str(updates.get("model") or existing.get("model") or "")
        )
        allowed_r = (
            target_model_info.get("supported_aspect_ratios")
            if target_model_info
            else None
        )
        norm_rw = normalize_aspect_ratio_weights(
            updates["aspect_ratio_weights"],
            allowed_ratios=allowed_r,
        )
        updates["aspect_ratio_weights"] = norm_rw
        if norm_rw and "aspect_ratio" not in updates:
            updates["aspect_ratio"] = max(norm_rw.items(), key=lambda kv: kv[1])[0]

    replan_unlocked_flag = bool(updates.pop("replan_unlocked", False))
    new_export_root = str(updates.pop("export_root_dir", "") or "").strip()

    if "preferred_cdp_slot" in updates:
        slot_num = int(updates["preferred_cdp_slot"])
        if slot_num < 0 or slot_num > MAX_CDP_SLOTS:
            raise HTTPException(status_code=400, detail=f"preferred_cdp_slot must be 0..{MAX_CDP_SLOTS}.")
        updates["preferred_cdp_slot"] = slot_num
        if slot_num > 0:
            slot_statuses = list_cdp_slots_status(force=False)
            target_st = next((s for s in slot_statuses if int(s["slot_id"]) == slot_num), None)
            if target_st and target_st.get("connected") and not target_st.get("enabled"):
                _ensure_cdp_slot_enabled(slot_num)

    if "metadata_export_mode" in updates:
        try:
            updates["metadata_export_mode"] = normalize_metadata_export_mode(
                updates["metadata_export_mode"], strict=True
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if "export_image_format" in updates:
        try:
            updates["export_image_format"] = normalize_export_image_format(
                updates["export_image_format"],
                strict=True,
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if any(k in updates for k in ("preset_id", "fixed_elements", "variation_axes", "reference_strength", "reference_mode")):
        effective_preset = str(
            updates["preset_id"]
            if "preset_id" in updates
            else (existing.get("preset_id") or "")
        )
        effective_ref_mode = str(
            updates.get("reference_mode") or existing.get("reference_mode") or "prompt_only"
        )
        effective_ref_strength = str(
            updates.get("reference_strength") or existing.get("reference_strength") or "balanced"
        )
        effective_fixed = (
            updates["fixed_elements"]
            if "fixed_elements" in updates
            else existing.get("fixed_elements")
        )
        effective_axes = (
            updates["variation_axes"]
            if "variation_axes" in updates
            else existing.get("variation_axes")
        )
        norm_fixed, norm_axes = resolve_axes_and_fixed(
            preset_id=effective_preset,
            fixed_elements=effective_fixed,
            variation_axes=effective_axes,
            reference_mode=effective_ref_mode,
            reference_strength=effective_ref_strength,
        )
        updates["fixed_elements"] = norm_fixed
        updates["variation_axes"] = norm_axes

    if "reference_mode" in updates and updates["reference_mode"] == "prompt_only":
        updates["reference_ids"] = []
    if "reverse_prompt_config" in updates:
        updates["reverse_prompt_config"] = normalize_reverse_prompt_config(
            updates["reverse_prompt_config"]
        )

    updated = db.update_job(job_id, **updates) or existing

    if new_export_root:
        try:
            resolved_root = str(Path(new_export_root).expanduser().resolve())
            cur_parent = str(Path(updated["export_dir"]).resolve().parent)
            if resolved_root != cur_parent:
                updated = relocate_job_export_dir(job_id, resolved_root) or updated
        except Exception as exc:
            logger.warning("Could not relocate job #%s folder: %s", job_id, exc)

    structural_replan_needed = replan_unlocked_flag or any(
        k in updates
        for k in (
            "target_count",
            "run_mode",
            "batch_size",
            "session_cap",
            "reference_mode",
            "reference_ids",
            "cycle_references",
            "model",
        )
    )

    if structural_replan_needed:
        db.clear_unlocked_planned_generations(job_id)
        refreshed = db.get_job(job_id) or updated
        kept_gens = refreshed.get("generations") or []
        desired_total = (
            min(int(refreshed["batch_size"]), int(refreshed["session_cap"]))
            if refreshed.get("run_mode") == "continuous"
            else int(refreshed["target_count"])
        )
        needed = max(0, desired_total - len(kept_gens))
        if needed > 0:
            next_index = (max((int(g["index_num"]) for g in kept_gens), default=0)) + 1
            existing_prompts = [g["prompt_final"] for g in kept_gens]
            new_turns = plan_job_variations(
                theme=refreshed["theme"],
                count=needed,
                start_index=next_index,
                base_prompt=refreshed.get("base_prompt") or "",
                aspect_ratio=refreshed.get("aspect_ratio") or "1:1",
                model=refreshed.get("model") or "chrome-cdp/gemini",
                reference_mode=refreshed.get("reference_mode") or "prompt_only",
                reference_strength=str(refreshed.get("reference_strength") or "balanced"),
                carrier_override=str(refreshed.get("carrier_override") or "auto"),
                reference_ids=refreshed.get("reference_ids") or [],
                cycle_references=bool(refreshed.get("cycle_references", True)),
                preset_id=refreshed.get("preset_id") or "",
                fixed_elements=refreshed.get("fixed_elements"),
                variation_axes=refreshed.get("variation_axes"),
                existing_prompts=existing_prompts,
                category=str(refreshed.get("category") or ""),
                realism_mode=refreshed.get("realism_mode"),
                subject_focus=str(refreshed.get("subject_focus") or "balanced"),
                subject_focus_weights=refreshed.get("subject_focus_weights"),
                aspect_ratio_weights=refreshed.get("aspect_ratio_weights"),
                reverse_prompt_config=refreshed.get("reverse_prompt_config"),
            )
            db.create_generations_bulk(job_id, new_turns)
        updated = db.get_job(job_id) or refreshed
    elif any(
        k in updates
        for k in (
            "theme",
            "base_prompt",
            "aspect_ratio",
            "aspect_ratio_weights",
            "preset_id",
            "fixed_elements",
            "variation_axes",
            "reference_strength",
            "carrier_override",
            "realism_mode",
            "category",
            "subject_focus",
            "subject_focus_weights",
        )
    ):
        job_fixed = updated.get("fixed_elements") or {}
        job_va = updated.get("variation_axes") or {}
        job_enabled = job_va.get("enabled_axes") or {}
        custom_label = str(job_va.get("custom_axis_label") or "Custom Variation")
        custom_label_2 = str(job_va.get("custom_axis_2_label") or "Secondary Variation")
        ref_str = str(updated.get("reference_strength") or "balanced")
        car_ov = str(updated.get("carrier_override") or "auto")
        job_cat = str(updated.get("category") or "")
        job_rm = updated.get("realism_mode")
        job_sf = str(updated.get("subject_focus") or "balanced")
        job_sfw = updated.get("subject_focus_weights")
        job_ar = str(updated.get("aspect_ratio") or "1:1")
        job_arw = updated.get("aspect_ratio_weights") or {}
        focus_changed = ("subject_focus" in updates) or ("subject_focus_weights" in updates)
        ratio_changed = ("aspect_ratio" in updates) or ("aspect_ratio_weights" in updates)
        unlocked_planned = [
            g
            for g in (updated.get("generations") or [])
            if g.get("status") == "planned" and not g.get("is_locked")
        ]
        recomputed_schedule = build_focus_tier_schedule(
            count=len(unlocked_planned),
            subject_focus=job_sf,
            weights=job_sfw,
            start_index=1,
        )
        recomputed_ratios = build_aspect_ratio_schedule(
            count=len(unlocked_planned),
            fallback_ratio=job_ar,
            weights=job_arw,
            start_index=1,
        )
        for u_pos, gen in enumerate(unlocked_planned):
            turn_axes = dict(gen.get("variation_axes") or {})
            turn_enabled = dict(job_enabled)
            turn_label = custom_label
            if focus_changed and u_pos < len(recomputed_schedule):
                target_tier = recomputed_schedule[u_pos]
                if target_tier == "balanced":
                    c_pool = job_va.get("compositions") or []
                    a_pool = job_va.get("camera_angles") or []
                    x_pool = job_va.get("custom_axis") or []
                    if c_pool:
                        turn_axes["composition"] = c_pool[u_pos % len(c_pool)]
                    if a_pool and turn_enabled.get("camera_angles", True):
                        turn_axes["camera_angle"] = a_pool[u_pos % len(a_pool)]
                    if x_pool and turn_enabled.get("custom_axis", False):
                        turn_axes["custom_axis"] = x_pool[u_pos % len(x_pool)]
                        turn_axes["custom_axis_label"] = custom_label
                    else:
                        turn_axes.pop("custom_axis", None)
                    turn_axes["focus_tier"] = "balanced"
                else:
                    turn_axes, turn_enabled, turn_label = _apply_focus_tier_axes_override(
                        turn_axes=turn_axes,
                        enabled_axes=turn_enabled,
                        focus_tier=target_tier,
                        theme=updated["theme"],
                        category=job_cat,
                        step=u_pos,
                    )
            else:
                target_tier = str(turn_axes.get("focus_tier") or job_sf or "balanced")
                if target_tier == "weighted_mix":
                    target_tier = "hero_spotlight"
                if custom_label and "custom_axis" in turn_axes and target_tier == "balanced":
                    turn_axes["custom_axis_label"] = custom_label
                elif target_tier != "balanced" and turn_axes.get("custom_axis_label"):
                    turn_label = str(turn_axes["custom_axis_label"])

            shot_ratio = (
                recomputed_ratios[u_pos]
                if (ratio_changed or not gen.get("aspect_ratio")) and u_pos < len(recomputed_ratios)
                else str(gen.get("aspect_ratio") or job_ar)
            )
            turn_axes["aspect_ratio"] = shot_ratio
            if custom_label_2 and "custom_axis_2" in turn_axes:
                turn_axes["custom_axis_2_label"] = custom_label_2

            new_prompt = compose_prompt_from_axes(
                theme=updated["theme"],
                base_prompt=updated.get("base_prompt") or "",
                aspect_ratio=shot_ratio,
                fixed_elements=job_fixed,
                turn_axes=turn_axes,
                has_reference=bool(gen.get("reference_id")),
                reference_reused=False,
                reference_strength=ref_str,
                carrier_override=car_ov,
                variation_number=int(gen["index_num"]),
                enabled_axes=turn_enabled,
                custom_axis_label=turn_label,
                custom_axis_2_label=custom_label_2,
                category=job_cat,
                realism_mode=job_rm,
                subject_focus=target_tier,
            )
            db.update_generation(
                gen["id"],
                aspect_ratio=shot_ratio,
                fixed_elements=job_fixed,
                variation_axes=turn_axes,
                prompt_final=new_prompt,
            )
        updated = db.get_job(job_id) or updated

    # If the user switched to 'csv' mode and any completed images lack metadata,
    # automatically synthesize Picassy Title, Description & Alt Text before syncing `pin-import.csv`.
    if updated.get("metadata_export_mode") == "csv":
        needs_refresh = False
        for gen in updated.get("generations") or []:
            if gen.get("image_file") or gen.get("image_path"):
                if not gen.get("title") or not gen.get("description") or not gen.get("alt_text"):
                    try:
                        meta = write_generation_metadata(
                            job=updated,
                            generation=gen,
                            use_browser_turn=False,
                        )
                        db.update_generation(
                            gen["id"],
                            title=meta["title"],
                            caption=meta.get("caption") or meta["title"],
                            description=meta["description"],
                            alt_text=meta.get("alt_text") or "",
                            hashtags="",
                            tags=meta.get("tags") or "",
                        )
                        needs_refresh = True
                    except Exception:
                        pass
        if needs_refresh:
            updated = db.get_job(job_id) or updated

    sync_job_manifest(job_id, job=updated)
    return {"job": db.get_job(job_id)}


class MapJobTagsRequest(BaseModel):
    overwrite_existing: bool = True
    max_tags: Optional[int] = Field(default=None, ge=1, le=10)
    keep_primary: Optional[bool] = None


@app.get("/api/tags/taxonomy")
def api_get_tag_taxonomy() -> Dict[str, Any]:
    s = db.get_settings(include_secrets=False)
    return {
        "taxonomy": get_tag_taxonomy_stats(),
        "domains": TAG_DOMAIN_OPTIONS,
        "settings": {
            "tag_mapping_enabled": bool(s.get("tag_mapping_enabled", True)),
            "tag_mapping_max_tags": int(s.get("tag_mapping_max_tags") or 5),
            "tag_mapping_keep_primary": bool(s.get("tag_mapping_keep_primary", True)),
            "tag_mapping_ai_rerank": bool(s.get("tag_mapping_ai_rerank", True)),
        },
    }


@app.get("/api/tags/search")
def api_search_taxonomy_tags(
    q: str = Query(default=""),
    domain: str = Query(default="all"),
    kind: str = Query(default="all"),
    limit: int = Query(default=20, ge=1, le=60),
) -> Dict[str, Any]:
    return {
        "tags": search_taxonomy_tags(
            query=q,
            domain=domain,
            kind=kind,
            limit=limit,
        ),
        "domains": TAG_DOMAIN_OPTIONS,
    }


@app.post("/api/tags/taxonomy/upload")
async def api_upload_tag_taxonomy(file: UploadFile = File(...)) -> Dict[str, Any]:
    raw_bytes = await file.read()
    try:
        stats = save_uploaded_tag_taxonomy_csv(raw_bytes)
    except ValueError as verr:
        raise HTTPException(status_code=400, detail=str(verr))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to save tag taxonomy CSV: {exc}")
    db.log_activity(
        f"Uploaded tag taxonomy CSV '{file.filename}': {stats['clean_tags']} usable tags ({stats['filtered_noise']} noise filtered).",
        stage="SETTINGS",
    )
    return {"taxonomy": stats}


@app.post("/api/jobs/{job_id}/map-tags")
def api_map_job_tags(
    job_id: int,
    req: Optional[MapJobTagsRequest] = None,
) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    eff_req = req or MapJobTagsRequest()
    settings = db.get_settings(include_secrets=False)
    eff_max = int(eff_req.max_tags or settings.get("tag_mapping_max_tags") or 5)
    eff_keep = (
        bool(eff_req.keep_primary)
        if eff_req.keep_primary is not None
        else bool(settings.get("tag_mapping_keep_primary", True))
    )

    mapped_count = 0
    sample: List[Dict[str, Any]] = []
    for gen in job.get("generations") or []:
        existing_tags = str(gen.get("tags") or "").strip()
        if existing_tags and not eff_req.overwrite_existing:
            continue
        mapped = map_tags_for_generation(
            job,
            gen,
            settings=settings,
            max_tags=eff_max,
            keep_primary=eff_keep,
        )
        if mapped:
            db.update_generation(int(gen["id"]), tags=mapped)
            mapped_count += 1
            if len(sample) < 6:
                sample.append({"index_num": int(gen["index_num"]), "tags": mapped})

    sync_job_manifest(job_id, rewrite_all_sidecars=False)
    return {
        "job": db.get_job(job_id),
        "mapped_count": mapped_count,
        "auto_map_tags": should_job_auto_map_tags(job, settings),
        "sample": sample,
    }


@app.post("/api/jobs/{job_id}/metadata/regenerate")
def api_regenerate_job_metadata(
    job_id: int,
    req: RetryMetadataRequest,
) -> Dict[str, Any]:
    job = runner.regenerate_all_job_metadata(
        job_id=job_id,
        use_browser_turn=req.use_browser_turn,
    )
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    return {"job": job}


@app.post("/api/jobs/{job_id}/remove-watermarks")
def api_remove_job_watermarks(job_id: int) -> Dict[str, Any]:
    res = remove_watermarks_for_job(job_id)
    if not res:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    return res


@app.post("/api/jobs/{job_id}/replan")
def api_replan_job(job_id: int) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")

    # Remove unlocked `planned` turns while preserving locked or completed turns
    db.clear_unlocked_planned_generations(job_id)
    refreshed = db.get_job(job_id) or job
    kept_gens = refreshed.get("generations") or []
    desired_total = (
        int(refreshed["batch_size"])
        if refreshed.get("run_mode") == "continuous"
        else int(refreshed["target_count"])
    )
    needed = max(1, desired_total - len(kept_gens))
    next_index = (max((int(g["index_num"]) for g in kept_gens), default=0)) + 1
    existing_prompts = [g["prompt_final"] for g in kept_gens]

    new_turns = plan_job_variations(
        theme=refreshed["theme"],
        count=needed,
        start_index=next_index,
        base_prompt=refreshed.get("base_prompt") or "",
        aspect_ratio=refreshed.get("aspect_ratio") or "1:1",
        model=refreshed.get("model") or "chrome-cdp/gemini",
        reference_mode=refreshed.get("reference_mode") or "prompt_only",
        reference_strength=refreshed.get("reference_strength") or "balanced",
        carrier_override=str(refreshed.get("carrier_override") or "auto"),
        reference_ids=refreshed.get("reference_ids") or [],
        cycle_references=bool(refreshed.get("cycle_references", True)),
        preset_id=refreshed.get("preset_id") or "",
        fixed_elements=refreshed.get("fixed_elements"),
        variation_axes=refreshed.get("variation_axes"),
        existing_prompts=existing_prompts,
        category=str(refreshed.get("category") or ""),
        realism_mode=refreshed.get("realism_mode"),
        subject_focus=str(refreshed.get("subject_focus") or "balanced"),
        subject_focus_weights=refreshed.get("subject_focus_weights"),
        aspect_ratio_weights=refreshed.get("aspect_ratio_weights"),
        reverse_prompt_config=refreshed.get("reverse_prompt_config"),
    )

    db.create_generations_bulk(job_id, new_turns)

    sync_job_manifest(job_id, rewrite_all_sidecars=False)
    return {"job": db.get_job(job_id)}


class RewritePromptsRequest(BaseModel):
    use_browser_turn: bool = True
    chunk_size: int = Field(default=15, ge=5, le=25)


_REVERSE_TASKS_LOCK = threading.Lock()
_REVERSE_TASKS: Dict[int, Dict[str, Any]] = {}


class ReversePromptsRequest(BaseModel):
    force_extract: bool = False
    re_mutate_only: bool = False
    chunk_size: int = Field(default=12, ge=1, le=20)


@app.post("/api/jobs/{job_id}/reverse-prompts")
def api_reverse_job_prompts(
    job_id: int,
    req: Optional[ReversePromptsRequest] = None,
) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    eff_req = req or ReversePromptsRequest()
    with _REVERSE_TASKS_LOCK:
        cur = _REVERSE_TASKS.get(job_id)
        if cur and cur.get("running"):
            return {"started": False, "running": True, "job": job, "result": None, "error": None}
        _REVERSE_TASKS[job_id] = {"running": True, "result": None, "error": None}

    def _bg_worker() -> None:
        try:
            busy = _get_busy_cdp_slots()
            cur_job = db.get_job(job_id) or {}
            pref_slot = int(cur_job.get("active_cdp_slot") or cur_job.get("preferred_cdp_slot") or 0)
            target_port = get_preferred_online_cdp_port(
                preferred_slot=pref_slot,
                busy_slots=busy if pref_slot == 0 else None,
            )
            res = build_job_reverse_prompts(
                job_id=job_id,
                force_extract=eff_req.force_extract,
                re_mutate_only=eff_req.re_mutate_only,
                chunk_size=eff_req.chunk_size,
                cdp_port=target_port,
            )
            with _REVERSE_TASKS_LOCK:
                _REVERSE_TASKS[job_id] = {"running": False, "result": res, "error": None}
        except Exception as exc:
            logger.exception("Reverse prompt background task failed for job #%s", job_id)
            with _REVERSE_TASKS_LOCK:
                _REVERSE_TASKS[job_id] = {"running": False, "result": None, "error": str(exc)}

    threading.Thread(target=_bg_worker, name=f"ReversePromptJob{job_id}", daemon=True).start()
    return {"started": True, "running": True, "job": db.get_job(job_id)}


@app.get("/api/jobs/{job_id}/reverse-prompts/status")
def api_reverse_job_prompts_status(job_id: int) -> Dict[str, Any]:
    with _REVERSE_TASKS_LOCK:
        st = dict(_REVERSE_TASKS.get(job_id) or {"running": False, "result": None, "error": None})
    return st


@app.post("/api/jobs/{job_id}/rewrite-prompts")
def api_rewrite_job_prompts(
    job_id: int,
    req: Optional[RewritePromptsRequest] = None,
) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    eff_req = req or RewritePromptsRequest()
    settings = db.get_settings(include_secrets=True)
    res = rewrite_job_prompts_narrative(
        job,
        job.get("generations") or [],
        settings=settings,
        use_browser_turn=eff_req.use_browser_turn,
        chunk_size=eff_req.chunk_size,
    )
    rewritten_map = res.get("rewritten") or {}
    for gen_id, new_prompt in rewritten_map.items():
        db.update_generation(int(gen_id), prompt_final=new_prompt)
    if rewritten_map:
        sync_job_manifest(job_id, rewrite_all_sidecars=False)
    return {
        "job": db.get_job(job_id),
        "rewritten_count": int(res.get("rewritten_count") or 0),
        "total_candidates": int(res.get("total_candidates") or 0),
        "source": str(res.get("source") or "none"),
        "errors": res.get("errors") or [],
    }


@app.post("/api/jobs/{job_id}/generations")
def api_add_generation(job_id: int, req: AddGenerationRequest) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")

    gens = job.get("generations") or []
    next_idx = (max((int(g["index_num"]) for g in gens), default=0)) + 1

    if req.prompt_final and req.prompt_final.strip():
        prompt_final = req.prompt_final.strip()
        turn_axes = req.variation_axes or {}
        fixed_el = job.get("fixed_elements") or {}
        ref_id = req.reference_id
    else:
        planned = plan_job_variations(
            theme=job["theme"],
            count=1,
            start_index=next_idx,
            base_prompt=job.get("base_prompt") or "",
            aspect_ratio=job.get("aspect_ratio") or "1:1",
            model=job.get("model") or "chrome-cdp/gemini",
            reference_mode=job.get("reference_mode") or "prompt_only",
            reference_strength=job.get("reference_strength") or "balanced",
            carrier_override=str(job.get("carrier_override") or "auto"),
            reference_ids=[req.reference_id] if req.reference_id else (job.get("reference_ids") or []),
            cycle_references=True,
            preset_id=job.get("preset_id") or "",
            fixed_elements=job.get("fixed_elements"),
            variation_axes=job.get("variation_axes"),
            existing_prompts=[g["prompt_final"] for g in gens],
            category=str(job.get("category") or ""),
            realism_mode=job.get("realism_mode"),
            subject_focus=str(job.get("subject_focus") or "balanced"),
            subject_focus_weights=job.get("subject_focus_weights"),
            aspect_ratio_weights=job.get("aspect_ratio_weights"),
            reverse_prompt_config=job.get("reverse_prompt_config"),
        )[0]
        prompt_final = planned["prompt_final"]
        turn_axes = planned["variation_axes"]
        fixed_el = planned["fixed_elements"]
        ref_id = req.reference_id if req.reference_id is not None else planned["reference_id"]
        shot_ratio = planned.get("aspect_ratio") or (job.get("aspect_ratio") or "1:1")
    shot_ratio_final = shot_ratio if not (req.prompt_final and req.prompt_final.strip()) else (job.get("aspect_ratio") or "1:1")

    db.create_generation(
        job_id=job_id,
        index_num=next_idx,
        prompt_final=prompt_final,
        model=job.get("model") or "chrome-cdp/gemini",
        reference_id=ref_id,
        fixed_elements=fixed_el,
        variation_axes=turn_axes,
        aspect_ratio=shot_ratio_final,
        is_locked=False,
        status="planned",
    )
    sync_job_manifest(job_id)
    return {"job": db.get_job(job_id)}


@app.delete("/api/jobs/{job_id}")
def api_delete_job(
    job_id: int,
    delete_files: bool = Query(default=False),
) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    runner.cancel_job(job_id)
    if delete_files and job.get("export_dir"):
        exp_path = Path(job["export_dir"]).expanduser().resolve()
        settings = db.get_settings(include_secrets=False)
        configured_root = str(settings.get("export_root_dir") or "").strip()
        protected_roots = {EXPORTS_DIR.resolve(), BASE_DIR.resolve(), Path.home().resolve()}
        if configured_root:
            protected_roots.add(Path(configured_root).expanduser().resolve())
        if (
            exp_path.exists()
            and exp_path.is_dir()
            and exp_path not in protected_roots
            and exp_path.parent != exp_path
        ):
            shutil.rmtree(exp_path, ignore_errors=True)
    db.delete_job(job_id)
    return {"deleted": True, "id": job_id}


# =============================================================================
# Job Execution Control Endpoints (Start / Pause / Resume / Cancel / Retry)
# =============================================================================
@app.post("/api/jobs/{job_id}/start")
def api_start_job(job_id: int) -> Dict[str, Any]:
    job = runner.enqueue_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    return {"job": job}


@app.post("/api/jobs/{job_id}/pause")
def api_pause_job(job_id: int) -> Dict[str, Any]:
    job = runner.pause_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    return {"job": job}


@app.post("/api/jobs/{job_id}/resume")
def api_resume_job(job_id: int) -> Dict[str, Any]:
    job = runner.resume_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    return {"job": job}


@app.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: int) -> Dict[str, Any]:
    job = runner.cancel_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    return {"job": job}


@app.post("/api/jobs/{job_id}/retry-failed")
def api_retry_failed(job_id: int) -> Dict[str, Any]:
    job = runner.retry_failed_turns(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    return {"job": job}


# =============================================================================
# Individual Generation & Metadata Endpoints
# =============================================================================
@app.patch("/api/generations/{gen_id}")
def api_update_generation(gen_id: int, req: UpdateGenerationRequest) -> Dict[str, Any]:
    gen = db.get_generation(gen_id)
    if not gen:
        raise HTTPException(status_code=404, detail=f"Generation #{gen_id} not found.")
    job = db.get_job(gen["job_id"])
    if not job:
        raise HTTPException(status_code=404, detail="Parent job not found.")

    updates: Dict[str, Any] = {}
    if req.clear_reference:
        updates["reference_id"] = None
    elif req.reference_id is not None:
        updates["reference_id"] = req.reference_id

    if req.is_locked is not None:
        updates["is_locked"] = req.is_locked
    if req.is_peak is not None:
        updates["is_peak"] = req.is_peak
    if req.title is not None:
        updates["title"] = req.title.strip()
    if req.caption is not None:
        updates["caption"] = req.caption.strip()
    if req.description is not None:
        updates["description"] = req.description.strip()
    if req.alt_text is not None:
        updates["alt_text"] = req.alt_text.strip()
    if req.hashtags is not None:
        updates["hashtags"] = req.hashtags.strip()
    if req.tags is not None:
        updates["tags"] = " ".join(req.tags.split()).strip(" ,;")
    if req.fixed_elements is not None:
        updates["fixed_elements"] = req.fixed_elements
    if req.variation_axes is not None:
        updates["variation_axes"] = req.variation_axes
    if req.aspect_ratio is not None:
        clean_ratio = req.aspect_ratio.strip()
        if clean_ratio not in ASPECT_RATIOS:
            raise HTTPException(status_code=400, detail=f"Unsupported aspect_ratio '{clean_ratio}'.")
        updates["aspect_ratio"] = clean_ratio
        merged_axes = dict(updates.get("variation_axes") or gen.get("variation_axes") or {})
        merged_axes["aspect_ratio"] = clean_ratio
        updates["variation_axes"] = merged_axes

    if req.prompt_final is not None:
        clean_pf = req.prompt_final.strip()
        updates["prompt_final"] = clean_pf
        # Auto-lock manually edited prompts so later job-level tweaks never overwrite operator edits
        if req.is_locked is None and clean_pf != (gen.get("prompt_final") or "").strip():
            updates["is_locked"] = True
    elif (
        req.variation_axes is not None
        or req.clear_reference
        or req.reference_id is not None
        or req.aspect_ratio is not None
    ):
        # Always rebuild prompt_final when the operator explicitly edits this shot's axes, ratio, or reference (even if locked!)
        ref_id = updates.get("reference_id", gen.get("reference_id"))
        turn_axes = updates.get("variation_axes") or gen.get("variation_axes") or {}
        eff_shot_ratio = str(
            updates.get("aspect_ratio")
            or gen.get("aspect_ratio")
            or turn_axes.get("aspect_ratio")
            or job.get("aspect_ratio")
            or "1:1"
        )
        job_va = job.get("variation_axes") or {}
        updates["prompt_final"] = compose_prompt_from_axes(
            theme=job["theme"],
            base_prompt=job.get("base_prompt") or "",
            aspect_ratio=eff_shot_ratio,
            fixed_elements=req.fixed_elements or gen.get("fixed_elements") or job.get("fixed_elements") or {},
            turn_axes=turn_axes,
            has_reference=bool(ref_id),
            reference_reused=False,
            reference_strength=str(job.get("reference_strength") or "balanced"),
            carrier_override=str(job.get("carrier_override") or "auto"),
            variation_number=int(gen["index_num"]),
            enabled_axes=job_va.get("enabled_axes"),
            custom_axis_label=str(turn_axes.get("custom_axis_label") or job_va.get("custom_axis_label") or "Custom Variation"),
            custom_axis_2_label=str(turn_axes.get("custom_axis_2_label") or job_va.get("custom_axis_2_label") or "Secondary Variation"),
            category=str(job.get("category") or ""),
            realism_mode=job.get("realism_mode"),
            subject_focus=str(
                turn_axes.get("focus_tier") or job.get("subject_focus") or "balanced"
            ),
        )

    # If title and description are both provided on a metadata_pending item, mark it completed
    if (
        gen["status"] == "metadata_pending"
        and (updates.get("title") or gen.get("title"))
        and (updates.get("description") or gen.get("description"))
    ):
        updates["status"] = "completed"
        updates["error"] = ""

    updated_gen = db.update_generation(gen_id, **updates)
    sync_generation_and_manifest(job["id"], gen_id, force_manifest=True)
    return {
        "generation": updated_gen,
        "job": db.get_job(job["id"]),
    }


@app.delete("/api/generations/{gen_id}")
def api_delete_generation(gen_id: int) -> Dict[str, Any]:
    gen = db.get_generation(gen_id)
    if not gen:
        raise HTTPException(status_code=404, detail=f"Generation #{gen_id} not found.")
    job_id = gen["job_id"]
    runner.notify_generation_deleted(gen_id)
    del_res = db.delete_generation_with_resequence(gen_id)
    if del_res:
        cleanup_and_resequence_after_delete_generation(job_id, del_res)
    return {"deleted": True, "job": db.get_job(job_id)}


@app.post("/api/jobs/{job_id}/generations/bulk-delete")
def api_bulk_delete_generations(
    job_id: int,
    req: BulkDeleteGenerationsRequest,
) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    clean_ids = [int(x) for x in (req.generation_ids or []) if int(x) > 0]
    if not clean_ids:
        return {"deleted": False, "deleted_count": 0, "job": job}
    for gid in clean_ids:
        runner.notify_generation_deleted(gid)
    del_res = db.delete_generations_bulk_with_resequence(job_id, clean_ids)
    deleted_count = 0
    if del_res:
        deleted_count = len(del_res.get("deleted_items") or [])
        cleanup_and_resequence_after_delete_generation(job_id, del_res)
    return {
        "deleted": deleted_count > 0,
        "deleted_count": deleted_count,
        "job": db.get_job(job_id),
    }


@app.post("/api/jobs/{job_id}/reconcile-folder")
def api_reconcile_job_folder(job_id: int) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job #{job_id} not found.")
    res = reconcile_job_export_folder(job_id)
    return res


@app.post("/api/generations/{gen_id}/skip")
def api_skip_generation(gen_id: int) -> Dict[str, Any]:
    gen = runner.skip_single_generation(gen_id)
    if not gen:
        raise HTTPException(status_code=404, detail=f"Generation #{gen_id} not found.")
    return {
        "generation": gen,
        "job": db.get_job(gen["job_id"]),
    }


@app.post("/api/generations/{gen_id}/retry")
def api_retry_generation(gen_id: int, req: RetryGenerationRequest) -> Dict[str, Any]:
    gen = runner.retry_single_generation(
        gen_id,
        mutate_axes=req.mutate_axes,
        strong_anti_clone=req.strong_anti_clone,
        reference_strength_override=req.reference_strength_override,
        drop_reference=req.drop_reference,
        reference_id=req.reference_id,
        prompt_final=req.prompt_final,
    )
    if not gen:
        raise HTTPException(status_code=404, detail=f"Generation #{gen_id} not found.")
    return {
        "generation": gen,
        "job": db.get_job(gen["job_id"]),
    }


@app.post("/api/generations/{gen_id}/metadata/retry")
def api_retry_metadata(gen_id: int, req: RetryMetadataRequest) -> Dict[str, Any]:
    gen = runner.retry_generation_metadata(gen_id, use_browser_turn=req.use_browser_turn)
    if not gen:
        raise HTTPException(status_code=404, detail=f"Generation #{gen_id} not found.")
    return {
        "generation": gen,
        "job": db.get_job(gen["job_id"]),
    }


def _decode_data_url_or_b64(raw_val: str) -> bytes:
    import base64

    clean = raw_val.strip()
    if "," in clean and clean.lower().startswith("data:"):
        clean = clean.split(",", 1)[1]
    return base64.b64decode(clean)


@app.post("/api/generations/{gen_id}/edit-image")
def api_edit_generation_image(
    gen_id: int,
    req: EditGenerationImageRequest,
) -> Dict[str, Any]:
    import base64

    gen = db.get_generation(gen_id)
    if not gen or not gen.get("image_path"):
        raise HTTPException(status_code=404, detail=f"Generated image #{gen_id} not found.")
    img_path = Path(gen["image_path"])
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Image file missing on disk.")

    try:
        working_bytes = (
            _decode_data_url_or_b64(req.source_base64)
            if req.source_base64
            else img_path.read_bytes()
        )
        op = (req.operation or "inpaint").strip().lower()

        if op == "force_star":
            res = remove_gemini_watermark_bytes(working_bytes, force=True)
            out_bytes = res["raw_bytes"]
            label = "Force-cleaned Gemini star watermark"
        elif op == "natural_grain":
            s_now = db.get_settings(include_secrets=False)
            eff_preset = normalize_realism_finish_preset(
                req.realism_preset or s_now.get("realism_finish_preset") or "natural_matte"
            )
            raw_st = (
                req.realism_strength
                if req.realism_strength is not None
                else s_now.get("realism_finish_strength")
            )
            try:
                eff_strength = max(0.25, min(1.8, float(raw_st if raw_st is not None else 1.0)))
            except Exception:
                eff_strength = 1.0
            out_bytes = apply_natural_realism_finish_bytes(
                working_bytes,
                strength=eff_strength,
                preset=eff_preset,
            )
            label = f"Applied anti-AI realism filter ({eff_preset} · {eff_strength:.1f}x)"
        elif op == "trim":
            out_bytes = trim_image_edges_bytes(
                working_bytes,
                trim_percent=req.trim_percent,
                anchor=req.trim_anchor,
            )
            label = f"Trimmed {req.trim_percent:.1f}% ({req.trim_anchor})"
        elif op == "commit_base64":
            out_bytes = working_bytes
            label = "Saved edited image in Review Deck"
        else:
            mask_bytes = _decode_data_url_or_b64(req.mask_base64) if req.mask_base64 else None
            out_bytes = inpaint_image_bytes(
                working_bytes,
                mask_png_bytes=mask_bytes,
                boxes=req.boxes,
            )
            label = "Removed logo/watermark via Inpaint"

        if req.save_to_disk:
            saved = replace_generation_image_on_disk(
                gen_id,
                out_bytes,
                action_label=label,
            )
            if not saved:
                raise HTTPException(status_code=404, detail="Generation not found.")
            return {
                "saved": True,
                "generation": saved["generation"],
                "job": saved["job"],
            }

        info = inspect_image_bytes(out_bytes)
        b64_str = base64.b64encode(out_bytes).decode("ascii")
        return {
            "saved": False,
            "preview_data_url": f"data:{info['mime_type']};base64,{b64_str}",
            "width": info["width"],
            "height": info["height"],
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Image edit failed: {exc}")


# =============================================================================
# Export, Image Serving, Sidecar JSON, Caption TXT, Manifest & ZIP Endpoints
# =============================================================================
def _safe_header_filename(name: str, fallback: str = "download") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", (name or "").strip())
    return cleaned.strip("_") or fallback


@app.get("/api/generations/{gen_id}/image")
def api_get_generation_image(
    gen_id: int,
    download: bool = Query(default=False),
):
    gen = db.get_generation(gen_id)
    if not gen or (not gen.get("image_path") and not gen.get("image_file")):
        raise HTTPException(status_code=404, detail="Generated image not found.")

    img_path = Path(gen["image_path"]) if gen.get("image_path") else None
    if not img_path or not img_path.exists():
        img_file = str(gen.get("image_file") or "").strip()
        resolved_path: Optional[Path] = None
        if img_file and gen.get("job_id"):
            job = db.get_job(int(gen["job_id"]))
            if job:
                job_export_dir = Path(str(job.get("export_dir") or ""))
                candidates = [
                    job_export_dir / img_file,
                    EXPORTS_DIR / (job_export_dir.name or str(job.get("slug") or "")) / img_file,
                ]
                for cand in candidates:
                    if cand.exists() and cand.is_file():
                        resolved_path = cand
                        break
        if resolved_path is None:
            raise HTTPException(status_code=404, detail="Image file missing on disk.")
        img_path = resolved_path
        try:
            db.update_generation(gen_id, image_path=str(img_path))
        except Exception:
            pass

    headers = {}
    if download:
        safe_name = _safe_header_filename(img_path.name, fallback=f"image-{gen_id}.png")
        headers["Content-Disposition"] = f'attachment; filename="{safe_name}"'
    else:
        headers["Cache-Control"] = "public, max-age=86400"
    return FileResponse(
        str(img_path),
        media_type=gen.get("mime_type") or "image/jpeg",
        headers=headers,
    )


@app.get("/api/jobs/{job_id}/csv")
def api_download_job_csv(job_id: int):
    try:
        csv_bytes, csv_filename = get_or_build_job_csv_bytes(job_id)
    except ValueError as verr:
        raise HTTPException(status_code=404, detail=str(verr))
    safe_csv_name = _safe_header_filename(csv_filename, fallback="pin-import.csv")
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe_csv_name}"'},
    )


@app.get("/api/jobs/{job_id}/zip")
def api_download_job_zip(job_id: int):
    try:
        zip_path, zip_filename = build_job_zip_file(job_id)
    except ValueError as verr:
        raise HTTPException(status_code=404, detail=str(verr))
    return FileResponse(
        path=str(zip_path),
        media_type="application/zip",
        filename=zip_filename,
        background=BackgroundTask(lambda: zip_path.unlink(missing_ok=True)),
    )


@app.post("/api/jobs/{job_id}/open-folder")
def api_open_job_folder(job_id: int) -> Dict[str, Any]:
    try:
        return open_export_folder_in_os(job_id)
    except ValueError as verr:
        raise HTTPException(status_code=404, detail=str(verr))


@app.post("/api/system/pick-folder")
def api_pick_folder(req: PickFolderRequest) -> Dict[str, Any]:
    chosen = pick_folder_via_os_dialog()
    if not chosen:
        return {"cancelled": True, "path": None}
    if req.save_as_default:
        db.update_settings({"export_root_dir": chosen})
    updated_job = None
    if req.job_id:
        updated_job = relocate_job_export_dir(req.job_id, chosen)
    return {
        "cancelled": False,
        "path": chosen,
        "settings": db.get_settings(include_secrets=False),
        "job": updated_job,
    }


@app.post("/api/jobs/{job_id}/change-folder")
def api_change_job_folder(job_id: int, req: ChangeFolderRequest) -> Dict[str, Any]:
    if not req.export_root_dir or not req.export_root_dir.strip():
        raise HTTPException(status_code=400, detail="Enter a valid folder path.")
    try:
        resolved = str(Path(req.export_root_dir.strip()).expanduser().resolve())
        if req.save_as_default:
            db.update_settings({"export_root_dir": resolved})
        updated_job = relocate_job_export_dir(job_id, resolved)
        return {
            "job": updated_job,
            "settings": db.get_settings(include_secrets=False),
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not move export folder: {exc}")


# =============================================================================
# Settings, Logs & Workspace Reset
# =============================================================================
@app.get("/api/settings")
def api_get_settings() -> Dict[str, Any]:
    return {"settings": db.get_settings(include_secrets=False)}


@app.put("/api/settings")
def api_update_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    if "default_metadata_export_mode" in updates:
        try:
            updates["default_metadata_export_mode"] = normalize_metadata_export_mode(
                updates["default_metadata_export_mode"],
                strict=True,
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if "export_image_format" in updates:
        try:
            updates["export_image_format"] = normalize_export_image_format(
                updates["export_image_format"],
                strict=True,
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if "default_filename_style" in updates:
        try:
            updates["default_filename_style"] = normalize_filename_style(
                updates["default_filename_style"],
                strict=True,
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if "default_realism_mode" in updates:
        try:
            updates["default_realism_mode"] = normalize_realism_mode(
                updates["default_realism_mode"],
                strict=True,
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if "default_include_prompt_policy" in updates:
        try:
            updates["default_include_prompt_policy"] = normalize_include_prompt_policy(
                updates["default_include_prompt_policy"],
                strict=True,
            )
        except ValueError as verr:
            raise HTTPException(status_code=400, detail=str(verr))

    if "prompt_csv_categories" in updates:
        updates["prompt_csv_categories"] = normalize_prompt_csv_categories(
            updates["prompt_csv_categories"]
        )

    if "metadata_provider" in updates:
        mp = str(updates["metadata_provider"] or "").strip().lower()
        if mp not in METADATA_PROVIDERS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid metadata_provider. Expected one of: {', '.join(METADATA_PROVIDERS)}.",
            )
        updates["metadata_provider"] = mp

    if "reference_mode_profiles" in updates:
        updates["reference_mode_profiles"] = normalize_reference_mode_profiles(
            updates["reference_mode_profiles"]
        )

    if "metadata_vision_mode" in updates:
        mvm = str(updates["metadata_vision_mode"] or "").strip().lower()
        if mvm not in METADATA_VISION_MODES:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid metadata_vision_mode. Expected one of: {', '.join(METADATA_VISION_MODES)}.",
            )
        updates["metadata_vision_mode"] = mvm

    if "picassy_categories" in updates:
        updates["picassy_categories"] = normalize_picassy_categories(
            updates["picassy_categories"]
        )

    if "cdp_slots" in updates:
        updates["cdp_slots"] = normalize_cdp_slots(updates["cdp_slots"])

    if "allow_shared_job_multi_slot" in updates:
        updates["allow_shared_job_multi_slot"] = bool(updates["allow_shared_job_multi_slot"])

    if "realism_finish_preset" in updates:
        updates["realism_finish_preset"] = normalize_realism_finish_preset(
            updates["realism_finish_preset"]
        )
    if "realism_finish_strength" in updates:
        try:
            updates["realism_finish_strength"] = round(
                max(0.25, min(1.8, float(updates["realism_finish_strength"]))), 2
            )
        except Exception:
            updates["realism_finish_strength"] = 1.0

    if "pinterest_cdp_enabled" in updates:
        updates["pinterest_cdp_enabled"] = bool(updates["pinterest_cdp_enabled"])
    if "pinterest_cdp_port" in updates:
        try:
            p_val = int(updates["pinterest_cdp_port"])
            updates["pinterest_cdp_port"] = p_val if 9000 <= p_val <= 65000 else PINTEREST_CDP_PORT
        except Exception:
            updates["pinterest_cdp_port"] = PINTEREST_CDP_PORT
    if "pinterest_auto_curate_engine" in updates:
        eng = str(updates["pinterest_auto_curate_engine"] or "").strip().lower()
        updates["pinterest_auto_curate_engine"] = (
            eng if eng in PINTEREST_AUTO_CURATE_ENGINES else "muse_cdp"
        )

    if "tag_mapping_enabled" in updates:
        updates["tag_mapping_enabled"] = bool(updates["tag_mapping_enabled"])
    if "tag_mapping_keep_primary" in updates:
        updates["tag_mapping_keep_primary"] = bool(updates["tag_mapping_keep_primary"])
    if "tag_mapping_ai_rerank" in updates:
        updates["tag_mapping_ai_rerank"] = bool(updates["tag_mapping_ai_rerank"])
    if "tag_mapping_max_tags" in updates:
        try:
            updates["tag_mapping_max_tags"] = max(1, min(10, int(updates["tag_mapping_max_tags"])))
        except Exception:
            updates["tag_mapping_max_tags"] = 5

    if "export_root_dir" in updates and updates["export_root_dir"]:
        raw_dir = str(updates["export_root_dir"]).strip()
        try:
            resolved_dir = Path(raw_dir).expanduser().resolve()
            resolved_dir.mkdir(parents=True, exist_ok=True)
            updates["export_root_dir"] = str(resolved_dir)
            for j in db.list_jobs(limit=50, include_generations=False):
                if j["status"] == "planned" and j["counts"]["completed"] == 0:
                    relocate_job_export_dir(j["id"], str(resolved_dir))
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot create export folder '{raw_dir}': {exc}",
            )
    updated = db.update_settings(updates)
    if "prompt_csv_categories" in updates or "default_include_prompt_policy" in updates:
        try:
            sync_all_jobs_prompt_csv_policy(apply_category_defaults=False)
        except Exception:
            pass
    runner.wake_workers()
    return {"settings": updated}


@app.post("/api/metadata/test")
def api_test_metadata_writer(req: TestMetadataWriterRequest) -> Dict[str, Any]:
    try:
        return test_metadata_writer_sample(
            override_settings=req.settings_override,
            primary_tag=req.primary_tag,
            category=req.category,
            metadata_language=req.metadata_language,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Metadata writer test failed: {exc}")


@app.get("/api/logs")
def api_get_logs(
    job_id: Optional[int] = Query(default=None),
    limit: int = Query(default=150, ge=1, le=500),
) -> Dict[str, Any]:
    return {"logs": db.list_activity_logs(job_id=job_id, limit=limit)}


@app.post("/api/workspace/reset")
def api_reset_workspace(req: ResetWorkspaceRequest) -> Dict[str, Any]:
    for j in db.list_jobs(limit=100, include_generations=False):
        runner.cancel_job(j["id"])
    db.reset_workspace(clear_references=req.clear_references)
    if req.clear_references and REFERENCES_DIR.exists():
        for child in REFERENCES_DIR.iterdir():
            if child.is_file():
                child.unlink(missing_ok=True)
    if req.delete_exports and EXPORTS_DIR.exists():
        for child in EXPORTS_DIR.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
    return {"reset": True}


# =============================================================================
# Static Frontend Bundle Serving (Production)
# =============================================================================
FRONTEND_DIST = BASE_DIR / "frontend" / "dist"


@app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API route not found")
    candidate = FRONTEND_DIST / full_path
    if full_path and candidate.exists() and candidate.is_file():
        return FileResponse(
            str(candidate),
            headers={"Cache-Control": "no-cache"},
        )
    index_file = FRONTEND_DIST / "index.html"
    if not index_file.exists():
        return HTMLResponse("<h1>Frontend bundle not built. Run npm run build.</h1>", status_code=503)
    html_content = index_file.read_text(encoding="utf-8")
    return HTMLResponse(
        content=html_content,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
            "Clear-Site-Data": '"cache"',
        },
    )
