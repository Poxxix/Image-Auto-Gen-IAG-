"""
Stateless CDP browser text & metadata turn helpers.

Lives inside `modules.image_providers` (and imports only `browser_cdp_provider`,
`metadata_parser`, and `config`) so:
1. `image_providers` never depends on `metadata_writer` (eliminates circular dependency).
2. Isolated child `cdp_worker` processes never import `database.db_manager`.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional

from config import CDP_PORT
from modules.image_providers.browser_cdp_provider import (
    _clear_composer_attachments,
    _collect_metadata_on_open_page,
    _ensure_authenticated,
    _find_or_open_engine_page,
    _inspect_generation_dom,
    _send_chat_message,
    _start_fresh_chat,
    check_cdp_status,
    get_preferred_online_cdp_port,
)
from modules.metadata_parser import parse_batch_metadata_json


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
) -> str:
    """
    Runs a single fresh-chat CDP text prompt turn on `engine` (muse/chatgpt/gemini)
    and returns the raw assistant text response once streaming finishes or stabilizes.
    """
    from playwright.sync_api import sync_playwright

    target_port = int(cdp_port or get_preferred_online_cdp_port() or CDP_PORT)
    if not check_cdp_status(cdp_port=target_port).get("connected"):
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
        before = _inspect_generation_dom(page)
        prev_count = int(before.get("assistantCount") or 0)
        prev_text = str(before.get("latestText") or "").strip()

        _send_chat_message(page, batch_prompt)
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
            state = _inspect_generation_dom(page)
            if state.get("domError"):
                return ""
            streaming = bool(state.get("streaming"))
            curr_count = int(state.get("assistantCount") or 0)
            latest_text = str(state.get("latestText") or "").strip()
            if curr_count > prev_count or (latest_text and latest_text != prev_text):
                saw_new_turn = True
            if saw_new_turn and latest_text and latest_text != prev_text:
                if latest_text == last_seen_text:
                    stable_ticks += 1
                else:
                    last_seen_text = latest_text
                    stable_ticks = 0
                if (not streaming or stable_ticks >= 2) and ("{" in latest_text or "[" in latest_text):
                    return latest_text
    return ""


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
