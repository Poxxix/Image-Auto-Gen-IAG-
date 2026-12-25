"""
Stateless CDP browser text & metadata turn helpers.

Lives inside `modules.image_providers` (and imports only `browser_cdp_provider`,
`metadata_parser`, and `config`) so:
1. `image_providers` never depends on `metadata_writer` (eliminates circular dependency).
2. Isolated child `cdp_worker` processes never import `database.db_manager`.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import time
from typing import Any, Callable, Dict, List, Optional

from config import CDP_PORT, DEFAULT_CDP_SLOTS
from modules.image_providers.browser_cdp_provider import (
    _attach_reference_image,
    _clear_composer_attachments,
    _collect_metadata_on_open_page,
    _ensure_authenticated,
    _find_or_open_engine_page,
    _inspect_generation_dom,
    _resolve_slots_from_settings,
    _send_chat_message,
    _start_fresh_chat,
    check_cdp_status,
    get_preferred_online_cdp_port,
    launch_chrome_slot,
)
from modules.metadata_parser import parse_batch_metadata_json


def _resolve_slot_id_for_port(target_port: int) -> int:
    for slot in _resolve_slots_from_settings():
        try:
            if int(slot.get("port") or 0) == int(target_port):
                return int(slot.get("slot_id") or 1)
        except Exception:
            continue
    for slot in DEFAULT_CDP_SLOTS:
        try:
            if int(slot.get("port") or 0) == int(target_port):
                return int(slot.get("slot_id") or 1)
        except Exception:
            continue
    return 1


def _has_complete_json(text: str) -> bool:
    """Returns True only when `text` contains a complete, parseable JSON dict or list."""
    raw = str(text or "").strip()
    if not raw:
        return False
    candidates: List[str] = []
    for match in re.finditer(r"```(?:json)?\s*([\s\S]*?)\s*```", raw, flags=re.IGNORECASE):
        body = match.group(1).strip()
        if body:
            candidates.append(body)
    first_obj = raw.find("{")
    last_obj = raw.rfind("}")
    if first_obj != -1 and last_obj > first_obj:
        candidates.append(raw[first_obj : last_obj + 1])
    first_arr = raw.find("[")
    last_arr = raw.rfind("]")
    if first_arr != -1 and last_arr > first_arr:
        candidates.append(raw[first_arr : last_arr + 1])

    for cand in candidates:
        for attempt in (cand, re.sub(r",\s*([}\]])", r"\1", cand)):
            try:
                parsed = json.loads(attempt)
            except Exception:
                continue
            if isinstance(parsed, (dict, list)):
                return True
    return False


def run_metadata_via_cdp_turn(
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
) -> Optional[Dict[str, Any]]:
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


def run_batch_text_via_cdp_turn(
    engine: str,
    batch_prompt: str,
    timeout_sec: float = 45.0,
    should_abort: Optional[Callable[[], bool]] = None,
    heartbeat_fn: Optional[Callable[[], None]] = None,
    cdp_port: Optional[int] = None,
    reference_path: Optional[str] = None,
) -> str:
    """
    Runs a single fresh-chat CDP text prompt turn on `engine` (muse/chatgpt/gemini)
    and returns the raw assistant text response once streaming finishes or stabilizes.
    Optionally attaches `reference_path` for Vision text-only JSON analysis (e.g. Ref -> Prompt).
    """
    from playwright.sync_api import sync_playwright

    target_port = int(cdp_port or get_preferred_online_cdp_port() or CDP_PORT)
    status = check_cdp_status(force=True, cdp_port=target_port)
    if heartbeat_fn:
        heartbeat_fn()
    if not status.get("connected"):
        slot_id = _resolve_slot_id_for_port(target_port)
        launch_chrome_slot(
            slot_id=slot_id,
            engine=engine,
            force_restart=bool(status.get("windowless")),
            cdp_port=target_port,
        )
        if heartbeat_fn:
            heartbeat_fn()
        status = check_cdp_status(force=True, cdp_port=target_port)
        if not status.get("connected"):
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

        attached_ref = False
        if reference_path and Path(reference_path).exists():
            if heartbeat_fn:
                heartbeat_fn()
            attached_ref = bool(
                _attach_reference_image(page, str(reference_path), lambda _m: None)
            )
            if heartbeat_fn:
                heartbeat_fn()

        before = _inspect_generation_dom(page)
        prev_count = int(before.get("assistantCount") or 0)
        prev_text = str(before.get("latestText") or "").strip()
        prev_img_count = len(before.get("images") or [])

        _send_chat_message(page, batch_prompt, has_attachment=attached_ref)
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
            elapsed = time.time() - start
            state = _inspect_generation_dom(page)
            if state.get("domError"):
                return ""
            streaming = bool(state.get("streaming"))
            action_bar = bool(state.get("actionBarVisible"))
            curr_count = int(state.get("assistantCount") or 0)
            latest_text = str(state.get("latestText") or "").strip()
            curr_img_count = len(state.get("images") or [])

            # Bail early only after turn truly finished as an image generation (not while still thinking/streaming)
            if (
                attached_ref
                and elapsed >= 12.0
                and not streaming
                and action_bar
                and curr_img_count > prev_img_count
                and "{" not in latest_text
                and "[" not in latest_text
            ):
                return ""

            if curr_count > prev_count or (latest_text and latest_text != prev_text):
                saw_new_turn = True
            if saw_new_turn and latest_text and latest_text != prev_text:
                if latest_text == last_seen_text:
                    stable_ticks += 1
                else:
                    last_seen_text = latest_text
                    stable_ticks = 0
                if _has_complete_json(latest_text) and (
                    not streaming or action_bar or stable_ticks >= 2
                ):
                    return latest_text
            if (
                not streaming
                and elapsed >= 6.0
                and (
                    (action_bar and (not _looks_like_partial_json(latest_text) or stable_ticks >= 6))
                    or (
                        stable_ticks >= 16
                        and elapsed >= 12.0
                        and len(latest_text) >= 40
                        and not _looks_like_partial_json(latest_text)
                    )
                )
            ):
                return latest_text
    return ""


def _looks_like_partial_json(text: str) -> bool:
    return ("{" in text or "[" in text) and not _has_complete_json(text)


def run_batch_metadata_via_cdp_turn(
    engine: str,
    batch_prompt: str,
    timeout_sec: float = 35.0,
    should_abort: Optional[Callable[[], bool]] = None,
    heartbeat_fn: Optional[Callable[[], None]] = None,
    cdp_port: Optional[int] = None,
) -> Dict[int, Dict[str, Any]]:
    raw_text = run_batch_text_via_cdp_turn(
        engine=engine,
        batch_prompt=batch_prompt,
        timeout_sec=timeout_sec,
        should_abort=should_abort,
        heartbeat_fn=heartbeat_fn,
        cdp_port=cdp_port,
    )
    return parse_batch_metadata_json(raw_text) if raw_text else {}
