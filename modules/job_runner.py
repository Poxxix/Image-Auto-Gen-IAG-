from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional
from PIL import Image

from config import (
    CDP_PORT,
    DEFAULT_PICASSY_CATEGORIES,
    MAX_CDP_SLOTS,
    get_recommended_realism_mode_for_category,
    normalize_cdp_slots,
    normalize_export_image_format,
    normalize_metadata_export_mode,
    normalize_realism_mode,
    normalize_reference_strength,
)
from database.db_manager import db, now_iso
from modules.app_logging import logger
from modules.export_manager import (
    save_generated_image_atomically,
    sync_generation_and_manifest,
    sync_job_manifest,
)
from modules.image_providers import (
    ProviderAuthError,
    ProviderToolUnavailableError,
    ReferenceTooSimilarError,
    check_cdp_status,
    generate_image_for_turn,
    list_cdp_slots_status,
)
from modules.metadata_writer import write_batch_job_metadata, write_generation_metadata
from modules.reverse_prompt import (
    batch_mutate_pending_cached_turns,
    normalize_reverse_prompt_config,
    reverse_prompt_single_turn,
)
from modules.tag_mapper import build_vision_tag_vocabulary, should_job_auto_map_tags
from modules.prompt_planner import (
    compose_prompt_from_axes,
    mutate_generation_variation,
    plan_job_variations,
    resolve_ref_matched_aspect_ratio,
)
from modules.reference_sources import auto_discover_and_curate_references
from modules.reference_sources.image_utils import dhash_distance


class JobRunner:
    """
    4-Slot Parallel Execution Engine (Option 1 + Option 1A):
    - Runs up to 4 independent Jobs concurrently across isolated Chrome CDP slots (:9222..:9225)
    - Keeps 1 Job = 1 Slot so sequential dHash dedupe, continuity, and per-job pause isolation remain exact
    - Isolates ProviderAuthError to only the affected Job so healthy Jobs keep running
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._wake_cond = threading.Condition()
        self._wake_seq = 0
        self._slot_active_job: Dict[int, Optional[int]] = {}
        self._slot_active_gen: Dict[int, Optional[int]] = {}
        self._job_active_slots: Dict[int, set[int]] = {}
        self._job_phase0_locks: Dict[int, threading.Lock] = {}
        self._job_batch_mutate_locks: Dict[int, threading.Lock] = {}
        self._job_slot_backoff: Dict[tuple[int, int], float] = {}
        self._paused_jobs: set[int] = set()
        self._cancelled_jobs: set[int] = set()
        self._skipped_generations: set[int] = set()
        self._deferred_generations: set[int] = set()
        self._drop_ref_generations: set[int] = set()
        self._sim_failures: Dict[int, int] = {}
        self._slot_tool_fail_streak: Dict[int, int] = {}
        self._slot_page_fail_streak: Dict[int, int] = {}
        self._slot_turn0_fail_streak: Dict[int, int] = {}
        self._gen_tool_fail_counts: Dict[int, int] = {}
        self._gen_fail_counts: Dict[int, int] = {}
        self._slot_turns_since_recycle: Dict[int, int] = {}
        self._slot_recycle_next: Dict[int, bool] = {}
        self._stop_worker = False
        self._worker_threads: Dict[int, threading.Thread] = {}

    def start_worker(self) -> None:
        with self._lock:
            self._stop_worker = False
            for slot_id in range(1, MAX_CDP_SLOTS + 1):
                existing = self._worker_threads.get(slot_id)
                if existing and existing.is_alive():
                    continue
                t = threading.Thread(
                    target=self._slot_worker_loop,
                    args=(slot_id,),
                    name=f"StudioSlotWorker-{slot_id}",
                    daemon=True,
                )
                self._worker_threads[slot_id] = t
                t.start()

    def wake_workers(self) -> None:
        with self._wake_cond:
            self._wake_seq += 1
            self._wake_cond.notify_all()

    def get_slot_runtime_map(self) -> Dict[int, Dict[str, Any]]:
        with self._lock:
            out: Dict[int, Dict[str, Any]] = {}
            for sid in range(1, MAX_CDP_SLOTS + 1):
                out[sid] = {
                    "active_job_id": self._slot_active_job.get(sid),
                    "active_generation_id": self._slot_active_gen.get(sid),
                }
            return out

    def recover_interrupted_jobs(self) -> None:
        """
        Recovers jobs & generations that were mid-flight when the server last exited,
        preserving all completed images and metadata on disk and clearing stale slot claims.
        """
        jobs = db.list_jobs(limit=500)
        for job in jobs:
            job_id = job["id"]
            changed = False
            if int(job.get("active_cdp_slot") or 0) != 0:
                db.release_job_slot(job_id)
                changed = True
            for gen in job.get("generations") or []:
                if gen["status"] == "generating":
                    has_file = bool(
                        gen.get("image_path") and Path(gen["image_path"]).exists()
                    )
                    new_status = "metadata_pending" if has_file else "planned"
                    db.update_generation(
                        gen["id"],
                        status=new_status,
                        error="Interrupted by server restart.",
                    )
                    changed = True
            if job["status"] == "running":
                db.update_job(
                    job_id,
                    status="paused",
                    active_cdp_slot=0,
                    current_step="Recovered after application restart — click Resume to continue.",
                )
                changed = True
            if changed:
                sync_job_manifest(job_id)

    def _get_job_phase0_lock(self, job_id: int) -> threading.Lock:
        with self._lock:
            lk = self._job_phase0_locks.get(job_id)
            if lk is None:
                lk = threading.Lock()
                self._job_phase0_locks[job_id] = lk
            return lk

    def _get_job_batch_mutate_lock(self, job_id: int) -> threading.Lock:
        with self._lock:
            lk = self._job_batch_mutate_locks.get(job_id)
            if lk is None:
                lk = threading.Lock()
                self._job_batch_mutate_locks[job_id] = lk
            return lk

    def _other_active_slots_on_job(self, job_id: int, slot_id: int) -> set[int]:
        with self._lock:
            return {
                s for s in self._job_active_slots.get(job_id, set()) if s != slot_id
            }

    def _get_available_curate_ports_for_job(
        self, job_id: int, own_slot_id: int, own_port: int
    ) -> List[int]:
        ports = [int(own_port)] if own_port else []
        try:
            settings = db.get_settings(include_secrets=False)
            if not bool(settings.get("allow_shared_job_multi_slot", True)):
                return ports
            job = db.get_job(job_id) or {}
            if int(job.get("preferred_cdp_slot") or 0) > 0:
                return ports
            all_jobs = db.list_jobs(limit=25, include_generations=False)
            if any(
                str(j.get("status") or "") == "running" and int(j["id"]) != int(job_id)
                for j in all_jobs
            ):
                return ports
            slots = normalize_cdp_slots(settings.get("cdp_slots"))
            statuses = list_cdp_slots_status(slots=slots, force=False)
            with self._lock:
                slot_jobs = dict(self._slot_active_job)
            for st in statuses:
                if not (st.get("enabled", False) and st.get("connected")):
                    continue
                sid = int(st["slot_id"])
                p = int(st["port"])
                if sid == int(own_slot_id) or p <= 0 or p in ports:
                    continue
                assigned = slot_jobs.get(sid)
                if assigned is None or int(assigned) == int(job_id):
                    ports.append(p)
        except Exception:
            pass
        return ports

    def _clear_job_backoff(self, job_id: int) -> None:
        with self._lock:
            stale = [k for k in self._job_slot_backoff if k[0] == job_id]
            for k in stale:
                self._job_slot_backoff.pop(k, None)

    def enqueue_job(self, job_id: int) -> Optional[Dict[str, Any]]:
        job = db.get_job(job_id)
        if not job:
            return None
        with self._lock:
            self._paused_jobs.discard(job_id)
            self._cancelled_jobs.discard(job_id)
            stale = [k for k in self._job_slot_backoff if k[0] == job_id]
            for k in stale:
                self._job_slot_backoff.pop(k, None)
            for g in job.get("generations") or []:
                self._gen_tool_fail_counts.pop(int(g["id"]), None)

        gens = job.get("generations") or []
        planned = [g for g in gens if g["status"] == "planned"]
        if not planned and job.get("run_mode") == "continuous":
            self._append_continuous_wave(job)

        pref_slot = int(job.get("preferred_cdp_slot") or 0)
        step_msg = (
            f"Queued for Chrome Slot #{pref_slot}..."
            if pref_slot > 0
            else "Queued for next available Chrome Slot..."
        )
        db.update_job(
            job_id,
            status="running",
            error="",
            current_step=step_msg,
        )
        sync_job_manifest(job_id)
        self.wake_workers()
        return db.get_job(job_id)

    def pause_job(self, job_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            self._paused_jobs.add(job_id)
        db.update_job(
            job_id,
            status="paused",
            active_cdp_slot=0,
            current_step="Paused by operator. Completed images are safely saved.",
        )
        db.log_activity(f"Job #{job_id} paused by operator.", stage="RUNNER", job_id=job_id)
        sync_job_manifest(job_id)
        return db.get_job(job_id)

    def resume_job(self, job_id: int) -> Optional[Dict[str, Any]]:
        return self.enqueue_job(job_id)

    def pause_all_running_jobs(
        self,
        reason: str = "Paused all queued jobs by operator.",
        *,
        only_full_auto_pending_refs: bool = False,
        exclude_job_id: Optional[int] = None,
    ) -> List[int]:
        paused_ids: List[int] = []
        jobs = db.list_jobs(limit=500, include_generations=False)
        for j in jobs:
            jid = int(j["id"])
            if exclude_job_id is not None and jid == int(exclude_job_id):
                continue
            if str(j.get("status") or "") != "running":
                continue
            if only_full_auto_pending_refs:
                if str(j.get("reference_mode") or "") != "ref_to_prompt":
                    continue
                if list(j.get("reference_ids") or []):
                    continue
                rev_cfg = normalize_reverse_prompt_config(j.get("reverse_prompt_config"))
                if not bool(rev_cfg.get("auto_discover_refs")):
                    continue
            with self._lock:
                self._paused_jobs.add(jid)
            db.update_job(
                jid,
                status="paused",
                active_cdp_slot=0,
                current_step=reason,
            )
            paused_ids.append(jid)
        if paused_ids:
            db.log_activity(
                f"Paused {len(paused_ids)} queued job(s): {reason}",
                level="WARN",
                stage="RUNNER",
            )
        return paused_ids

    def resume_all_paused_jobs(
        self,
        *,
        job_ids: Optional[List[int]] = None,
        only_yolo_auto: bool = False,
        only_paused: bool = True,
    ) -> List[int]:
        resumed_ids: List[int] = []
        target_set = {int(x) for x in job_ids} if job_ids else None
        jobs = db.list_jobs(limit=500, include_generations=False)
        for j in reversed(jobs):
            jid = int(j["id"])
            if target_set is not None and jid not in target_set:
                continue
            j_status = str(j.get("status") or "")
            if target_set is None:
                if only_paused and j_status != "paused":
                    continue
                if not only_paused and j_status not in ("paused", "planned"):
                    continue
                if only_yolo_auto:
                    if str(j.get("reference_mode") or "") != "ref_to_prompt":
                        continue
                    rev_cfg = normalize_reverse_prompt_config(j.get("reverse_prompt_config"))
                    if not bool(rev_cfg.get("auto_discover_refs")):
                        continue
            elif j_status not in ("paused", "planned"):
                continue
            counts = j.get("counts") or {}
            if int(counts.get("planned") or 0) <= 0 and str(j.get("run_mode") or "") != "continuous":
                continue
            with self._lock:
                self._paused_jobs.discard(jid)
                self._cancelled_jobs.discard(jid)
                stale = [k for k in self._job_slot_backoff if k[0] == jid]
                for k in stale:
                    self._job_slot_backoff.pop(k, None)
            pref_slot = int(j.get("preferred_cdp_slot") or 0)
            step_msg = (
                f"Queued for Chrome Slot #{pref_slot}..."
                if pref_slot > 0
                else "Queued for next available Chrome Slot..."
            )
            db.update_job(jid, status="running", error="", current_step=step_msg)
            resumed_ids.append(jid)
        if resumed_ids:
            db.log_activity(
                f"Resumed {len(resumed_ids)} job(s) into queue.",
                stage="RUNNER",
            )
            self.wake_workers()
        return resumed_ids

    def cancel_job(self, job_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            self._cancelled_jobs.add(job_id)
            self._paused_jobs.discard(job_id)
        job = db.get_job(job_id)
        if not job:
            return None
        for gen in job.get("generations") or []:
            if gen["status"] in ("planned", "generating"):
                has_img = bool(gen.get("image_path") and Path(gen["image_path"]).exists())
                if not has_img:
                    db.update_generation(
                        gen["id"],
                        status="cancelled",
                        error="Cancelled by operator.",
                    )
        db.update_job(
            job_id,
            status="cancelled",
            active_cdp_slot=0,
            current_step="Cancelled remaining planned turns. Completed images are preserved.",
        )
        db.log_activity(
            f"Job #{job_id} cancelled remaining turns.",
            stage="RUNNER",
            job_id=job_id,
        )
        sync_job_manifest(job_id)
        return db.get_job(job_id)

    def retry_failed_turns(self, job_id: int) -> Optional[Dict[str, Any]]:
        job = db.get_job(job_id)
        if not job:
            return None
        retried = 0
        for gen in job.get("generations") or []:
            if gen["status"] in ("failed", "cancelled"):
                with self._lock:
                    self._skipped_generations.discard(gen["id"])
                    self._deferred_generations.discard(gen["id"])
                    self._drop_ref_generations.discard(gen["id"])
                    self._sim_failures.pop(gen["id"], None)
                    self._gen_fail_counts.pop(gen["id"], None)
                db.update_generation(gen["id"], status="planned", error="")
                retried += 1
        if retried > 0:
            self._clear_job_backoff(job_id)
            db.log_activity(
                f"Queued {retried} failed/cancelled turn(s) for retry.",
                stage="RUNNER",
                job_id=job_id,
            )
            return self.enqueue_job(job_id)
        return db.get_job(job_id)

    def retry_single_generation(
        self,
        generation_id: int,
        mutate_axes: bool = False,
        strong_anti_clone: bool = False,
        reference_strength_override: Optional[str] = None,
        drop_reference: bool = False,
        reference_id: Optional[int] = None,
        prompt_final: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        gen = db.get_generation(generation_id)
        if not gen:
            return None
        job_id = gen["job_id"]
        job = db.get_job(job_id)
        if not job:
            return None

        eff_ref_id = gen.get("reference_id")
        if drop_reference:
            eff_ref_id = None
        elif reference_id is not None:
            eff_ref_id = int(reference_id) if int(reference_id) > 0 else None

        eff_strength = normalize_reference_strength(
            reference_strength_override,
            default=str(job.get("reference_strength") or "balanced"),
        )

        updates: Dict[str, Any] = {
            "status": "planned",
            "error": "",
            "duplicate_warning": "",
            "reference_id": eff_ref_id,
        }

        if prompt_final is not None and prompt_final.strip():
            updates["prompt_final"] = prompt_final.strip()
            updates["is_locked"] = True
        elif (
            mutate_axes
            or strong_anti_clone
            or drop_reference
            or (reference_id is not None)
            or bool(reference_strength_override)
        ):
            job_ctx = {**job, "reference_strength": eff_strength}
            gen_ctx = {**gen, "reference_id": eff_ref_id}
            if mutate_axes or strong_anti_clone:
                other_prompts = [
                    g["prompt_final"]
                    for g in (job.get("generations") or [])
                    if g["id"] != generation_id
                ]
                mutated = mutate_generation_variation(job_ctx, gen_ctx, other_prompts)
                updates.update(mutated)
            else:
                turn_axes = dict(gen.get("variation_axes") or {})
                job_va = job.get("variation_axes") or {}
                shot_ratio = str(
                    gen.get("aspect_ratio")
                    or turn_axes.get("aspect_ratio")
                    or job.get("aspect_ratio")
                    or "1:1"
                )
                updates["prompt_final"] = compose_prompt_from_axes(
                    theme=job["theme"],
                    base_prompt=job.get("base_prompt") or "",
                    aspect_ratio=shot_ratio,
                    fixed_elements=gen.get("fixed_elements") or (job.get("fixed_elements") or {}),
                    turn_axes=turn_axes,
                    has_reference=bool(eff_ref_id),
                    reference_reused=bool(eff_ref_id),
                    reference_strength=eff_strength,
                    carrier_override=str(job.get("carrier_override") or "auto"),
                    variation_number=int(gen["index_num"]),
                    strong_variation=bool(drop_reference),
                    enabled_axes=job_va.get("enabled_axes"),
                    custom_axis_label=str(
                        turn_axes.get("custom_axis_label")
                        or job_va.get("custom_axis_label")
                        or "Custom Variation"
                    ),
                    category=str(job.get("category") or ""),
                    realism_mode=job.get("realism_mode"),
                    subject_focus=str(
                        turn_axes.get("focus_tier") or job.get("subject_focus") or "balanced"
                    ),
                )

            if strong_anti_clone and eff_ref_id:
                anti_clone_note = (
                    " Anti-clone rule: design a distinctly different silhouette, pose/arrangement, and focal detail count — never copy the reference 1:1."
                )
                cur_p = str(updates.get("prompt_final") or gen.get("prompt_final") or "").strip()
                if "anti-clone rule:" not in cur_p.lower():
                    updates["prompt_final"] = f"{cur_p}{anti_clone_note}".strip()

            if strong_anti_clone or drop_reference or bool(reference_strength_override):
                updates["is_locked"] = True

        with self._lock:
            self._skipped_generations.discard(generation_id)
            self._deferred_generations.discard(generation_id)
            if drop_reference:
                self._drop_ref_generations.discard(generation_id)
            else:
                self._drop_ref_generations.discard(generation_id)
            self._sim_failures.pop(generation_id, None)
            self._gen_fail_counts.pop(generation_id, None)
        db.update_generation(generation_id, **updates)
        db.log_activity(
            f"Queued priority hot-fix for shot #{int(gen['index_num']):02d}"
            + (" (strong anti-clone redesign)." if strong_anti_clone else "."),
            stage="RUNNER",
            job_id=job_id,
            generation_id=generation_id,
        )
        self.enqueue_job(job_id)
        return db.get_generation(generation_id)

    def skip_single_generation(self, generation_id: int) -> Optional[Dict[str, Any]]:
        """
        Immediately defers a `planned` or currently `generating` turn to the end of the set
        and kills any hung worker immediately so the pipeline advances to the next shot.
        """
        gen = db.get_generation(generation_id)
        if not gen:
            return None
        job_id = int(gen["job_id"])
        idx = int(gen["index_num"])
        with self._lock:
            self._skipped_generations.add(generation_id)
            self._deferred_generations.add(generation_id)

        has_img = bool(gen.get("image_path") and Path(gen["image_path"]).exists())
        new_status = "completed" if has_img else "failed"
        updated = db.update_generation(
            generation_id,
            status=new_status,
            error="" if has_img else "Deferred by operator — will retry at end of set.",
        )
        db.log_activity(
            f"Deferred shot #{idx:03d} — jumping to next shot now; will retry at end of set.",
            level="WARN",
            stage="RUNNER",
            job_id=job_id,
            generation_id=generation_id,
        )
        sync_job_manifest(job_id, rewrite_all_sidecars=False)
        self.wake_workers()
        return updated

    def notify_generation_deleted(self, generation_id: int) -> None:
        with self._lock:
            self._skipped_generations.add(generation_id)

    def retry_generation_metadata(
        self,
        generation_id: int,
        use_browser_turn: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        gen = db.get_generation(generation_id)
        if not gen:
            return None
        job = db.get_job(gen["job_id"])
        if not job:
            return None
        try:
            meta = write_generation_metadata(
                job=job,
                generation=gen,
                use_browser_turn=use_browser_turn,
                log_fn=lambda m: db.log_activity(
                    m, stage="METADATA", job_id=job["id"], generation_id=generation_id
                ),
            )
            if meta.get("category") and not job.get("category"):
                db.update_job(job["id"], category=meta["category"])
            updated = db.update_generation(
                generation_id,
                title=meta["title"],
                caption=meta.get("caption") or meta["title"],
                description=meta["description"],
                alt_text=meta.get("alt_text") or "",
                hashtags=meta.get("hashtags") or "",
                tags=meta.get("tags") or "",
                status="completed",
                error="",
                completed_at=gen.get("completed_at") or now_iso(),
            )
            sync_generation_and_manifest(job["id"], generation_id)
            return updated
        except Exception as exc:
            db.update_generation(
                generation_id,
                status="metadata_pending",
                error=f"Metadata error: {exc}",
            )
            sync_generation_and_manifest(job["id"], generation_id)
            return db.get_generation(generation_id)

    def regenerate_all_job_metadata(
        self,
        job_id: int,
        use_browser_turn: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        job = db.get_job(job_id)
        if not job:
            return None
        saved_gens = [
            g
            for g in (job.get("generations") or [])
            if g.get("image_file") or g.get("image_path")
        ]
        batch_map: Dict[int, Dict[str, str]] = {}
        if not use_browser_turn and len(saved_gens) > 1 and bool(job.get("use_ai_caption_prompt", True)):
            try:
                batch_map = write_batch_job_metadata(
                    job=job,
                    generations=saved_gens,
                    log_fn=lambda m: db.log_activity(m, stage="METADATA", job_id=job_id),
                )
            except Exception as b_exc:
                logger.debug("Batch metadata fallback for job #%s: %s", job_id, b_exc)

        for gen in saved_gens:
            try:
                gid = int(gen["id"])
                fresh_job = db.get_job(job_id) or job
                meta = batch_map.get(gid) or write_generation_metadata(
                    job=fresh_job,
                    generation=gen,
                    use_browser_turn=use_browser_turn,
                    log_fn=lambda m, _gid=gid: db.log_activity(
                        m, stage="METADATA", job_id=job_id, generation_id=_gid
                    ),
                )
                if meta.get("category") and not fresh_job.get("category"):
                    job = db.update_job(job_id, category=meta["category"]) or fresh_job
                db.update_generation(
                    gid,
                    title=meta["title"],
                    caption=meta.get("caption") or meta["title"],
                    description=meta["description"],
                    alt_text=meta.get("alt_text") or "",
                    hashtags=meta.get("hashtags") or "",
                    tags=meta.get("tags") or "",
                    status="completed",
                    error="",
                    completed_at=gen.get("completed_at") or now_iso(),
                )
            except Exception as exc:
                logger.debug("Batch metadata note for #%s: %s", gen["id"], exc)
        sync_job_manifest(job_id)
        return db.get_job(job_id)

    def _should_abort_job(self, job_id: int) -> bool:
        with self._lock:
            return job_id in self._paused_jobs or job_id in self._cancelled_jobs

    def _should_abort_turn(self, job_id: int, gen_id: int) -> bool:
        with self._lock:
            return (
                job_id in self._paused_jobs
                or job_id in self._cancelled_jobs
                or gen_id in self._skipped_generations
            )

    def _is_turn_skipped(self, gen_id: int) -> bool:
        with self._lock:
            return gen_id in self._skipped_generations

    def _resolve_interrupted_turn(self, job_id: int, gen: Dict[str, Any]) -> Optional[bool]:
        gen_id = int(gen["id"])
        still_exists = db.get_generation(gen_id)

        if self._is_turn_skipped(gen_id) or not still_exists:
            with self._lock:
                self._skipped_generations.discard(gen_id)
                is_deferred = gen_id in self._deferred_generations
                self._deferred_generations.discard(gen_id)
            if still_exists:
                has_prev = bool(
                    still_exists.get("image_path") and Path(still_exists["image_path"]).exists()
                )
                db.update_generation(
                    gen_id,
                    status="completed" if has_prev else ("failed" if is_deferred else "cancelled"),
                    error=""
                    if has_prev
                    else (
                        "Deferred by operator — will retry at end of set."
                        if is_deferred
                        else "Skipped by operator — moved to next shot."
                    ),
                )
            sync_job_manifest(job_id, rewrite_all_sidecars=False)
            return True

        if self._should_abort_job(job_id):
            with self._lock:
                is_cancelled = job_id in self._cancelled_jobs
            has_prev_file = bool(
                still_exists.get("image_path") and Path(still_exists["image_path"]).exists()
            )
            fallback_status = (
                "completed"
                if has_prev_file
                else ("cancelled" if is_cancelled else "planned")
            )
            db.update_generation(gen_id, status=fallback_status, error="")
            sync_job_manifest(job_id, rewrite_all_sidecars=False)
            return False

        return None

    def _append_continuous_wave(self, job: Dict[str, Any]) -> int:
        job_id = job["id"]
        gens = job.get("generations") or []
        active_or_done = [g for g in gens if g["status"] != "cancelled"]
        session_cap = int(job.get("session_cap") or 20)
        remaining_cap = session_cap - len(active_or_done)
        if remaining_cap <= 0:
            return 0

        batch_size = min(int(job.get("batch_size") or 4), remaining_cap)
        next_index = (max((int(g["index_num"]) for g in gens), default=0)) + 1
        existing_prompts = [g["prompt_final"] for g in gens]

        new_turns = plan_job_variations(
            theme=job["theme"],
            count=batch_size,
            start_index=next_index,
            base_prompt=job.get("base_prompt") or "",
            aspect_ratio=job.get("aspect_ratio") or "1:1",
            model=job.get("model") or "chrome-cdp/gemini",
            reference_mode=job.get("reference_mode") or "prompt_only",
            reference_strength=str(job.get("reference_strength") or "balanced"),
            carrier_override=str(job.get("carrier_override") or "auto"),
            reference_ids=job.get("reference_ids") or [],
            cycle_references=bool(job.get("cycle_references", True)),
            preset_id=job.get("preset_id") or "",
            fixed_elements=job.get("fixed_elements"),
            variation_axes=job.get("variation_axes"),
            existing_prompts=existing_prompts,
            category=str(job.get("category") or ""),
            realism_mode=job.get("realism_mode"),
            subject_focus=str(job.get("subject_focus") or "balanced"),
            subject_focus_weights=job.get("subject_focus_weights"),
            aspect_ratio_weights=job.get("aspect_ratio_weights"),
            reverse_prompt_config=job.get("reverse_prompt_config"),
        )
        db.create_generations_bulk(job_id, new_turns)
        db.log_activity(
            f"Continuous mode: planned next wave of {len(new_turns)} variation(s) "
            f"(#{next_index}–#{next_index + len(new_turns) - 1}, cap {session_cap}).",
            stage="PLANNER",
            job_id=job_id,
        )
        sync_job_manifest(job_id, rewrite_all_sidecars=False)
        return len(new_turns)

    def _check_duplicate_against_completed(
        self,
        job_id: int,
        current_gen_id: int,
        md5: str,
        dhash: str,
        threshold: int = 6,
    ) -> str:
        gens = db.list_job_generation_fingerprints(job_id)
        for other in gens:
            if other["id"] == current_gen_id:
                continue
            if other["status"] not in ("completed", "metadata_pending"):
                continue
            other_idx = int(other["index_num"])
            if md5 and other.get("md5") == md5:
                return f"Exact byte match with #{other_idx}"
            if dhash and other.get("dhash"):
                dist = dhash_distance(dhash, other["dhash"])
                if dist <= threshold:
                    return f"Near-duplicate of #{other_idx} (dHash distance {dist})"
        return ""

    def _is_retryable_turn_error(self, exc: Exception) -> bool:
        if isinstance(exc, (ProviderAuthError, ValueError)):
            return False
        low = str(exc).lower()
        if any(
            tok in low
            for tok in (
                "aborted",
                "skipped by operator",
                "not configured",
                "policy",
                "safety",
                "refusal",
                "blocked",
                "violates",
                "inappropriate",
                "harmful",
                "nsfw",
                "moderation",
                "prohibited",
                "content guidelines",
            )
        ):
            return False
        return True

    def _audit_and_queue_recovery(self, job_id: int) -> int:
        job = db.get_job(job_id)
        if not job or self._should_abort_job(job_id):
            return 0

        export_mode = normalize_metadata_export_mode(
            job.get("metadata_export_mode"), default="csv"
        )
        requeued = 0

        for gen in job.get("generations") or []:
            if self._should_abort_job(job_id):
                break
            gid = int(gen["id"])
            idx = int(gen["index_num"])
            status = gen.get("status")
            err_lower = str(gen.get("error") or "").lower()

            if status in ("completed", "metadata_pending"):
                img_path_str = gen.get("image_path") or ""
                file_ok = False
                if img_path_str and Path(img_path_str).exists() and Path(img_path_str).stat().st_size >= 4096:
                    try:
                        with Image.open(img_path_str) as im:
                            im.verify()
                        file_ok = True
                    except Exception:
                        file_ok = False

                if not file_ok:
                    db.update_generation(
                        gid,
                        status="planned",
                        image_file="",
                        image_path="",
                        error="Post-run check detected missing/corrupt image file — queued for regeneration.",
                    )
                    db.log_activity(
                        f"Post-run check: #{idx} output file missing/corrupt — re-queued automatically.",
                        level="WARN",
                        stage="AUDIT",
                        job_id=job_id,
                        generation_id=gid,
                    )
                    requeued += 1
                    continue

                if status == "metadata_pending" and export_mode != "none":
                    try:
                        self.retry_generation_metadata(gid, use_browser_turn=None)
                    except Exception:
                        pass

            elif status == "failed":
                with self._lock:
                    tool_fails_on_gen = self._gen_tool_fail_counts.get(gid, 0)
                    gen_fails_total = self._gen_fail_counts.get(gid, 0)
                permanent = (
                    tool_fails_on_gen >= 2
                    or gen_fails_total >= 2
                    or any(
                        tok in err_lower
                        for tok in (
                            "auth",
                            "sign in",
                            "log in",
                            "not configured",
                            "aborted",
                            "skipped by operator",
                            "policy",
                            "safety",
                            "refusal",
                            "blocked",
                            "violates",
                            "inappropriate",
                            "harmful",
                            "nsfw",
                            "moderation",
                            "prohibited",
                            "explicit",
                            "content guidelines",
                        )
                    )
                )
                if not permanent:
                    db.update_generation(
                        gid,
                        status="planned",
                        error="Queued for automatic post-run recovery pass.",
                    )
                    db.log_activity(
                        f"Post-run check: #{idx} previously failed — queued for 1 recovery pass.",
                        level="INFO",
                        stage="AUDIT",
                        job_id=job_id,
                        generation_id=gid,
                    )
                    requeued += 1

        if requeued > 0:
            sync_job_manifest(job_id, rewrite_all_sidecars=False)
        return requeued

    def _execute_single_generation(
        self,
        job: Dict[str, Any],
        gen: Dict[str, Any],
        slot_id: int = 1,
        cdp_port: int = CDP_PORT,
    ) -> bool:
        job_id = job["id"]
        gen_id = gen["id"]
        idx = int(gen["index_num"])

        if self._should_abort_job(job_id):
            return False

        all_fp = db.list_job_generation_fingerprints(job_id)
        is_ref_to_prompt_job = str(job.get("reference_mode") or "") == "ref_to_prompt"
        prior_same_prompt = (
            []
            if is_ref_to_prompt_job
            else [
                g
                for g in all_fp
                if g["id"] != gen_id
                and g["index_num"] < idx
                and (g.get("prompt_final") or "").strip().lower()
                == (gen.get("prompt_final") or "").strip().lower()
                and g.get("reference_id") == gen.get("reference_id")
            ]
        )
        if prior_same_prompt and not gen.get("is_locked"):
            mutated = mutate_generation_variation(
                job,
                gen,
                [g["prompt_final"] for g in all_fp if g["id"] != gen_id],
            )
            gen = db.update_generation(gen_id, **mutated) or gen
            db.log_activity(
                f"Auto-shifted variation axes on turn #{idx} to prevent duplicate prompt.",
                stage="DIVERSITY",
                job_id=job_id,
                generation_id=gen_id,
            )

        db.update_generation(gen_id, status="generating", error="")
        db.update_job(
            job_id,
            status="running",
            current_step=f"[Slot #{slot_id} :{cdp_port}] Generating #{idx} of {job['counts']['total']}...",
        )

        ref_obj = gen.get("reference")
        ref_path = (
            ref_obj.get("file_path")
            if ref_obj and ref_obj.get("exists_on_disk")
            else None
        )
        model_id = gen.get("model") or job.get("model") or "chrome-cdp/gemini"

        settings = db.get_settings(include_secrets=True)
        fresh_chat = bool(settings.get("fresh_chat_per_turn", True))
        raw_retries = settings.get("max_turn_retries")
        max_retries = max(0, min(4, int(raw_retries if raw_retries is not None else 2)))
        check_ref_sim = bool(settings.get("reference_similarity_check", True))
        drop_ref_on_retry = bool(settings.get("drop_ref_on_similarity_retry", True))

        def _log(msg: str) -> None:
            db.log_activity(
                f"[Slot #{slot_id}] {msg}",
                stage="GENERATE",
                job_id=job_id,
                generation_id=gen_id,
            )
            db.update_job(job_id, current_step=f"[Slot #{slot_id} · #{idx}] {msg}")

        with self._lock:
            drop_ref_now = gen_id in self._drop_ref_generations
            prev_sim_fails = self._sim_failures.get(gen_id, 0)
            recycle_interval = max(5, int(settings.get("cdp_recycle_tab_interval") or 20))
            turns_since = self._slot_turns_since_recycle.get(slot_id, 0)
            recycle_next = self._slot_recycle_next.get(slot_id, False)
            should_recycle_tab = recycle_next or (turns_since >= recycle_interval)

        ref_strength = str(job.get("reference_strength") or "balanced")
        soft_sim_accept = prev_sim_fails >= 1

        is_ref_to_prompt = str(job.get("reference_mode") or "") == "ref_to_prompt"
        active_prompt = gen["prompt_final"]
        active_ratio = str(
            gen.get("aspect_ratio")
            or (gen.get("variation_axes") or {}).get("aspect_ratio")
            or job.get("aspect_ratio")
            or "1:1"
        )
        if is_ref_to_prompt:
            # Always generate pure prompt (NEVER attach raw ref image during Turn-1 draw!)
            active_ref_path = None
            cur_axes_rt = dict(gen.get("variation_axes") or {})
            if ref_path and not bool(cur_axes_rt.get("reverse_prompt_ready")):
                _log(f"Turn-0 Ref #{ref_obj.get('id')} -> extracting Vibe-First DNA & prompt...")
                rev_res = reverse_prompt_single_turn(
                    job=job,
                    generation=gen,
                    ref_obj=ref_obj,
                    settings=settings,
                    cdp_port=cdp_port,
                    should_abort=lambda: self._should_abort_turn(job_id, gen_id),
                    log_fn=_log,
                )
                if rev_res.get("prompt_final"):
                    active_prompt = str(rev_res["prompt_final"])
                    active_ratio = str(rev_res.get("aspect_ratio") or active_ratio)
                    cur_axes_rt["reverse_prompt_ready"] = True
                    cur_axes_rt["reverse_prompt_source"] = str(rev_res.get("source") or "muse_cdp")
                    cur_axes_rt["aspect_ratio"] = active_ratio
                    gen = (
                        db.update_generation(
                            gen_id,
                            prompt_final=active_prompt,
                            aspect_ratio=active_ratio,
                            variation_axes=cur_axes_rt,
                        )
                        or gen
                    )
                    with self._lock:
                        self._slot_turn0_fail_streak[slot_id] = 0
                    cache_note = " (cached DNA)" if rev_res.get("used_cache") else ""
                    _log(
                        f"Turn-0 Ref #{ref_obj.get('id')} -> Vibe-First prompt ready via {cur_axes_rt['reverse_prompt_source']}{cache_note} ({active_ratio})."
                    )
                else:
                    has_peer = bool(self._other_active_slots_on_job(job_id, slot_id))
                    with self._lock:
                        t0_streak = self._slot_turn0_fail_streak.get(slot_id, 0) + 1
                        self._slot_turn0_fail_streak[slot_id] = t0_streak
                        if t0_streak >= 4:
                            self._slot_turn0_fail_streak[slot_id] = 0
                            self._slot_recycle_next[slot_id] = True
                            if has_peer:
                                self._job_slot_backoff[(job_id, slot_id)] = time.time() + 180.0
                            else:
                                self._paused_jobs.add(job_id)
                        else:
                            self._gen_fail_counts[gen_id] = self._gen_fail_counts.get(gen_id, 0) + 1
                    if t0_streak >= 4:
                        if has_peer:
                            detach_msg = (
                                f"[Slot #{slot_id}] Hit 4 consecutive Turn-0 analysis failures on shared Job #{job_id} — "
                                f"detaching Slot #{slot_id} while peer slot continues!"
                            )
                            db.update_generation(gen_id, status="planned", error="")
                            db.log_activity(detach_msg, level="WARN", stage="GENERATE", job_id=job_id, generation_id=gen_id)
                            sync_job_manifest(job_id, rewrite_all_sidecars=False)
                            return False
                        pause_msg = (
                            "Auto-paused after 4 consecutive Turn-0 analysis failures "
                            "(check network / Muse tab) — click Resume to continue."
                        )
                        db.update_generation(gen_id, status="planned", error="")
                        db.update_job(
                            job_id,
                            status="paused",
                            active_cdp_slot=0,
                            error=pause_msg,
                            current_step=pause_msg,
                        )
                        db.log_activity(pause_msg, level="WARN", stage="GENERATE", job_id=job_id, generation_id=gen_id)
                        sync_job_manifest(job_id, rewrite_all_sidecars=False)
                        return False
                    err_msg = (
                        f"Turn-0 reverse-prompt analysis failed on Ref #{ref_obj.get('id')} — "
                        "queued for end-of-set auto-recovery."
                    )
                    db.update_generation(gen_id, status="failed", error=err_msg)
                    db.log_activity(
                        f"[Slot #{slot_id}] {err_msg} (streak {t0_streak}/4)",
                        level="WARN",
                        stage="GENERATE",
                        job_id=job_id,
                        generation_id=gen_id,
                    )
                    sync_job_manifest(job_id, rewrite_all_sidecars=False)
                    return True
        else:
            active_ref_path = None if drop_ref_now else ref_path
            if drop_ref_now and ref_path:
                active_prompt = compose_prompt_from_axes(
                    theme=job["theme"],
                    base_prompt=job.get("base_prompt") or "",
                    aspect_ratio=active_ratio,
                    fixed_elements=gen.get("fixed_elements") or (job.get("fixed_elements") or {}),
                    turn_axes=gen.get("variation_axes") or {},
                    has_reference=False,
                    reference_reused=False,
                    reference_strength=str(job.get("reference_strength") or "balanced"),
                    variation_number=idx,
                    strong_variation=True,
                    enabled_axes=(job.get("variation_axes") or {}).get("enabled_axes"),
                    custom_axis_label=str((job.get("variation_axes") or {}).get("custom_axis_label") or "Custom Variation"),
                    category=str(job.get("category") or ""),
                    realism_mode=job.get("realism_mode"),
                    subject_focus=str(
                        (gen.get("variation_axes") or {}).get("focus_tier")
                        or job.get("subject_focus")
                        or "balanced"
                    ),
                )
                gen = db.update_generation(gen_id, prompt_final=active_prompt) or gen
                _log("Retrying with style-DNA prompt only (dropped sticky input reference).")

        export_mode_pref = normalize_metadata_export_mode(
            job.get("metadata_export_mode"), default="csv"
        )
        use_browser_turn_pref = bool(job.get("use_ai_caption_prompt", True))
        metadata_provider = str(settings.get("metadata_provider") or "auto").strip().lower()
        enable_muse_vision_seo = (
            model_id == "chrome-cdp/muse"
            and metadata_provider == "auto"
        )
        metadata_req: Optional[Dict[str, Any]] = None
        if (
            model_id.startswith("chrome-cdp/")
            and export_mode_pref != "none"
            and use_browser_turn_pref
            and (metadata_provider == "browser_cdp" or enable_muse_vision_seo)
        ):
            recent_examples: List[Dict[str, str]] = []
            for sib in (job.get("generations") or []):
                if sib.get("id") == gen_id:
                    continue
                st_title = str(sib.get("title") or "").strip()
                st_desc = str(sib.get("description") or "").strip()
                st_alt = str(sib.get("alt_text") or "").strip()
                if st_title and st_desc:
                    recent_examples.append(
                        {"title": st_title, "description": st_desc, "alt_text": st_alt}
                    )
            vision_tag_vocab: Optional[Dict[str, Any]] = None
            if should_job_auto_map_tags(job, settings) and bool(
                settings.get("tag_mapping_ai_rerank", True)
            ):
                vision_tag_vocab = build_vision_tag_vocabulary(
                    job,
                    {**gen, "prompt_final": active_prompt},
                    max_tags=int(settings.get("tag_mapping_max_tags") or 5),
                    keep_primary=bool(settings.get("tag_mapping_keep_primary", True)),
                )
            metadata_req = {
                "theme": job["theme"],
                "prompt_final": active_prompt,
                "metadata_language": job.get("metadata_language") or "English",
                "index_num": idx,
                "caption_prompt": job.get("caption_prompt") or "",
                "primary_tag": (job.get("primary_tag") or job["theme"]).strip(),
                "category": (job.get("category") or "").strip(),
                "available_categories": None
                if job.get("category")
                else (settings.get("picassy_categories") or list(DEFAULT_PICASSY_CATEGORIES)),
                "include_visual_context": True,
                "recent_examples": recent_examples[-8:],
                "vision_in_thread": model_id == "chrome-cdp/muse",
                "tag_candidates": None,
                "vision_tag_vocab": vision_tag_vocab,
                "timeout_sec": 24.0 if model_id == "chrome-cdp/muse" else 18.0,
            }

        eff_realism_mode = normalize_realism_mode(
            job.get("realism_mode"),
            default=get_recommended_realism_mode_for_category(
                job.get("category"), theme=job.get("theme")
            ),
        )
        img_result: Optional[Dict[str, Any]] = None
        try:
            img_result = generate_image_for_turn(
                model_id=model_id,
                prompt_final=active_prompt,
                aspect_ratio=active_ratio,
                reference_path=active_ref_path,
                log_fn=_log,
                should_abort=lambda: self._should_abort_turn(job_id, gen_id),
                new_chat=fresh_chat,
                check_ref_similarity=check_ref_sim,
                recycle_tab=should_recycle_tab,
                metadata_request=metadata_req,
                cdp_port=cdp_port,
                slot_id=slot_id,
                reference_strength=ref_strength,
                soft_similarity_accept=soft_sim_accept,
                realism_mode=eff_realism_mode,
            )
            with self._lock:
                self._slot_turns_since_recycle[slot_id] = (
                    1 if should_recycle_tab else (self._slot_turns_since_recycle.get(slot_id, 0) + 1)
                )
                self._slot_recycle_next[slot_id] = False
                self._slot_tool_fail_streak[slot_id] = 0
                self._slot_page_fail_streak[slot_id] = 0
        except ProviderAuthError as auth_err:
            has_peer = bool(self._other_active_slots_on_job(job_id, slot_id))
            if has_peer:
                with self._lock:
                    self._slot_recycle_next[slot_id] = True
                    self._job_slot_backoff[(job_id, slot_id)] = time.time() + 180.0
                detach_msg = (
                    f"[Slot #{slot_id}] Auth issue on shared Job #{job_id} ({auth_err}) — "
                    f"detaching Slot #{slot_id} while peer slot continues!"
                )
                db.update_generation(gen_id, status="planned", error=str(auth_err))
                db.log_activity(detach_msg, level="WARN", stage="AUTH", job_id=job_id, generation_id=gen_id)
                sync_job_manifest(job_id, rewrite_all_sidecars=False)
                return False
            with self._lock:
                self._slot_recycle_next[slot_id] = True
                self._paused_jobs.add(job_id)
            db.update_generation(gen_id, status="planned", error=str(auth_err))
            db.update_job(
                job_id,
                status="paused",
                active_cdp_slot=0,
                error=str(auth_err),
                current_step=f"Paused at #{idx} (Slot #{slot_id} :{cdp_port}): {auth_err}",
            )
            db.log_activity(str(auth_err), level="WARN", stage="AUTH", job_id=job_id, generation_id=gen_id)
            sync_job_manifest(job_id, rewrite_all_sidecars=False)
            return False
        except ProviderToolUnavailableError as tool_err:
            interrupted = self._resolve_interrupted_turn(job_id, gen)
            if interrupted is not None:
                return interrupted

            has_peer = bool(self._other_active_slots_on_job(job_id, slot_id))
            with self._lock:
                self._slot_recycle_next[slot_id] = True
                streak = self._slot_tool_fail_streak.get(slot_id, 0) + 1
                self._slot_tool_fail_streak[slot_id] = streak
                gen_fails = self._gen_tool_fail_counts.get(gen_id, 0) + 1
                self._gen_tool_fail_counts[gen_id] = gen_fails
                if streak >= 3:
                    self._slot_tool_fail_streak[slot_id] = 0
                    if has_peer:
                        self._job_slot_backoff[(job_id, slot_id)] = time.time() + 180.0
                    else:
                        self._paused_jobs.add(job_id)

            if streak >= 3:
                if has_peer:
                    detach_msg = (
                        f"[Slot #{slot_id}] Hit 3 consecutive 'image tool unavailable' errors on shared Job #{job_id} — "
                        f"detaching Slot #{slot_id} while peer slot continues!"
                    )
                    db.update_generation(gen_id, status="planned", error=str(tool_err))
                    db.log_activity(detach_msg, level="WARN", stage="QUOTA_GUARD", job_id=job_id, generation_id=gen_id)
                    sync_job_manifest(job_id, rewrite_all_sidecars=False)
                    return False
                pause_msg = (
                    f"Auto-paused on Slot #{slot_id} (:{cdp_port}) after 3 consecutive 'image tool unavailable' "
                    "responses to prevent token waste. Switch Gemini to Fast/Flash mode (and use a separate Google "
                    "account per slot), then click Resume."
                )
                db.update_generation(gen_id, status="planned", error=str(tool_err))
                db.update_job(
                    job_id,
                    status="paused",
                    active_cdp_slot=0,
                    error=pause_msg,
                    current_step=pause_msg,
                )
                db.log_activity(
                    pause_msg,
                    level="WARN",
                    stage="QUOTA_GUARD",
                    job_id=job_id,
                    generation_id=gen_id,
                )
                sync_job_manifest(job_id, rewrite_all_sidecars=False)
                return False

            note = (
                f"Deferred ({tool_err}) — recycling tab before next shot."
                if gen_fails < 2
                else str(tool_err)
            )
            db.update_generation(gen_id, status="failed", error=note)
            db.log_activity(
                f"[Slot #{slot_id}] Turn #{idx}: {tool_err} (streak {streak}/3 — cooling down 4.5s & opening fresh tab).",
                level="WARN",
                stage="QUOTA_GUARD",
                job_id=job_id,
                generation_id=gen_id,
            )
            sync_job_manifest(job_id, rewrite_all_sidecars=False)
            for _ in range(9):
                if self._should_abort_job(job_id):
                    break
                time.sleep(0.5)
            return True
        except ReferenceTooSimilarError as sim_err:
            interrupted = self._resolve_interrupted_turn(job_id, gen)
            if interrupted is not None:
                return interrupted

            with self._lock:
                sim_count = self._sim_failures.get(gen_id, 0) + 1
                self._sim_failures[gen_id] = sim_count
                if drop_ref_on_retry and sim_count >= max(1, max_retries):
                    self._drop_ref_generations.add(gen_id)

            all_fp = db.list_job_generation_fingerprints(job_id)
            mutated = mutate_generation_variation(
                job,
                gen,
                [g["prompt_final"] for g in all_fp if g["id"] != gen_id],
            )
            err_msg = f"Deferred (too similar to input: {sim_err}) — rotated axes for end-of-set retry."
            db.update_generation(gen_id, status="failed", error=err_msg, **mutated)
            db.log_activity(
                f"Turn #{idx} quá giống ảnh input ({sim_err}) — tạm hoãn, chuyển ngay sang ảnh tiếp theo (sẽ chạy lại cuối set).",
                level="WARN",
                stage="DIVERSITY",
                job_id=job_id,
                generation_id=gen_id,
            )
            sync_job_manifest(job_id, rewrite_all_sidecars=False)
            return True
        except Exception as exc:
            err_msg = str(exc)
            low_err = err_msg.lower()
            is_page_load_err = (
                "failed to load chat composer" in low_err
                or "tab unresponsive" in low_err
            )
            page_streak = 0
            has_peer = bool(self._other_active_slots_on_job(job_id, slot_id))
            with self._lock:
                self._slot_recycle_next[slot_id] = True
                self._gen_fail_counts[gen_id] = self._gen_fail_counts.get(gen_id, 0) + 1
                if is_page_load_err:
                    page_streak = self._slot_page_fail_streak.get(slot_id, 0) + 1
                    self._slot_page_fail_streak[slot_id] = page_streak
                    if page_streak >= 5:
                        self._slot_page_fail_streak[slot_id] = 0
                        if has_peer:
                            self._job_slot_backoff[(job_id, slot_id)] = time.time() + 180.0
                        else:
                            self._paused_jobs.add(job_id)
                else:
                    self._slot_page_fail_streak[slot_id] = 0
            interrupted = self._resolve_interrupted_turn(job_id, gen)
            if interrupted is not None:
                return interrupted

            if is_page_load_err and page_streak >= 5:
                if has_peer:
                    detach_msg = (
                        f"[Slot #{slot_id}] Hit 5 consecutive page load failures on shared Job #{job_id} ({err_msg}) — "
                        f"detaching Slot #{slot_id} while peer slot continues!"
                    )
                    db.update_generation(gen_id, status="planned", error=err_msg)
                    db.log_activity(detach_msg, level="WARN", stage="GENERATE", job_id=job_id, generation_id=gen_id)
                    sync_job_manifest(job_id, rewrite_all_sidecars=False)
                    return False
                pause_msg = (
                    f"Auto-paused on Slot #{slot_id} (:{cdp_port}) after 5 consecutive page load failures "
                    f"({err_msg}). Check your network / browser tab and click Resume."
                )
                db.update_generation(gen_id, status="planned", error=err_msg)
                db.update_job(
                    job_id,
                    status="paused",
                    active_cdp_slot=0,
                    error=pause_msg,
                    current_step=pause_msg,
                )
                db.log_activity(
                    pause_msg,
                    level="WARN",
                    stage="AUTH",
                    job_id=job_id,
                    generation_id=gen_id,
                )
                sync_job_manifest(job_id, rewrite_all_sidecars=False)
                return False

            retryable = self._is_retryable_turn_error(exc)
            note = (
                f"Deferred ({err_msg}) — will retry at end of set."
                if retryable
                else err_msg
            )
            db.update_generation(gen_id, status="failed", error=note)
            db.log_activity(
                f"Turn #{idx} tạm dừng/lỗi ({err_msg}) — nhảy thẳng qua ảnh tiếp theo"
                + (" (sẽ chạy lại cuối set)." if retryable else "."),
                level="ERROR" if not retryable else "WARN",
                stage="GENERATE",
                job_id=job_id,
                generation_id=gen_id,
            )
            sync_job_manifest(job_id, rewrite_all_sidecars=False)
            return True

        interrupted = self._resolve_interrupted_turn(job_id, gen)
        if interrupted is not None:
            return interrupted

        with self._lock:
            self._drop_ref_generations.discard(gen_id)
            self._deferred_generations.discard(gen_id)
            self._sim_failures.pop(gen_id, None)

        job = db.get_job(job_id) or job
        fresh_gen = db.get_generation(gen_id)
        if fresh_gen is None:
            return True
        idx = int(fresh_gen["index_num"])
        gen = fresh_gen

        settings = db.get_settings(include_secrets=True)
        preferred_fmt = normalize_export_image_format(
            job.get("export_image_format") or settings.get("export_image_format") or "original"
        )
        dhash_thresh = int(settings.get("dhash_warning_threshold") or 6)

        try:
            saved_file = save_generated_image_atomically(
                job=job,
                index_num=idx,
                raw_bytes=img_result["raw_bytes"],
                preferred_format=preferred_fmt,
                precomputed_info=img_result,
            )
            dup_warn = self._check_duplicate_against_completed(
                job_id=job_id,
                current_gen_id=gen_id,
                md5=saved_file["md5"],
                dhash=saved_file["dhash"],
                threshold=dhash_thresh,
            )
            soft_ref_warn = str((img_result or {}).get("reference_similarity_warning") or "")
            if soft_ref_warn:
                db.log_activity(
                    f"Turn #{idx}: {soft_ref_warn}",
                    level="INFO",
                    stage="DIVERSITY",
                    job_id=job_id,
                    generation_id=gen_id,
                )
                if not dup_warn:
                    dup_warn = soft_ref_warn

            export_mode = normalize_metadata_export_mode(
                job.get("metadata_export_mode"), default="csv"
            )

            if export_mode == "none":
                gen = db.update_generation(
                    gen_id,
                    status="completed",
                    image_file=saved_file["image_file"],
                    image_path=saved_file["image_path"],
                    sidecar_file=saved_file["sidecar_file"],
                    caption_file=saved_file["caption_file"],
                    mime_type=saved_file["mime_type"],
                    width=saved_file["width"],
                    height=saved_file["height"],
                    file_size=saved_file["file_size"],
                    md5=saved_file["md5"],
                    dhash=saved_file["dhash"],
                    duplicate_warning=dup_warn,
                    error="",
                    completed_at=now_iso(),
                ) or gen
                sync_generation_and_manifest(job_id, gen_id)
                db.log_activity(
                    f"Completed #{idx} -> {saved_file['image_file']} ({saved_file['width']}x{saved_file['height']}, image-only mode)",
                    stage="EXPORT",
                    job_id=job_id,
                    generation_id=gen_id,
                )
                return True

            gen = db.update_generation(
                gen_id,
                status="metadata_pending",
                image_file=saved_file["image_file"],
                image_path=saved_file["image_path"],
                sidecar_file=saved_file["sidecar_file"],
                caption_file=saved_file["caption_file"],
                mime_type=saved_file["mime_type"],
                width=saved_file["width"],
                height=saved_file["height"],
                file_size=saved_file["file_size"],
                md5=saved_file["md5"],
                dhash=saved_file["dhash"],
                duplicate_warning=dup_warn,
                error="",
            ) or gen
            sync_generation_and_manifest(job_id, gen_id)
        except Exception as save_exc:
            latest_gen = db.get_generation(gen_id)
            if not latest_gen or latest_gen.get("status") == "planned" or self._is_turn_skipped(gen_id):
                return True
            err_detail = f"Failed to save exported image after download: {save_exc}"
            db.update_generation(gen_id, status="failed", error=err_detail)
            db.update_job(
                job_id,
                current_step=f"[Slot #{slot_id}] Save failed for #{idx}: {save_exc}",
            )
            db.log_activity(
                f"Turn #{idx} downloaded image but failed to save to disk: {save_exc}",
                level="ERROR",
                stage="EXPORT",
                job_id=job_id,
                generation_id=gen_id,
            )
            try:
                sync_job_manifest(job_id, rewrite_all_sidecars=False)
            except Exception:
                pass
            return True

        inline_meta = img_result.get("inline_meta") if isinstance(img_result, dict) else None
        attempted_inline = metadata_req is not None
        use_browser_turn = False if attempted_inline else None
        db.update_job(
            job_id,
            current_step=f"[Slot #{slot_id}] Generating Picassy SEO metadata for #{idx} ({saved_file['image_file']})...",
        )
        try:
            meta = write_generation_metadata(
                job=job,
                generation=gen,
                use_browser_turn=use_browser_turn,
                log_fn=_log,
                should_abort=lambda: self._should_abort_turn(job_id, gen_id),
                inline_meta=inline_meta,
            )
            # Guard: if operator clicked Redo / Delete while metadata was writing, do not overwrite 'planned'!
            latest_gen = db.get_generation(gen_id)
            if not latest_gen or latest_gen.get("status") == "planned" or self._is_turn_skipped(gen_id):
                return True
            if meta.get("category") and not job.get("category"):
                job = db.update_job(job_id, category=meta["category"]) or job
            db.update_generation(
                gen_id,
                title=meta["title"],
                caption=meta.get("caption") or meta["title"],
                description=meta["description"],
                alt_text=meta.get("alt_text") or "",
                hashtags=meta.get("hashtags") or "",
                tags=meta.get("tags") or "",
                status="completed",
                error="",
                completed_at=now_iso(),
            )
            sync_generation_and_manifest(job_id, gen_id, force_manifest=True)
            db.log_activity(
                f"Completed #{idx} -> {saved_file['image_file']} + CSV Picassy SEO ({saved_file['width']}x{saved_file['height']})",
                stage="EXPORT",
                job_id=job_id,
                generation_id=gen_id,
            )
        except Exception as meta_exc:
            latest_gen = db.get_generation(gen_id)
            if not latest_gen or latest_gen.get("status") == "planned" or self._is_turn_skipped(gen_id):
                return True
            db.update_generation(
                gen_id,
                status="metadata_pending",
                error=f"Metadata pending: {meta_exc}",
            )
            sync_generation_and_manifest(job_id, gen_id)
            db.log_activity(
                f"Image #{idx} saved, but metadata needs retry: {meta_exc}",
                level="WARN",
                stage="METADATA",
                job_id=job_id,
                generation_id=gen_id,
            )

        return True

    def _maybe_auto_discover_job_references(
        self,
        job: Dict[str, Any],
        *,
        slot_id: int,
        cdp_port: int,
    ) -> Optional[Dict[str, Any]]:
        """
        Phase-0 Full-Auto Reference Discovery for `ref_to_prompt` jobs:
        Runs ONLY when `reference_ids` is empty and `reverse_prompt_config.auto_discover_refs` is True.
        Pauses cleanly with an actionable message if Pinterest requires login/CAPTCHA or finds 0 refs.
        """
        job_id = int(job["id"])
        if str(job.get("reference_mode") or "") != "ref_to_prompt":
            return job
        phase0_lock = self._get_job_phase0_lock(job_id)
        with phase0_lock:
            fresh_job = db.get_job(job_id)
            if not fresh_job or fresh_job.get("status") in ("paused", "cancelled"):
                return None
            job = fresh_job
            existing_ref_ids = list(job.get("reference_ids") or [])
            if existing_ref_ids:
                return job
            rev_cfg = normalize_reverse_prompt_config(job.get("reverse_prompt_config"))
            if not bool(rev_cfg.get("auto_discover_refs")):
                return job

            planned_gens = [
                g for g in (job.get("generations") or []) if str(g.get("status") or "") == "planned"
            ]
            if not planned_gens:
                return job

            cfg_limit = int(rev_cfg.get("auto_discover_limit") or 0)
            total_planned = len(planned_gens)
            eff_limit = cfg_limit if cfg_limit > 0 else total_planned
            query_str = str(rev_cfg.get("auto_discover_query") or "").strip() or str(
                job.get("theme") or ""
            ).strip()
            if not query_str:
                return job

            def _log(msg: str) -> None:
                db.log_activity(
                    f"[Slot #{slot_id}] [Auto-Ref] {msg}",
                    stage="PINTEREST",
                    job_id=job_id,
                )
                db.update_job(job_id, current_step=f"[Auto-Ref] {msg}")

            curate_ports = self._get_available_curate_ports_for_job(job_id, slot_id, cdp_port)
            _log(f"Starting Full-Auto ref discovery for '{query_str}' (target={eff_limit})...")
            try:
                res = auto_discover_and_curate_references(
                    query_or_url=query_str,
                    theme=str(job.get("theme") or "").strip(),
                    category=str(job.get("category") or "").strip(),
                    limit=eff_limit,
                    curate=bool(rev_cfg.get("auto_discover_curate", True)),
                    reuse_local_pool=bool(rev_cfg.get("auto_discover_reuse_local", False)),
                    ai_cdp_port=cdp_port,
                    ai_cdp_ports=curate_ports,
                    log_fn=_log,
                    should_abort=lambda: self._should_abort_job(job_id),
                )
            except Exception as exc:
                msg = f"Auto-Ref discovery failed: {exc}"
                with self._lock:
                    self._paused_jobs.add(job_id)
                db.update_job(job_id, status="paused", active_cdp_slot=0, error=msg, current_step=msg)
                db.log_activity(msg, level="WARN", stage="PINTEREST", job_id=job_id)
                return None

            if self._should_abort_job(job_id):
                return None

            refs = list(res.get("references") or [])
            if res.get("auth_required") or not refs:
                err_msg = str(
                    res.get("auth_message")
                    or f"Auto-Ref could not find suitable references for '{query_str}'. Check Pinterest Chrome login and click Resume."
                )
                with self._lock:
                    self._paused_jobs.add(job_id)
                db.update_job(
                    job_id,
                    status="paused",
                    active_cdp_slot=0,
                    error=err_msg,
                    current_step=f"Paused before drawing: {err_msg}",
                )
                db.log_activity(err_msg, level="WARN", stage="PINTEREST", job_id=job_id)
                if res.get("auth_required"):
                    self.pause_all_running_jobs(
                        reason="Paused: Pinterest Chrome (:9226) requires login/CAPTCHA check — sign in and click Resume All.",
                        only_full_auto_pending_refs=True,
                        exclude_job_id=job_id,
                    )
                return None

            new_ref_ids = [int(r["id"]) for r in refs if r.get("id")]
            ref_by_id = {int(r["id"]): r for r in refs if r.get("id")}
            match_orient = bool(rev_cfg.get("match_ref_orientation", True))
            unique_only = bool(rev_cfg.get("unique_ref_per_shot", True))
            cycle_refs = bool(job.get("cycle_references", True))

            if len(new_ref_ids) < total_planned:
                db.log_activity(
                    f"[Slot #{slot_id}] [Auto-Ref] Found {len(new_ref_ids)} unique ref(s) for {total_planned} planned shot(s).",
                    level="WARN",
                    stage="PINTEREST",
                    job_id=job_id,
                )

            db.update_job(job_id, reference_ids=new_ref_ids)
            assigned_count = 0
            cancelled_overflow = 0
            for idx_pos, g in enumerate(planned_gens):
                if idx_pos < len(new_ref_ids):
                    assigned_rid = new_ref_ids[idx_pos]
                elif unique_only:
                    db.update_generation(
                        int(g["id"]),
                        status="cancelled",
                        error="No additional unique reference available (1:1 unique ref mode).",
                    )
                    cancelled_overflow += 1
                    continue
                elif cycle_refs:
                    assigned_rid = new_ref_ids[idx_pos % len(new_ref_ids)]
                else:
                    assigned_rid = new_ref_ids[-1]
                ref_obj = ref_by_id.get(assigned_rid)
                shot_ratio = resolve_ref_matched_aspect_ratio(
                    ref_obj,
                    str(g.get("aspect_ratio") or job.get("aspect_ratio") or "1:1"),
                    match_ref_orientation=match_orient,
                )
                cur_axes = dict(g.get("variation_axes") or {})
                cur_axes["aspect_ratio"] = shot_ratio
                cur_axes["reverse_prompt_ready"] = False
                pending_prompt = (
                    f"[Pending Ref → Prompt analysis] {str(job.get('theme') or '').strip()} — "
                    f"awaiting Turn-0 Vibe-First DNA extraction from Ref #{assigned_rid}."
                )
                db.update_generation(
                    int(g["id"]),
                    reference_id=assigned_rid,
                    aspect_ratio=shot_ratio,
                    prompt_final=pending_prompt,
                    variation_axes=cur_axes,
                )
                assigned_count += 1

            overflow_note = (
                f" ({cancelled_overflow} overflow shot(s) cancelled in strict 1:1 mode)"
                if cancelled_overflow > 0
                else ""
            )
            summary_msg = (
                f"Auto-Ref ready: {len(new_ref_ids)} curated ref(s) "
                f"(source={res.get('discovery_via')}, curator={res.get('curated_via')}) "
                f"assigned to {assigned_count} planned shot(s){overflow_note}."
            )
            db.log_activity(summary_msg, stage="PINTEREST", job_id=job_id)
            db.update_job(job_id, current_step=summary_msg, error="")
            return db.get_job(job_id)

    def _run_job(self, job_id: int, slot_id: int = 1, cdp_port: int = CDP_PORT) -> None:
        settings = db.get_settings(include_secrets=False)
        raw_rounds = settings.get("max_turn_retries")
        max_recovery_rounds = max(0, min(4, int(raw_rounds if raw_rounds is not None else 2)))
        recovery_rounds = 0

        with self._lock:
            self._job_active_slots.setdefault(job_id, set()).add(slot_id)
            self._slot_active_job[slot_id] = job_id
        self.wake_workers()

        is_last_slot = True
        remaining_peers: set[int] = set()
        try:
            init_job = db.get_job(job_id)
            if init_job and init_job.get("status") not in ("paused", "cancelled"):
                maybe_refreshed = self._maybe_auto_discover_job_references(
                    init_job, slot_id=slot_id, cdp_port=cdp_port
                )
                if maybe_refreshed is None:
                    return

            while True:
                if self._should_abort_job(job_id):
                    break

                job = db.get_job(job_id)
                if not job or job["status"] in ("paused", "cancelled"):
                    break

                if str(job.get("reference_mode") or "") == "ref_to_prompt":
                    bm_lock = self._get_job_batch_mutate_lock(job_id)
                    if bm_lock.acquire(blocking=False):
                        try:
                            pending_unready = [
                                g
                                for g in (job.get("generations") or [])
                                if str(g.get("status") or "") == "planned"
                                and not bool(g.get("is_locked"))
                                and g.get("reference_id")
                                and not bool((g.get("variation_axes") or {}).get("reverse_prompt_ready"))
                            ]
                            if len(pending_unready) >= 2:
                                batched_n = batch_mutate_pending_cached_turns(
                                    job_id=job_id,
                                    cdp_port=cdp_port,
                                    chunk_size=12,
                                    should_abort=lambda: self._should_abort_job(job_id),
                                    log_fn=lambda m: db.log_activity(
                                        f"[Slot #{slot_id}] {m}",
                                        stage="GENERATE",
                                        job_id=job_id,
                                    ),
                                )
                                if batched_n > 0:
                                    job = db.get_job(job_id) or job
                        finally:
                            bm_lock.release()

                with self._lock:
                    max_conc = max(1, len(self._job_active_slots.get(job_id) or {slot_id}))
                next_gen = db.claim_next_planned_generation(job_id, max_concurrent=max_conc)
                if not next_gen:
                    peers = self._other_active_slots_on_job(job_id, slot_id)
                    if peers:
                        break
                    gens = job.get("generations") or []
                    any_generating = any(g["status"] == "generating" for g in gens)
                    if any_generating:
                        time.sleep(1.5)
                        continue
                    if job.get("run_mode") == "continuous" and not self._should_abort_job(job_id):
                        added = self._append_continuous_wave(job)
                        if added > 0:
                            continue
                    if recovery_rounds < max_recovery_rounds and not self._should_abort_job(job_id):
                        recovery_rounds += 1
                        requeued = self._audit_and_queue_recovery(job_id)
                        if requeued > 0:
                            msg = (
                                f"End-of-set recovery pass #{recovery_rounds}/{max_recovery_rounds}: "
                                f"retrying {requeued} deferred/failed shot(s)..."
                            )
                            db.update_job(job_id, current_step=msg)
                            db.log_activity(msg, stage="AUDIT", job_id=job_id)
                            continue
                    break

                with self._lock:
                    self._slot_active_job[slot_id] = job_id
                    self._slot_active_gen[slot_id] = next_gen["id"]

                should_continue = self._execute_single_generation(
                    job, next_gen, slot_id=slot_id, cdp_port=cdp_port
                )
                with self._lock:
                    self._slot_active_gen[slot_id] = None

                if not should_continue:
                    break
        finally:
            with self._lock:
                slot_set = self._job_active_slots.get(job_id)
                if slot_set is not None:
                    slot_set.discard(slot_id)
                    if not slot_set:
                        self._job_active_slots.pop(job_id, None)
                    remaining_peers = set(self._job_active_slots.get(job_id) or set())
                is_last_slot = len(remaining_peers) == 0
                self._slot_active_job[slot_id] = None
                self._slot_active_gen[slot_id] = None

        if not is_last_slot:
            # Hand over primary `active_cdp_slot` if we held it so DB never drops to 0 while peer runs
            cur_job = db.get_job(job_id)
            if cur_job and int(cur_job.get("active_cdp_slot") or 0) == int(slot_id):
                db.update_job(job_id, active_cdp_slot=next(iter(remaining_peers)))
            return

        db.release_job_slot(job_id)

        final_job = db.get_job(job_id)
        if not final_job:
            return
        if final_job["status"] in ("paused", "cancelled"):
            sync_job_manifest(job_id)
            return

        counts = final_job["counts"]
        folder_name = Path(final_job["export_dir"]).name if final_job.get("export_dir") else "exports"
        if counts["total"] == 0:
            db.update_job(
                job_id,
                status="completed",
                active_cdp_slot=0,
                current_step="Run finished with no remaining shots in plan.",
                completed_at=now_iso(),
            )
        elif counts["completed"] > 0 and counts["failed"] == 0 and counts["metadata_pending"] == 0:
            db.update_job(
                job_id,
                status="completed",
                active_cdp_slot=0,
                current_step=f"Completed {counts['completed']} image(s) in {folder_name}.",
                completed_at=now_iso(),
            )
        elif counts["completed"] > 0 or counts["metadata_pending"] > 0:
            notes: List[str] = []
            if counts["completed"] > 0:
                notes.append(f"{counts['completed']} completed")
            if counts["metadata_pending"] > 0:
                notes.append(f"{counts['metadata_pending']} metadata pending")
            if counts["failed"] > 0:
                notes.append(f"{counts['failed']} failed")
            db.update_job(
                job_id,
                status="completed_with_errors",
                active_cdp_slot=0,
                current_step=f"Finished ({', '.join(notes)}); pending/failed items can be retried individually.",
                completed_at=now_iso(),
            )
        elif counts["failed"] > 0:
            db.update_job(
                job_id,
                status="failed",
                active_cdp_slot=0,
                current_step=f"All {counts['failed']} turn(s) failed. Check provider status and retry.",
            )
        elif counts["cancelled"] > 0:
            db.update_job(
                job_id,
                status="cancelled",
                active_cdp_slot=0,
                current_step=f"All {counts['cancelled']} turn(s) were skipped/cancelled.",
            )
        else:
            db.update_job(
                job_id,
                status="completed",
                active_cdp_slot=0,
                current_step=f"Finished set in {folder_name}.",
                completed_at=now_iso(),
            )
        sync_job_manifest(job_id)

    def _slot_worker_loop(self, slot_id: int) -> None:
        while not self._stop_worker:
            with self._wake_cond:
                seen_seq = self._wake_seq
            try:
                settings = db.get_settings(include_secrets=False)
                slots = normalize_cdp_slots(settings.get("cdp_slots"))
                my_cfg = next((s for s in slots if int(s["slot_id"]) == slot_id), slots[0])
                slot_enabled = bool(my_cfg.get("enabled", False))
                pinned_ids: List[int] = []
                if not slot_enabled:
                    pinned_ids = db.get_pinned_running_job_ids_for_slot(slot_id)
                    if not pinned_ids:
                        with self._wake_cond:
                            self._wake_cond.wait_for(
                                lambda: self._wake_seq != seen_seq or self._stop_worker,
                                timeout=1.6,
                            )
                        continue

                if slot_id > 1:
                    time.sleep((slot_id - 1) * 0.45)

                if not slot_enabled:
                    my_port = int(my_cfg["port"])
                    my_st = check_cdp_status(force=False, cdp_port=my_port, slot_id=slot_id)
                    slot_online = bool(my_st and my_st.get("connected"))
                    if not slot_online:
                        for pid in pinned_ids:
                            p_job = db.get_job(pid)
                            if p_job and "disabled" not in str(p_job.get("current_step") or "").lower():
                                db.update_job(
                                    pid,
                                    current_step=(
                                        f"Slot #{slot_id} (:{my_port}) is disabled & offline — "
                                        f"click S{slot_id} :{my_port} in sidebar or enable in Settings."
                                    ),
                                )
                        with self._wake_cond:
                            self._wake_cond.wait_for(
                                lambda: self._wake_seq != seen_seq or self._stop_worker,
                                timeout=1.6,
                            )
                        continue
                    # Chrome on this port is already connected & user explicitly pinned a job here: auto-enable & run.
                    updated_slots = [
                        {**s, "enabled": True} if int(s["slot_id"]) == slot_id else s
                        for s in slots
                    ]
                    db.update_settings({"cdp_slots": updated_slots})
                    db.log_activity(
                        f"Auto-enabled Chrome Slot #{slot_id} (:{my_port}) because browser is connected for pinned Job #{pinned_ids[0]}.",
                        stage="RUNNER",
                        job_id=pinned_ids[0],
                    )
                    slot_statuses = list_cdp_slots_status(slots=updated_slots, force=False)
                else:
                    slot_statuses = list_cdp_slots_status(slots=slots, force=False)

                my_st = next((s for s in slot_statuses if int(s["slot_id"]) == slot_id), None)
                slot_online = bool(my_st and my_st.get("connected"))
                any_enabled_online = any(
                    s.get("enabled", False) and s.get("connected") for s in slot_statuses
                )
                allow_auto_cdp = slot_online or (slot_id == 1 and not any_enabled_online)

                allow_shared = bool(settings.get("allow_shared_job_multi_slot", True))
                now_ts = time.time()
                with self._lock:
                    active_counts = {
                        jid: len(sset) for jid, sset in self._job_active_slots.items() if sset
                    }
                    exclude_ids = {
                        jid for jid, sset in self._job_active_slots.items() if slot_id in sset
                    }
                    expired = [k for k, ts in self._job_slot_backoff.items() if ts <= now_ts]
                    for k in expired:
                        self._job_slot_backoff.pop(k, None)
                    for (jid, sid), ts in self._job_slot_backoff.items():
                        if sid == slot_id and ts > now_ts:
                            exclude_ids.add(jid)

                next_job_id = db.claim_next_running_job_for_slot(
                    slot_id=slot_id,
                    slot_online=slot_online,
                    allow_auto_cdp=allow_auto_cdp,
                    allow_api_jobs=True,
                    pinned_only=False,
                    allow_shared_job=allow_shared,
                    active_slot_counts=active_counts,
                    exclude_job_ids=exclude_ids,
                    max_shared_slots=max(2, int(settings.get("max_concurrency") or 2)),
                )
                if next_job_id and not self._should_abort_job(next_job_id):
                    self._run_job(
                        next_job_id,
                        slot_id=slot_id,
                        cdp_port=int(my_cfg["port"]),
                    )
                    continue
            except Exception as exc:
                logger.exception("JobRunner slot #%s worker error: %s", slot_id, exc)

            with self._wake_cond:
                self._wake_cond.wait_for(
                    lambda: self._wake_seq != seen_seq or self._stop_worker,
                    timeout=1.5,
                )


runner = JobRunner()
