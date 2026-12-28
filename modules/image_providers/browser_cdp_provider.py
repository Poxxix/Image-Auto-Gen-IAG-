import base64
import hashlib
from io import BytesIO
import mimetypes
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, urlparse, urlunparse
from PIL import Image
import requests

from config import (
    AI_ENGINES,
    CDP_HOST,
    CDP_PORT,
    DATA_DIR,
    DEFAULT_CDP_SLOTS,
    get_chrome_executable_path,
    get_slot_profile_dir,
    normalize_cdp_slots,
    normalize_realism_mode,
)
from modules.app_logging import logger
from modules.reference_sources.image_utils import (
    dhash_distance,
    inspect_image_bytes,
    measure_image_similarity,
)


class ProviderAuthError(RuntimeError):
    """Raised when the browser session or API provider requires sign-in or intervention."""


class ProviderToolUnavailableError(RuntimeError):
    """Raised when the AI chat session explicitly reports its image generation tool is unavailable."""


_TOOL_UNAVAILABLE_PATTERNS = (
    "do not have access to an image generation",
    "do not have access to an active image",
    "do not currently have access to an active image",
    "do not have an active image generation",
    "no image generation tool",
    "image generation tool is currently unavailable",
    "image generation tool is unavailable",
    "image generation tools are currently unavailable",
    "image generation tools are unavailable",
    "image generation tool is not available",
    "image generation tools are not available",
    "cannot generate or output images",
    "cannot generate or output a visual image",
    "cannot generate or output visual images",
    "unable to generate or output",
    "unable to generate a new image",
    "unable to generate new images",
    "cannot directly generate or render images",
    "cannot directly output a visual image",
    "as a language model, i am not designed to",
    "i can create more images as soon as your limit resets",
    "as soon as your limit resets",
    "reached your image generation limit",
    "reached your limit",
    "đã đạt giới hạn tạo hình ảnh",
    "không có quyền truy cập vào công cụ tạo",
    "công cụ tạo hình ảnh hiện không khả dụng",
    "là một mô hình ngôn ngữ",
    "tôi không được thiết kế để tạo",
    "không thể tạo hình ảnh",
    "không thể trực tiếp tạo ảnh",
)

_TRANSIENT_BACKEND_ERROR_PATTERNS = (
    "encountered an error doing what you asked",
    "seem to be encountering an error",
    "something went wrong",
    "hard time fulfilling your request",
    "unable to complete your request",
    "couldn't generate that image",
    "could not generate that image",
    "can't generate that image",
    "cannot generate that image",
    "against my guidelines",
    "try your request again",
    "gặp lỗi khi thực hiện",
    "gặp sự cố khi thực hiện",
    "đã xảy ra lỗi",
)


_SAFETY_POLICY_REFUSAL_PATTERNS = (
    "violates our content policy",
    "violates my content policy",
    "against our content policy",
    "against our safety",
    "against my safety",
    "content guidelines",
    "safety filters",
    "unable to generate this",
    "cannot fulfill this request",
    "can't fulfill this request",
    "inappropriate or harmful",
    "cannot create images of",
    "can't create images of",
    "cannot generate images of",
    "can't generate images of",
    "not able to generate that image",
    "blocked by the safety",
    "blocked again by the safety",
    "blocked by safety",
    "blocked due to safety",
    "safety check",
    "flagged by the safety",
)


def _is_tool_unavailable_refusal(text: str) -> bool:
    low = " ".join((text or "").lower().split())
    if not low:
        return False
    return any(pat in low for pat in _TOOL_UNAVAILABLE_PATTERNS)


def _is_safety_policy_refusal(text: str) -> bool:
    low = " ".join((text or "").lower().split())
    if not low:
        return False
    return any(pat in low for pat in _SAFETY_POLICY_REFUSAL_PATTERNS)


def _is_transient_backend_error_text(text: str) -> bool:
    low = " ".join((text or "").lower().split())
    if not low:
        return False
    return any(pat in low for pat in _TRANSIENT_BACKEND_ERROR_PATTERNS)


class ReferenceTooSimilarError(RuntimeError):
    """Raised when the generated candidate closely clones the input reference image."""

    def __init__(self, message: str, similarity: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.similarity = similarity or {}


_LAST_CDP_CACHE: Dict[int, Dict[str, Any]] = {}
_CDP_CACHE_LOCK = threading.Lock()


def _resolve_slots_from_settings(slots: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    if slots is not None:
        return normalize_cdp_slots(slots)
    try:
        from database.db_manager import db

        settings = db.get_settings(include_secrets=False)
        return normalize_cdp_slots(settings.get("cdp_slots"))
    except Exception:
        return [dict(s) for s in DEFAULT_CDP_SLOTS]


def _get_slot_cfg(slot_id: int = 1, slots: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    resolved = _resolve_slots_from_settings(slots)
    for item in resolved:
        if int(item["slot_id"]) == int(slot_id):
            return item
    return resolved[0]


def check_cdp_status(
    force: bool = False,
    cdp_port: int = CDP_PORT,
    slot_id: int = 1,
) -> Dict[str, Any]:
    """
    Checks if Chrome CDP is running on `cdp_port` AND has at least one active 'page'
    target (avoiding macOS windowless Dock state where 0 windows exist).
    """
    port = int(cdp_port or CDP_PORT)
    endpoint = f"http://{CDP_HOST}:{port}"
    now = time.time()
    with _CDP_CACHE_LOCK:
        cached = _LAST_CDP_CACHE.get(port)
        if not force and cached and cached.get("data") is not None and (now - cached["ts"]) < 3.5:
            return dict(cached["data"])

    try:
        resp = requests.get(f"{endpoint}/json/version", timeout=0.65)
        if resp.status_code == 200:
            data = resp.json()
            tabs_resp = requests.get(f"{endpoint}/json/list", timeout=0.65)
            tabs = tabs_resp.json() if tabs_resp.status_code == 200 else []
            page_tabs = [
                t for t in tabs if isinstance(t, dict) and t.get("type") == "page"
            ]
            open_engines: List[str] = []
            for key, info in AI_ENGINES.items():
                if any(info["domain"] in (t.get("url") or "") for t in page_tabs):
                    open_engines.append(key)

            has_window = len(page_tabs) > 0
            result = {
                "slot_id": int(slot_id),
                "port": port,
                "connected": has_window,
                "online": has_window,
                "windowless": not has_window,
                "page_count": len(page_tabs),
                "browser": data.get("Browser", "Google Chrome"),
                "webSocketDebuggerUrl": data.get("webSocketDebuggerUrl", ""),
                "endpoint": endpoint,
                "open_engines": open_engines,
            }
            with _CDP_CACHE_LOCK:
                _LAST_CDP_CACHE[port] = {"ts": now, "data": result}
            return dict(result)
    except Exception:
        pass

    offline = {
        "slot_id": int(slot_id),
        "port": port,
        "connected": False,
        "online": False,
        "windowless": False,
        "page_count": 0,
        "browser": None,
        "endpoint": endpoint,
        "open_engines": [],
    }
    with _CDP_CACHE_LOCK:
        _LAST_CDP_CACHE[port] = {"ts": now, "data": offline}
    return dict(offline)


def list_cdp_slots_status(
    slots: Optional[List[Dict[str, Any]]] = None,
    force: bool = False,
) -> List[Dict[str, Any]]:
    resolved = _resolve_slots_from_settings(slots)
    out: List[Dict[str, Any]] = []
    for slot in resolved:
        sid = int(slot["slot_id"])
        port = int(slot["port"])
        st = check_cdp_status(force=force, cdp_port=port, slot_id=sid)
        out.append(
            {
                **slot,
                **st,
                "profile_dir": str(get_slot_profile_dir(slot)),
            }
        )
    return out


def get_preferred_online_cdp_port(
    slots: Optional[List[Dict[str, Any]]] = None,
    preferred_slot: int = 0,
    busy_slots: Optional[set[int]] = None,
) -> Optional[int]:
    statuses = list_cdp_slots_status(slots=slots, force=False)
    if preferred_slot:
        for st in statuses:
            if int(st["slot_id"]) == int(preferred_slot) and st.get("connected"):
                return int(st["port"])
    busy_set = {int(s) for s in (busy_slots or set())}
    if busy_set:
        for st in statuses:
            if st.get("enabled", True) and st.get("connected") and int(st["slot_id"]) not in busy_set:
                return int(st["port"])
        for st in statuses:
            if st.get("connected") and int(st["slot_id"]) not in busy_set:
                return int(st["port"])
    for st in statuses:
        if st.get("enabled", True) and st.get("connected"):
            return int(st["port"])
    for st in statuses:
        if st.get("connected"):
            return int(st["port"])
    return None


def get_idle_online_cdp_ports(
    slots: Optional[List[Dict[str, Any]]] = None,
    busy_slots: Optional[set[int]] = None,
    include_busy_fallback: bool = True,
) -> List[int]:
    statuses = list_cdp_slots_status(slots=slots, force=False)
    busy_set = {int(s) for s in (busy_slots or set())}
    idle_enabled: List[int] = []
    idle_any: List[int] = []
    busy_enabled: List[int] = []
    busy_any: List[int] = []

    def _push(target: List[int], port: int) -> None:
        if port > 0 and port not in target:
            target.append(port)

    for st in statuses:
        if not st.get("connected"):
            continue
        sid = int(st["slot_id"])
        port = int(st["port"])
        enabled = bool(st.get("enabled", True))
        if sid not in busy_set:
            if enabled:
                _push(idle_enabled, port)
            else:
                _push(idle_any, port)
        else:
            if enabled:
                _push(busy_enabled, port)
            else:
                _push(busy_any, port)

    out: List[int] = []
    for p in idle_enabled + idle_any:
        _push(out, p)
    if include_busy_fallback:
        for p in busy_enabled + busy_any:
            _push(out, p)
    return out


def _kill_port_process(cdp_port: int = CDP_PORT) -> None:
    """Terminates ONLY the Chrome process listening on `cdp_port` without disturbing other slots."""
    port = int(cdp_port or CDP_PORT)
    try:
        if os.name == "nt":
            out = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f"Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess",
                ],
                capture_output=True,
                text=True,
                timeout=4,
            )
            pids = [int(x.strip()) for x in out.stdout.splitlines() if x.strip().isdigit()]
            for pid in pids:
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=4)
            if pids:
                time.sleep(1.0)
            return

        out = subprocess.run(
            ["lsof", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        pids = [int(x.strip()) for x in out.stdout.splitlines() if x.strip().isdigit()]
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
        if pids:
            time.sleep(1.2)
    except Exception:
        pass


def _get_cdp_download_quarantine_dir() -> Path:
    qdir = DATA_DIR / ".cdp_downloads_tmp"
    qdir.mkdir(parents=True, exist_ok=True)
    return qdir


def _ensure_profile_download_quarantine_prefs(profile_dir: Path) -> None:
    """
    Ensures dedicated AI Chrome slot profiles default downloads into `data/.cdp_downloads_tmp`
    instead of the operator's OS `~/Downloads` folder.
    """
    try:
        import json

        qdir_str = str(_get_cdp_download_quarantine_dir().resolve())
        default_dir = profile_dir / "Default"
        default_dir.mkdir(parents=True, exist_ok=True)
        pref_path = default_dir / "Preferences"
        prefs: Dict[str, Any] = {}
        if pref_path.exists():
            try:
                prefs = json.loads(pref_path.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                prefs = {}
        dl_cfg = prefs.get("download")
        if not isinstance(dl_cfg, dict):
            dl_cfg = {}
        changed = False
        if dl_cfg.get("default_directory") != qdir_str:
            dl_cfg["default_directory"] = qdir_str
            changed = True
        if dl_cfg.get("prompt_for_download") is not False:
            dl_cfg["prompt_for_download"] = False
            changed = True
        if dl_cfg.get("directory_upgrade") is not True:
            dl_cfg["directory_upgrade"] = True
            changed = True
        if changed:
            prefs["download"] = dl_cfg
            sf_cfg = prefs.get("savefile")
            if not isinstance(sf_cfg, dict):
                sf_cfg = {}
            sf_cfg["default_directory"] = qdir_str
            prefs["savefile"] = sf_cfg
            pref_path.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:
        logger.debug("Could not preconfigure Chrome slot download prefs: %s", exc)


def _configure_cdp_download_quarantine(browser: Any, context: Any, page: Any) -> None:
    """
    Redirects all Chromium downloads at runtime via CDP `Browser.setDownloadBehavior`
    into `data/.cdp_downloads_tmp` so delayed Gemini downloads can NEVER leak into `~/Downloads`.
    """
    qdir_str = str(_get_cdp_download_quarantine_dir().resolve())
    try:
        b_sess = browser.new_browser_cdp_session()
        try:
            b_sess.send(
                "Browser.setDownloadBehavior",
                {
                    "behavior": "allowAndName",
                    "downloadPath": qdir_str,
                    "eventsEnabled": True,
                },
            )
        finally:
            try:
                b_sess.detach()
            except Exception:
                pass
        return
    except Exception:
        pass

    try:
        p_sess = context.new_cdp_session(page)
        try:
            p_sess.send(
                "Browser.setDownloadBehavior",
                {
                    "behavior": "allowAndName",
                    "downloadPath": qdir_str,
                    "eventsEnabled": True,
                },
            )
        except Exception:
            p_sess.send(
                "Page.setDownloadBehavior",
                {
                    "behavior": "allow",
                    "downloadPath": qdir_str,
                },
            )
        finally:
            try:
                p_sess.detach()
            except Exception:
                pass
    except Exception as exc:
        logger.debug("CDP setDownloadBehavior note: %s", exc)


def _purge_cdp_download_quarantine(max_age_sec: float = 0.0) -> None:
    """Sweeps temporary files inside `data/.cdp_downloads_tmp`."""
    try:
        qdir = _get_cdp_download_quarantine_dir()
        now = time.time()
        for item in list(qdir.iterdir()):
            if not item.is_file():
                continue
            try:
                if max_age_sec <= 0.0 or (now - item.stat().st_mtime) >= max_age_sec:
                    item.unlink(missing_ok=True)
            except Exception:
                pass
    except Exception:
        pass


def launch_chrome_slot(
    slot_id: int = 1,
    engine: str = "gemini",
    force_restart: bool = False,
    cdp_port: Optional[int] = None,
    profile_dir: Optional[Path] = None,
    single_tab: bool = True,
) -> Dict[str, Any]:
    """
    Launches Chromium for a dedicated slot (`slot_id` 1..4) with its own `--remote-debugging-port`
    and `--user-data-dir`, opening ONLY 1 active tab + 16 GB RAM cache/throttling guards.
    """
    slot_cfg = _get_slot_cfg(slot_id)
    port = int(cdp_port or slot_cfg["port"] or CDP_PORT)
    prof = Path(profile_dir) if profile_dir else get_slot_profile_dir(slot_cfg)

    status = check_cdp_status(force=True, cdp_port=port, slot_id=slot_id)
    if status["connected"] and not force_restart:
        return {
            "launched": True,
            "success": True,
            "already_running": True,
            "slot_id": int(slot_id),
            "port": port,
            "message": f"Slot #{slot_id} (:{port}) is connected ({status['page_count']} tab(s) open).",
            "status": status,
        }

    if status.get("windowless") or force_restart:
        logger.info("Restarting Chrome Slot #%s on port %s...", slot_id, port)
        _kill_port_process(port)

    chrome_bin = get_chrome_executable_path()
    prof.mkdir(parents=True, exist_ok=True)
    _ensure_profile_download_quarantine_prefs(prof)

    for lock_name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        lock_file = prof / lock_name
        if lock_file.exists() or lock_file.is_symlink():
            try:
                lock_file.unlink()
            except Exception:
                pass

    primary_url = AI_ENGINES.get(engine.lower(), AI_ENGINES["gemini"])["url"]
    startup_urls = [primary_url]
    if not single_tab:
        startup_urls.extend(info["url"] for info in AI_ENGINES.values() if info["url"] != primary_url)

    cmd = [
        chrome_bin,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={str(prof)}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disk-cache-size=52428800",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        *startup_urls,
    ]

    try:
        popen_kw: Dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            popen_kw["creationflags"] = (
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            )
        else:
            popen_kw["start_new_session"] = True
        subprocess.Popen(cmd, **popen_kw)
        for _ in range(16):
            time.sleep(0.5)
            status = check_cdp_status(force=True, cdp_port=port, slot_id=slot_id)
            if status["connected"]:
                break
        return {
            "launched": True,
            "success": True,
            "already_running": False,
            "slot_id": int(slot_id),
            "port": port,
            "chrome_binary": chrome_bin,
            "profile_dir": str(prof),
            "message": f"Launched Chrome Slot #{slot_id} on port :{port}.",
            "status": status,
        }
    except Exception as exc:
        return {
            "launched": False,
            "success": False,
            "already_running": False,
            "slot_id": int(slot_id),
            "port": port,
            "chrome_binary": chrome_bin,
            "message": f"Failed to launch Chrome Slot #{slot_id} (:{port}) at '{chrome_bin}': {exc}",
            "status": status,
        }


def _find_or_open_engine_page(
    context: Any,
    engine: str,
    recycle: bool = False,
) -> Any:
    engine_cfg = AI_ENGINES.get(engine, AI_ENGINES["gemini"])
    domain = engine_cfg["domain"]
    target_url = engine_cfg["url"]

    matching_pages = [p for p in context.pages if domain in (p.url or "")]
    if matching_pages and not recycle:
        return matching_pages[0]

    page = context.new_page()
    page.goto(target_url, wait_until="domcontentloaded", timeout=45000)

    # When recycling to prevent SPA heap bloat on 100–1000 image batches, close stale tabs after new tab opens
    if recycle and matching_pages:
        for old_page in matching_pages:
            try:
                old_page.close()
            except Exception:
                pass
    return page


def _start_fresh_chat(
    page: Any,
    engine: str,
    log_fn: Callable[[str], None],
    heartbeat_fn: Optional[Callable[[], None]] = None,
) -> Any:
    """
    Opens a clean New Chat thread in the current engine tab (via SPA button first,
    falling back to direct URL navigation) so prior turns/reference attachments cannot bias this shot.
    """
    engine_cfg = AI_ENGINES.get(engine, AI_ENGINES["gemini"])
    target_url = engine_cfg["url"]

    def _on_existing_thread() -> bool:
        try:
            cur_u = (page.url or "").lower()
        except Exception:
            cur_u = ""
        if engine == "chatgpt" and ("/c/" in cur_u or "/g/" in cur_u):
            return True
        if engine == "muse":
            clean_u = cur_u.rstrip("/")
            if ("/thread/" in clean_u and not clean_u.endswith("/thread/new")) or clean_u in (
                "https://muse.ai",
                "https://www.muse.ai",
            ):
                return True
        return False

    try:
        before = _inspect_generation_dom(page)
        if (
            not before.get("domError")
            and not _on_existing_thread()
            and int(before.get("userCount") or 0) == 0
            and int(before.get("assistantCount") or 0) == 0
            and _find_chat_input(page) is not None
        ):
            _clear_composer_attachments(page)
            return page
    except Exception:
        pass

    log_fn(f"Opening fresh {engine.capitalize()} New Chat for isolated shot...")
    clicked_new = False
    if engine != "muse":
        try:
            clicked_new = bool(
                page.evaluate(
                    """() => {
                        const isReady = (el) => Boolean(
                            el && el.offsetParent !== null && !el.disabled && el.getAttribute('aria-disabled') !== 'true'
                        );
                        const exactSelectors = [
                            'button[data-testid="create-new-chat-button"]',
                            'a[data-testid="create-new-chat-button"]',
                            'button[data-test-id="new-chat-button"]',
                            'a[data-test-id="new-chat-button"]',
                            'button[aria-label="New chat"]',
                            'a[aria-label="New chat"]',
                            'button[aria-label="Cuộc trò chuyện mới"]',
                            'a[aria-label="Cuộc trò chuyện mới"]'
                        ];
                        for (const s of exactSelectors) {
                            for (const el of document.querySelectorAll(s)) {
                                if (isReady(el)) {
                                    el.click();
                                    return true;
                                }
                            }
                        }
                        const textMatches = Array.from(document.querySelectorAll('a, button'));
                        for (const el of textMatches) {
                            if (!isReady(el)) continue;
                            const txt = (el.innerText || '').trim().toLowerCase();
                            const aria = (el.getAttribute('aria-label') || '').trim().toLowerCase();
                            if (txt === 'new chat' || txt === 'cuộc trò chuyện mới' || aria === 'new chat' || aria === 'cuộc trò chuyện mới') {
                                el.click();
                                return true;
                            }
                        }
                        const fallbackSelectors = [
                            'a[href="/app"]',
                            'a[href="/"]'
                        ];
                        for (const s of fallbackSelectors) {
                            for (const el of document.querySelectorAll(s)) {
                                if (isReady(el)) {
                                    el.click();
                                    return true;
                                }
                            }
                        }
                        return false;
                    }"""
                )
            )
        except Exception:
            clicked_new = False

    if clicked_new:
        for _ in range(12):
            time.sleep(0.2)
            try:
                cur = _inspect_generation_dom(page)
                if (
                    not cur.get("domError")
                    and not _on_existing_thread()
                    and int(cur.get("userCount") or 0) == 0
                    and int(cur.get("assistantCount") or 0) == 0
                    and _find_chat_input(page) is not None
                ):
                    _clear_composer_attachments(page)
                    return page
            except Exception:
                break

    # Fallback: clean navigation to engine home URL
    if heartbeat_fn:
        heartbeat_fn()
    try:
        page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
    except Exception as exc:
        logger.debug("_start_fresh_chat goto note for %s: %s", engine, exc)
    for _ in range(15):
        if heartbeat_fn:
            heartbeat_fn()
        if _find_chat_input(page) is not None:
            break
        time.sleep(0.3)
    _clear_composer_attachments(page)
    return page


def _find_chat_input(page: Any) -> Any:
    selectors = [
        "rich-textarea div[contenteditable='true']",
        "div.ql-editor[contenteditable='true']",
        "div.ProseMirror[contenteditable='true']",
        "textarea#prompt-textarea",
        "div#prompt-textarea[contenteditable='true']",
        "div[contenteditable='true'][role='textbox']",
        "textarea[aria-label='Message']",
        "textarea[placeholder]",
        "textarea",
    ]
    for sel in selectors:
        try:
            for el in page.query_selector_all(sel):
                try:
                    if not el.is_visible():
                        continue
                    box = el.bounding_box()
                    if box and (box.get("width", 0) < 20 or box.get("height", 0) < 10):
                        continue
                    return el
                except Exception:
                    continue
        except Exception:
            continue
    return None


def _is_login_screen(page: Any, engine: str) -> bool:
    """
    Returns True only when the page is genuinely at a sign-in / login screen
    (URL matches login/auth endpoints OR DOM shows an unauthenticated sign-in prompt
    without logged-in composer/navigation controls).
    """
    try:
        if page.is_closed():
            return False
    except Exception:
        return False

    try:
        url_lower = (page.url or "").lower()
    except Exception:
        url_lower = ""

    if any(
        x in url_lower
        for x in (
            "accounts.google.com",
            "auth0.com",
            "meta.com/login",
            "/login",
            "/log-in",
            "/auth/",
            "signin",
        )
    ):
        return True

    try:
        return bool(
            page.evaluate(
                """() => {
                    const txt = (document.body?.innerText || '').slice(0, 2000).toLowerCase();
                    const hasComposerOrAuthedNav = Boolean(
                        document.querySelector(
                            'textarea[aria-label="Message"], rich-textarea, div#prompt-textarea, ' +
                            'button[aria-label="Settings"], button[data-testid="hatch-dock-more"], ' +
                            'a[href="/library/artifacts"]'
                        )
                    );
                    if (hasComposerOrAuthedNav) return false;

                    const btns = Array.from(document.querySelectorAll('a, button'));
                    for (const el of btns) {
                        if (!el || el.offsetParent === null) continue;
                        const label = ((el.innerText || '') + ' ' + (el.getAttribute('aria-label') || '')).trim().toLowerCase();
                        if (
                            label === 'log in' ||
                            label === 'sign in' ||
                            label === 'đăng nhập' ||
                            label.includes('continue with google') ||
                            label.includes('continue with meta') ||
                            label.includes('sign in with google') ||
                            label.includes('log in with meta')
                        ) {
                            return true;
                        }
                    }
                    if (/\\b(sign in|log in)\\s+to\\s+continue\\b/i.test(txt)) {
                        return true;
                    }
                    return false;
                }"""
            )
        )
    except Exception:
        return False


def _ensure_authenticated(
    page: Any,
    engine: str,
    slot_id: int = 1,
    cdp_port: int = CDP_PORT,
    *,
    context: Any = None,
    log_fn: Optional[Callable[[str], None]] = None,
    heartbeat_fn: Optional[Callable[[], None]] = None,
) -> Any:
    """
    Ensures the target engine tab is authenticated and has a live chat composer.
    If the SPA renders blank/stalls without redirecting to login, automatically tries:
      1) page.reload()
      2) opening a fresh tab at the engine URL and closing the broken tab
    Raises `ProviderAuthError` ONLY when genuinely on a login screen, and `RuntimeError`
    when the page fails transiently so the job can continue smoothly without pausing.
    """
    label = AI_ENGINES.get(engine, AI_ENGINES["gemini"])["label"]
    target_url = AI_ENGINES.get(engine, AI_ENGINES["gemini"])["url"]

    def _hb() -> None:
        if heartbeat_fn:
            heartbeat_fn()

    def _wait_input(target_page: Any, max_seconds: int) -> bool:
        for _ in range(max_seconds):
            _hb()
            if _find_chat_input(target_page) is not None:
                return True
            time.sleep(1.0)
        return False

    try:
        url_lower = (page.url or "").lower()
    except Exception:
        url_lower = ""

    if _is_login_screen(page, engine):
        raise ProviderAuthError(
            f"{label} redirected to sign-in on Slot #{slot_id} (:{cdp_port}) ({page.url}). "
            f"Sign into {label} in Chrome Slot #{slot_id} (:{cdp_port}) and click Resume."
        )

    # Recover automatically if Gemini tab drifted onto a non-chat subpage (e.g. /usage, /gems, /saved-info)
    if engine == "gemini" and any(
        sub in url_lower
        for sub in ("/usage", "/saved-info", "/gems", "/extensions", "/updates", "/mystuff", "/sharing")
    ):
        try:
            _hb()
            page.goto(AI_ENGINES["gemini"]["url"], wait_until="domcontentloaded", timeout=25000)
        except Exception:
            pass

    if engine == "muse" and any(
        sub in url_lower for sub in ("/feed", "/ideas", "/goals", "/library")
    ):
        try:
            _hb()
            page.goto(AI_ENGINES["muse"]["url"], wait_until="domcontentloaded", timeout=25000)
        except Exception:
            pass

    if _wait_input(page, 8):
        return page

    if _is_login_screen(page, engine):
        raise ProviderAuthError(
            f"No active chat input found on {label} Slot #{slot_id} (:{cdp_port}) ({page.url}). "
            f"Please sign into {label} in Chrome Slot #{slot_id} (:{cdp_port}) and click Resume."
        )

    # Auto-Recovery Step 1: Reload current tab cleanly
    try:
        cur_url = page.url or target_url
    except Exception:
        cur_url = target_url
    if log_fn:
        log_fn(f"{label} composer missing on Slot #{slot_id} ({cur_url}); auto-reloading page...")
    _hb()
    try:
        if not page.is_closed():
            page.reload(wait_until="domcontentloaded", timeout=30000)
    except Exception as exc:
        logger.debug("Auto-reload note for %s Slot #%s: %s", engine, slot_id, exc)

    if _wait_input(page, 8):
        if log_fn:
            log_fn(f"{label} page recovered after auto-reload on Slot #{slot_id}.")
        return page

    if _is_login_screen(page, engine):
        raise ProviderAuthError(
            f"{label} requires sign-in after reload on Slot #{slot_id} (:{cdp_port}). "
            f"Please sign into {label} in Chrome Slot #{slot_id} (:{cdp_port}) and click Resume."
        )

    # Auto-Recovery Step 2: Open fresh tab at engine URL & close broken tab
    if context is not None:
        if log_fn:
            log_fn(f"{label} page still unresponsive after reload on Slot #{slot_id}; opening fresh tab...")
        _hb()
        new_page = context.new_page()
        try:
            new_page.set_default_timeout(15000)
        except Exception:
            pass
        try:
            new_page.goto(target_url, wait_until="domcontentloaded", timeout=35000)
        except Exception as exc:
            logger.debug("Fresh tab goto note for %s Slot #%s: %s", engine, slot_id, exc)
        try:
            if not page.is_closed():
                page.close()
        except Exception:
            pass

        if _wait_input(new_page, 10):
            if log_fn:
                log_fn(f"{label} recovered in a fresh tab on Slot #{slot_id}.")
            return new_page

        if _is_login_screen(new_page, engine):
            raise ProviderAuthError(
                f"{label} redirected to sign-in on fresh tab in Slot #{slot_id} (:{cdp_port}). "
                f"Please sign into {label} in Chrome Slot #{slot_id} (:{cdp_port}) and click Resume."
            )

    raise RuntimeError(
        f"{label} page failed to load chat composer after auto-reload and fresh tab on Slot #{slot_id} (:{cdp_port})."
    )


def _clear_composer_attachments(page: Any) -> None:
    """Removes any residual uploaded file chip from the chat composer before starting a new turn."""
    try:
        page.evaluate(
            """() => {
                const removeSelectors = [
                    'uploader-file-preview button[aria-label*="Remove" i]',
                    'uploader-file-preview button[aria-label*="Delete" i]',
                    'uploader-file-preview button[aria-label*="Xóa" i]',
                    'uploader-file-preview button',
                    '.file-preview-container button[aria-label*="Remove" i]',
                    'form button[aria-label*="Remove file" i]',
                    'form button[aria-label*="Remove attachment" i]',
                    'button[aria-label="Remove attachment"]',
                    'form button[aria-label*="Xóa tệp" i]',
                    '[data-testid*="remove-attachment"]'
                ];
                for (const sel of removeSelectors) {
                    const btns = document.querySelectorAll(sel);
                    btns.forEach(b => {
                        if (b && b.offsetParent !== null) {
                            try { b.click(); } catch (e) {}
                        }
                    });
                }
            }"""
        )
        time.sleep(0.3)
    except Exception:
        pass


def _has_composer_attachment(page: Any) -> bool:
    try:
        return bool(
            page.evaluate(
                """() => {
                    const selectors = [
                        'uploader-file-preview',
                        'uploader-file-preview-container',
                        '.file-preview-container',
                        '.attachment-preview',
                        '[data-test-id*="file-preview"]',
                        '[data-testid*="attachment"]',
                        'form button[aria-label*="Remove file" i]',
                        'form button[aria-label*="Remove attachment" i]',
                        'button[aria-label="Remove attachment"]',
                        'form button[aria-label*="Xóa tệp" i]',
                        'form img[src^="blob:"]',
                        'form img[src*="oaiusercontent"]',
                        'form img[src*="/backend-api/estuary/"]',
                        'form [style*="background-image: url(\\"blob:"]',
                        'rich-textarea img',
                        'input-container img'
                    ];
                    for (const s of selectors) {
                        const el = document.querySelector(s);
                        if (el && el.offsetParent !== null) return true;
                    }
                    return false;
                }"""
            )
        )
    except Exception:
        return False


def _wait_for_upload_settled(page: Any, timeout_sec: float = 14.0) -> None:
    """
    Waits until the attached reference image finishes uploading into the chat composer
    (checking spinners, progressbars, aria-busy flags, and send-button upload locks).
    """
    time.sleep(0.45)
    deadline = time.time() + timeout_sec
    settled_streak = 0
    while time.time() < deadline:
        try:
            uploading = page.evaluate(
                """() => {
                    const spinners = document.querySelectorAll(
                        'uploader-file-preview mat-progress-spinner, ' +
                        'uploader-file-preview [role="progressbar"], ' +
                        'uploader-file-preview [aria-busy="true"], ' +
                        '.file-preview-container [role="progressbar"], ' +
                        '.file-preview-container [aria-busy="true"], ' +
                        'form [role="progressbar"], ' +
                        'form [aria-busy="true"], ' +
                        'form svg.animate-spin, ' +
                        'rich-textarea mat-progress-spinner, ' +
                        'input-container mat-progress-spinner'
                    );
                    for (const sp of spinners) {
                        if (sp && sp.offsetParent !== null) return true;
                    }
                    const preview = document.querySelector('uploader-file-preview, .file-preview-container, form img[src^="blob:"]');
                    if (preview && preview.offsetParent !== null) {
                        const st = window.getComputedStyle(preview);
                        if (parseFloat(st.opacity || '1') < 0.85) return true;
                    }
                    const sendBtn = document.querySelector('button[data-testid="send-button"], button[aria-label="Send"]');
                    if (sendBtn && sendBtn.offsetParent !== null && (sendBtn.disabled || sendBtn.getAttribute('aria-disabled') === 'true')) {
                        const hasImgPreview = Boolean(document.querySelector('form img[src^="blob:"], form button[aria-label*="Remove file" i], form button[aria-label*="Remove attachment" i], button[aria-label="Remove attachment"]'));
                        if (hasImgPreview) return true;
                    }
                    return false;
                }"""
            )
            if not uploading:
                settled_streak += 1
                if settled_streak >= 2:
                    return
            else:
                settled_streak = 0
        except Exception:
            return
        time.sleep(0.35)


def _prepare_cdp_reference_payload(path_obj: Path) -> tuple[bytes, str, str]:
    """
    Optimizes oversized reference images (>900 KB or >1536px max edge) into a crisp <=1536px JPEG
    in memory so browser paste/upload finishes in <0.8s without stalling Gemini's upload XHR.
    """
    raw_bytes = path_obj.read_bytes()
    mime_type = mimetypes.guess_type(str(path_obj))[0] or "image/jpeg"
    try:
        with Image.open(BytesIO(raw_bytes)) as im:
            w, h = im.size
            if len(raw_bytes) <= 900 * 1024 and max(w, h) <= 1536 and mime_type in ("image/jpeg", "image/png", "image/webp"):
                return raw_bytes, path_obj.name, mime_type
            rgb = im.convert("RGB")
            if max(w, h) > 1536:
                rgb.thumbnail((1536, 1536), Image.Resampling.LANCZOS)
            buf = BytesIO()
            rgb.save(buf, format="JPEG", quality=90, optimize=True)
            stem = path_obj.stem
            return buf.getvalue(), f"{stem}.jpg", "image/jpeg"
    except Exception:
        return raw_bytes, path_obj.name, mime_type


def _attach_reference_image(
    page: Any,
    ref_image_path: str,
    log_fn: Callable[[str], None],
) -> bool:
    path_obj = Path(ref_image_path).resolve()
    if not path_obj.exists():
        return False

    _clear_composer_attachments(page)
    payload_bytes, upload_name, mime_type = _prepare_cdp_reference_payload(path_obj)

    # Prefer direct <input type="file"> inside active visible composer form first when available (uses native browser file pipeline without huge JS base64 strings)
    tmp_upload_path: Optional[Path] = None
    try:
        active_form = None
        for frm in page.query_selector_all("form"):
            try:
                fbox = frm.bounding_box()
                if fbox and fbox.get("width", 0) >= 50 and fbox.get("height", 0) >= 20:
                    if frm.query_selector('div[contenteditable="true"], textarea'):
                        active_form = frm
            except Exception:
                continue
        file_inputs = (
            (active_form.query_selector_all('input[type="file"]') if active_form else [])
            or page.query_selector_all('form input[type="file"]')
            or page.query_selector_all('input[type="file"]')
        )
        chosen_input = None
        for fi in file_inputs:
            try:
                if fi.is_disabled():
                    continue
                aria_lbl = (fi.get_attribute("aria-label") or "").lower()
                if any(tok in aria_lbl for tok in ("take a photo", "camera", "chụp ảnh")):
                    continue
                acc = (fi.get_attribute("accept") or "").lower().strip()
                if "attach photos" in aria_lbl or acc == "image/*":
                    chosen_input = fi
                    break
            except Exception:
                continue
        if chosen_input is None:
            for fi in file_inputs:
                try:
                    if fi.is_disabled():
                        continue
                    aria_lbl = (fi.get_attribute("aria-label") or "").lower()
                    if any(tok in aria_lbl for tok in ("take a photo", "camera", "chụp ảnh")):
                        continue
                    acc = (fi.get_attribute("accept") or "").lower()
                    if not acc or "image" in acc or ".png" in acc or ".jpg" in acc or "*" in acc:
                        chosen_input = fi
                        break
                except Exception:
                    continue
        if chosen_input is None and file_inputs:
            chosen_input = file_inputs[-1]
        if chosen_input is not None:
            target_file_str = str(path_obj)
            if payload_bytes is not None and (upload_name != path_obj.name or len(payload_bytes) != path_obj.stat().st_size):
                tmp_fd = tempfile.NamedTemporaryFile(prefix="_studio_ref_", suffix=".jpg", delete=False)
                tmp_upload_path = Path(tmp_fd.name)
                tmp_fd.write(payload_bytes)
                tmp_fd.close()
                target_file_str = str(tmp_upload_path)
            chosen_input.set_input_files(target_file_str)
            for _ in range(14):
                time.sleep(0.25)
                if _has_composer_attachment(page):
                    _wait_for_upload_settled(page)
                    log_fn(f"Attached reference image: {path_obj.name}")
                    return True
    except Exception:
        pass
    finally:
        if tmp_upload_path is not None:
            try:
                tmp_upload_path.unlink(missing_ok=True)
            except Exception:
                pass

    # Fallback Strategy 2: Synthetic ClipboardEvent('paste') onto rich-textarea / contenteditable
    try:
        input_box = _find_chat_input(page)
        if input_box:
            try:
                input_box.click(timeout=2000)
            except Exception:
                pass
            time.sleep(0.15)

        raw_b64 = base64.b64encode(payload_bytes).decode("ascii")
        pasted = page.evaluate(
            """({ b64, fileName, mimeType }) => {
                const selectors = [
                    "rich-textarea div[contenteditable='true']",
                    "div.ql-editor[contenteditable='true']",
                    "div.ProseMirror[contenteditable='true']",
                    "div#prompt-textarea[contenteditable='true']",
                    "textarea#prompt-textarea",
                    "div[contenteditable='true'][role='textbox']",
                    "textarea"
                ];
                let target = document.activeElement;
                for (const s of selectors) {
                    for (const el of document.querySelectorAll(s)) {
                        if (el && el.offsetParent !== null) {
                            const r = el.getBoundingClientRect();
                            if (r.width >= 20 && r.height >= 10) {
                                target = el;
                                break;
                            }
                        }
                    }
                    if (target && target !== document.activeElement) break;
                }
                if (!target) return false;
                target.focus();

                const bin = atob(b64);
                const bytes = new Uint8Array(bin.length);
                for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
                const file = new File([bytes], fileName, { type: mimeType });
                const dt = new DataTransfer();
                dt.items.add(file);

                const pasteEvent = new ClipboardEvent('paste', {
                    bubbles: true,
                    cancelable: true,
                    clipboardData: dt
                });
                target.dispatchEvent(pasteEvent);
                return true;
            }""",
            {"b64": raw_b64, "fileName": upload_name, "mimeType": mime_type},
        )
        if pasted:
            for _ in range(14):
                time.sleep(0.25)
                if _has_composer_attachment(page):
                    _wait_for_upload_settled(page)
                    log_fn(f"Attached reference image: {path_obj.name}")
                    return True
    except Exception as exc:
        logger.debug("Clipboard paste fallback note: %s", exc)

    return False


def _ensure_gemini_fast_mode(page: Any, log_fn: Callable[[str], None]) -> None:
    """
    Checks Gemini's active model switcher pill and switches away from `Thinking` / `Pro`
    to `Fast` / `Flash` when needed so image generation tools stay reliably attached.
    """
    try:
        current_mode = page.evaluate(
            """() => {
                const selectors = [
                    'bard-mode-switcher button',
                    '[data-test-id*="bard-mode-menu-button"]',
                    'button[aria-label*="mode" i]',
                    'button.input-area-switch'
                ];
                for (const sel of selectors) {
                    const btns = Array.from(document.querySelectorAll(sel));
                    for (const btn of btns) {
                        if (!btn || btn.offsetParent === null) continue;
                        const txt = (btn.innerText || '').trim();
                        if (!txt || txt.length > 48) continue;
                        if (/(thinking|tư duy|deep research|\\bpro\\b)/i.test(txt) && !/(fast|flash|nhanh)/i.test(txt)) {
                            btn.click();
                            return txt;
                        }
                    }
                }
                return '';
            }"""
        )
        if not current_mode:
            return
        time.sleep(0.35)
        switched = bool(
            page.evaluate(
                """() => {
                    const items = Array.from(document.querySelectorAll(
                        '[role="menuitem"], [role="menuitemradio"], [role="option"], button.mat-mdc-menu-item, bard-mode-list-button button'
                    ));
                    for (const item of items) {
                        if (!item || item.offsetParent === null) continue;
                        const txt = (item.innerText || '').trim();
                        if (/(fast|flash|nhanh)/i.test(txt) && !/(thinking|tư duy|deep research)/i.test(txt)) {
                            item.click();
                            return true;
                        }
                    }
                    return false;
                }"""
            )
        )
        if switched:
            time.sleep(0.35)
            log_fn(
                f"Switched Gemini model from '{current_mode}' to Fast/Flash for reliable image generation."
            )
        else:
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
    except Exception:
        pass


def _send_chat_message(page: Any, message: str, has_attachment: bool = False) -> None:
    input_box = _find_chat_input(page)
    if not input_box:
        raise ProviderAuthError("Chat input box disappeared before sending prompt.")

    single_line = " ".join(line.strip() for line in message.splitlines() if line.strip())

    # Focus-independent DOM text injection (works reliably even when Chrome window is occluded/backgrounded on macOS)
    inserted = False
    try:
        inserted = bool(
            page.evaluate(
                """(text) => {
                    const selectors = [
                        "rich-textarea div[contenteditable='true']",
                        "div.ql-editor[contenteditable='true']",
                        "div.ProseMirror[contenteditable='true']",
                        "div#prompt-textarea[contenteditable='true']",
                        "textarea#prompt-textarea",
                        "div[contenteditable='true'][role='textbox']",
                        "textarea[aria-label='Message']",
                        "textarea[placeholder]",
                        "textarea"
                    ];
                    let el = null;
                    for (const s of selectors) {
                        for (const cand of document.querySelectorAll(s)) {
                            if (cand && cand.offsetParent !== null) {
                                const r = cand.getBoundingClientRect();
                                if (r.width >= 20 && r.height >= 10) {
                                    el = cand;
                                    break;
                                }
                            }
                        }
                        if (el) break;
                    }
                    if (!el) return false;
                    el.focus();
                    const tag = (el.tagName || '').toLowerCase();
                    if (tag === 'textarea' || tag === 'input') {
                        const proto = tag === 'textarea' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                        const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                        if (setter) setter.call(el, text);
                        else el.value = text;
                        el.dispatchEvent(new InputEvent('input', { bubbles: true, data: text, inputType: 'insertText' }));
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                        return (el.value || '').trim().length > 0;
                    }

                    const sel = window.getSelection();
                    const range = document.createRange();
                    range.selectNodeContents(el);
                    sel.removeAllRanges();
                    sel.addRange(range);
                    document.execCommand('delete', false);
                    document.execCommand('insertText', false, text);

                    if (((el.innerText || '').trim()).length === 0) {
                        el.textContent = text;
                        el.dispatchEvent(new InputEvent('beforeinput', { bubbles: true, cancelable: true, inputType: 'insertText', data: text }));
                        el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: text }));
                    }
                    return ((el.innerText || el.textContent || '').trim()).length > 0;
                }""",
                single_line,
            )
        )
    except Exception:
        inserted = False

    if not inserted:
        try:
            input_box.click(timeout=2000)
        except Exception:
            pass
        page.keyboard.insert_text(single_line)

    # Wait up to ~9.5s when an image attachment is finishing upload (or ~2.4s text-only) for Send button to unlock
    max_polls = 68 if (has_attachment or _has_composer_attachment(page)) else 18
    sent = False
    saw_disabled_btn = False
    for _ in range(max_polls):
        time.sleep(0.14)
        try:
            res_state = page.evaluate(
                """() => {
                    const selectors = [
                        'button[data-testid="send-button"]',
                        'button.send-button:not(.stop)',
                        'button[aria-label*="Send message" i]',
                        'button[aria-label*="Send prompt" i]',
                        'button[aria-label="Send"]',
                        'button[aria-label*="Gửi tin nhắn" i]',
                        'button[aria-label*="Gửi" i]',
                        'form button[type="submit"]',
                        'button[type="submit"]'
                    ];
                    let foundDisabled = false;
                    for (const s of selectors) {
                        for (const btn of document.querySelectorAll(s)) {
                            if (btn && btn.offsetParent !== null) {
                                const r = btn.getBoundingClientRect();
                                if (r.width < 8 || r.height < 8) continue;
                                if (!btn.disabled && btn.getAttribute('aria-disabled') !== 'true') {
                                    btn.click();
                                    return 'sent';
                                }
                                foundDisabled = true;
                            }
                        }
                    }
                    return foundDisabled ? 'disabled' : 'missing';
                }"""
            )
            if res_state == "sent":
                sent = True
                break
            if res_state == "disabled":
                saw_disabled_btn = True
        except Exception:
            continue

    if not sent and not saw_disabled_btn:
        page.keyboard.press("Enter")


def _inspect_generation_dom(page: Any) -> Dict[str, Any]:
    try:
        if page.is_closed():
            return {
                "domError": "Browser tab closed.",
                "userCount": 0,
                "assistantCount": 0,
                "streaming": False,
                "stopVisible": False,
                "sendReady": False,
                "actionBarVisible": False,
                "errorBanner": "",
                "latestText": "",
                "images": [],
                "loadingImagesCount": 0,
                "brokenImagesCount": 0,
            }
        return page.evaluate(
            """() => {
                const isTrulyVisible = (el) => {
                    if (!el || el.offsetParent === null) return false;
                    const rect = el.getBoundingClientRect();
                    if (rect.width < 8 || rect.height < 8) return false;
                    const st = window.getComputedStyle(el);
                    return st.visibility !== 'hidden' && st.display !== 'none' && parseFloat(st.opacity || '1') > 0.05;
                };

                const userSelectors = [
                    'user-query',
                    '.user-query-container',
                    '[data-message-author-role="user"]',
                    '[data-message-item="true"][data-message-role="user"]',
                    '[data-content-search-turn-key]'
                ];
                let userCount = 0;
                for (const us of userSelectors) {
                    const foundU = document.querySelectorAll(us);
                    if (foundU.length > 0) {
                        userCount = foundU.length;
                        break;
                    }
                }

                const turnSelectors = [
                    'model-response',
                    '[data-message-author-role="assistant"]',
                    '[data-message-item="true"][data-message-role="assistant"]',
                    '[data-response-body]',
                    '.response-container',
                    'message-content',
                    '[data-testid="generated-image-gallery"]'
                ];
                let turns = [];
                for (const ts of turnSelectors) {
                    const found = Array.from(document.querySelectorAll(ts));
                    if (found.length > 0) {
                        turns = found;
                        break;
                    }
                }

                const lastTurn = turns.length > 0 ? turns[turns.length - 1] : null;
                const turnRoot = lastTurn
                    ? (lastTurn.closest('[data-content-search-turn-key]') ||
                       lastTurn.closest('article[data-testid^="conversation-turn-"]') ||
                       lastTurn)
                    : null;
                const turnStateEl = turnRoot
                    ? (turnRoot.closest('[data-talvt-turn-state]') ||
                       turnRoot.querySelector('[data-talvt-turn-state]'))
                    : null;
                const turnState = turnStateEl
                    ? (turnStateEl.getAttribute('data-talvt-turn-state') || '').toLowerCase()
                    : '';
                let latestText = '';
                if (lastTurn) {
                    const msgContent = lastTurn.querySelector('message-content, .model-response-text, .markdown') || lastTurn;
                    latestText = (msgContent.innerText || '').trim();
                }

                // 1. Check active composer Stop button
                const stopBtnSelectors = [
                    'button.send-button.stop',
                    'button[data-testid="hatch-composer-stop-button"]',
                    'button[aria-label*="Stop" i]',
                    'button[aria-label*="Dừng" i]',
                    'button[aria-label*="Ngừng" i]',
                    'button[data-testid="stop-button"]'
                ];
                let stopVisible = false;
                for (const s of stopBtnSelectors) {
                    const btn = document.querySelector(s);
                    if (isTrulyVisible(btn) && !btn.disabled && btn.getAttribute('aria-disabled') !== 'true') {
                        stopVisible = true;
                        break;
                    }
                }

                // 2. Check if Send / Mic / Voice composer button is back (idle composer state)
                let sendReady = false;
                if (!stopVisible) {
                    const idleComposerSelectors = [
                        'button[data-testid="send-button"]',
                        'button.send-button:not(.stop)',
                        'button[aria-label*="Send" i]',
                        'button[aria-label*="Gửi" i]',
                        'button[aria-label*="Start Voice" i]',
                        'button[aria-label*="Dictate" i]',
                        'button[aria-label*="Microphone" i]',
                        'button[aria-label*="Micro" i]'
                    ];
                    for (const cs of idleComposerSelectors) {
                        const cbtn = document.querySelector(cs);
                        if (isTrulyVisible(cbtn)) {
                            sendReady = true;
                            break;
                        }
                    }
                }

                // 3. Check active spinners/loaders inside the LAST assistant turn only
                let streaming = stopVisible || Boolean(turnState && turnState !== 'complete');
                if (!streaming && lastTurn) {
                    const loaderSelectors = [
                        'mat-progress-bar',
                        'mat-progress-spinner',
                        '.image-generation-loader',
                        '.generated-image-loading',
                        '.result-streaming',
                        '.streaming-indicator',
                        '[class*="imagegen"] [class*="animate-pulse"]',
                        '[class*="imagegen"] [class*="shimmer"]',
                        '[data-testid*="image-gen-loading"]',
                        '[aria-busy="true"]'
                    ];
                    for (const ls of loaderSelectors) {
                        const loader = lastTurn.querySelector(ls);
                        if (isTrulyVisible(loader)) {
                            streaming = true;
                            break;
                        }
                    }
                }

                // 4. Check completion action bar in lastTurn (supports ChatGPT 2026 turnRoot + Gemini message-actions)
                let actionBarVisible = false;
                if (lastTurn && !stopVisible) {
                    const actionRoot = turnRoot || lastTurn;
                    const actionSelectors = [
                        'message-actions button',
                        'button[data-testid="copy-turn-action-button"]',
                        'button[data-testid="good-response-turn-action-button"]',
                        'button[aria-label="React"]',
                        'button[aria-label="Reply"]',
                        'button[aria-label^="Open generated image"]',
                        'button[aria-label="Copy image"]',
                        'button[aria-label="Download"]',
                        'button[aria-label="Copy message"]',
                        'button[aria-label*="Sao chép hình ảnh" i]',
                        'button[aria-label*="Tải xuống" i]',
                        'button[aria-label*="Good response" i]',
                        'button[aria-label*="Bad response" i]',
                        'button[aria-label*="Copy" i]',
                        'button[aria-label*="Redo" i]',
                        'button[aria-label*="Regenerate" i]',
                        'button[aria-label*="Sao chép" i]',
                        'button[aria-label*="Thích" i]',
                        'button[aria-label*="Thử lại" i]'
                    ];
                    for (const asel of actionSelectors) {
                        const abtn = actionRoot.querySelector(asel);
                        if (isTrulyVisible(abtn)) {
                            actionBarVisible = true;
                            break;
                        }
                    }
                    if (!actionBarVisible && turnState === 'complete') {
                        actionBarVisible = true;
                    }
                    if (actionBarVisible) {
                        streaming = false;
                    }
                }

                // 5. Check error banners / rate-limit alerts
                let errorBanner = '';
                const errSelectors = [
                    '[role="alert"]',
                    '.error-container',
                    '.response-error',
                    '.model-response-error'
                ];
                for (const es of errSelectors) {
                    const els = Array.from(document.querySelectorAll(es));
                    for (const el of els) {
                        if (!isTrulyVisible(el)) continue;
                        const txt = (el.innerText || '').trim();
                        if (!txt) continue;
                        if (/(error|went wrong|try again|limit|too many|failed|unable|sign in|đã xảy ra lỗi|thử lại|giới hạn)/i.test(txt)) {
                            errorBanner = txt.slice(0, 180);
                            break;
                        }
                    }
                    if (errorBanner) break;
                }

                // Scan assistant images only (never collect user query attachments, composer previews, or dialogs)
                const forbiddenAncestor = 'user-query, user-query-content, user-query-file-preview, .user-query-container, .query-content, .file-preview, .attachment-preview, [data-message-author-role="user"], [data-message-item="true"][data-message-role="user"], rich-textarea, uploader, uploader-file-preview, mat-dialog-container, [role="dialog"]:not([class*="chat-frame"]), header, nav, aside';
                const assistantWidgetSelector = 'generated-image, single-image, model-response, [data-message-author-role="assistant"], [data-message-item="true"][data-message-role="assistant"], button[aria-label^="Open generated image"], [data-response-body], [data-testid="generated-image-gallery"], [data-testid="generated-image-preview"], .response-container, [class*="imagegen"], article[data-testid^="conversation-turn-"]:has([data-message-author-role="assistant"])';
                const rawImgs = Array.from(document.querySelectorAll('img'));
                const images = [];
                const seenSrcs = new Set();
                let loadingImagesCount = 0;
                let blurredLoadingCount = 0;
                let brokenImagesCount = 0;

                for (const img of rawImgs) {
                    if (img.closest(forbiddenAncestor)) continue;
                    const inGeneratedWidget = Boolean(img.closest(assistantWidgetSelector));
                    const inAssistantTurn = turns.length > 0 ? turns.some((t) => t.contains(img)) : inGeneratedWidget;
                    if (!inAssistantTurn && !inGeneratedWidget) continue;
                    const src = img.currentSrc || img.src || '';
                    if (!src) continue;
                    const lower = src.toLowerCase();
                    if (
                        lower.includes('avatar') ||
                        lower.includes('favicon') ||
                        lower.includes('profile_photo') ||
                        lower.includes('/ogw/') ||
                        lower.includes('gstatic.com/lamda') ||
                        lower.endsWith('.svg')
                    ) {
                        continue;
                    }
                    const rect = img.getBoundingClientRect();
                    const nw = img.naturalWidth || 0;
                    const nh = img.naturalHeight || 0;
                    const inLastTurn = Boolean(lastTurn && lastTurn.contains(img));

                    const imgStyle = window.getComputedStyle(img);
                    const imgFilter = (imgStyle.filter || '').toLowerCase();
                    const parentEl = img.parentElement;
                    const parentFilter = parentEl ? (window.getComputedStyle(parentEl).filter || '').toLowerCase() : '';
                    const isBlurred = (
                        (imgFilter.includes('blur(') && !imgFilter.includes('blur(0')) ||
                        (parentFilter.includes('blur(') && !parentFilter.includes('blur(0'))
                    );

                    if (inLastTurn && isBlurred && img.getAttribute('aria-hidden') !== 'true' && rect.width >= 80 && rect.height >= 80) {
                        blurredLoadingCount += 1;
                    } else if (img.complete && nw >= 256 && nh >= 256 && rect.width >= 80 && rect.height >= 80 && !isBlurred) {
                        if (!seenSrcs.has(src)) {
                            seenSrcs.add(src);
                            images.push({
                                src,
                                naturalWidth: nw,
                                naturalHeight: nh,
                                width: Math.round(rect.width),
                                height: Math.round(rect.height)
                            });
                        }
                    } else if (inLastTurn && !img.complete && rect.width >= 80 && rect.height >= 80) {
                        loadingImagesCount += 1;
                        streaming = true;
                    } else if (inLastTurn && img.complete && nw === 0 && (src.startsWith('http') || src.startsWith('blob:'))) {
                        brokenImagesCount += 1;
                    }
                }

                // Decorative ambient-glow blurred backdrop <img> must NOT block extraction once sharp image renders
                if (images.length === 0 && blurredLoadingCount > 0 && !actionBarVisible) {
                    loadingImagesCount += blurredLoadingCount;
                    streaming = true;
                }
                if (images.length > 0 && !stopVisible) {
                    streaming = false;
                }

                if (!streaming && images.length === 0 && /(creating image|generating image|getting started|đang tạo hình ảnh|đang tạo ảnh)/i.test(latestText) && !actionBarVisible) {
                    streaming = true;
                }

                let composerTextLen = 0;
                const compInputs = document.querySelectorAll(
                    "rich-textarea div[contenteditable='true'], div.ql-editor[contenteditable='true'], div.ProseMirror[contenteditable='true'], div#prompt-textarea[contenteditable='true'], div[contenteditable='true'][role='textbox'], textarea#prompt-textarea, textarea[aria-label='Message'], textarea"
                );
                for (const ci of compInputs) {
                    if (ci && ci.offsetParent !== null) {
                        const cr = ci.getBoundingClientRect();
                        if (cr.width >= 20 && cr.height >= 10) {
                            const rawVal = (ci.value !== undefined ? ci.value : (ci.innerText || '')).trim();
                            composerTextLen = rawVal.length;
                            break;
                        }
                    }
                }

                return {
                    domError: '',
                    userCount,
                    assistantCount: turns.length,
                    streaming,
                    stopVisible,
                    sendReady,
                    actionBarVisible,
                    composerTextLen,
                    errorBanner,
                    latestText,
                    images,
                    loadingImagesCount,
                    brokenImagesCount
                };
            }"""
        )
    except Exception as exc:
        return {
            "domError": str(exc)[:180],
            "userCount": 0,
            "assistantCount": 0,
            "streaming": False,
            "stopVisible": False,
            "sendReady": False,
            "actionBarVisible": False,
            "errorBanner": "",
            "latestText": "",
            "images": [],
            "loadingImagesCount": 0,
            "brokenImagesCount": 0,
        }


def _validate_candidate_bytes(
    raw_bytes: bytes,
    ref_dhash: Optional[str] = None,
    ref_info: Optional[Dict[str, Any]] = None,
    check_ref_similarity: bool = True,
    reference_strength: str = "balanced",
    soft_similarity_accept: bool = False,
) -> Optional[Dict[str, Any]]:
    if not raw_bytes or len(raw_bytes) < 4096:
        return None
    try:
        info = inspect_image_bytes(raw_bytes)
        if info["width"] < 256 or info["height"] < 256:
            return None
        if float(info.get("std_dev", 20.0)) < 6.0:
            return None
        if check_ref_similarity:
            if ref_info:
                sim = measure_image_similarity(
                    info,
                    ref_info,
                    reference_strength=reference_strength,
                )
                if sim["too_similar"]:
                    if soft_similarity_accept and not sim.get("is_verbatim_echo", False):
                        info["reference_similarity_warning"] = (
                            f"Close to input reference ({sim['reason']}) — kept on retry"
                        )
                    else:
                        raise ReferenceTooSimilarError(
                            f"Generated image is too similar to input reference ({sim['reason']}).",
                            similarity=sim,
                        )
            elif ref_dhash:
                dist = dhash_distance(info["dhash"], ref_dhash)
                if dist <= 4:
                    if soft_similarity_accept and dist > 1:
                        info["reference_similarity_warning"] = (
                            f"Close to input reference (dHash={dist}) — kept on retry"
                        )
                    else:
                        raise ReferenceTooSimilarError(
                            f"Generated image is too similar to input reference (dHash={dist}).",
                            similarity={
                                "dhash_dist": dist,
                                "is_verbatim_echo": dist <= 1,
                                "too_similar": True,
                            },
                        )
        info["raw_bytes"] = raw_bytes
        return info
    except ReferenceTooSimilarError:
        raise
    except Exception:
        return None


def normalize_gemini_asset_url(url: str) -> str:
    """
    Rewrites Google Gemini `googleusercontent.com` preview URLs (e.g. `=s1024-rj`,
    `=w825-h1024`, or `=d`) to clean inline `=s0` so the CDN serves the full-resolution
    master asset in memory WITHOUT `Content-Disposition: attachment` (`-d`).
    """
    if not url or not isinstance(url, str):
        return url
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower()
        if host != "googleusercontent.com" and not host.endswith(".googleusercontent.com"):
            return url
        path = parsed.path or ""
        first_seg = next((s for s in path.split("/") if s), "")
        if not (
            first_seg == "gg"
            or first_seg.startswith("gg-")
            or first_seg.startswith("rd-")
            or first_seg.startswith("aida")
            or first_seg.startswith("pw")
        ):
            return url

        # Strip any size/crop/download suffix after the final `=` and force pure inline `=s0`
        if "=" in path.rsplit("/", 1)[-1]:
            base_path = path.rsplit("=", 1)[0]
            new_path = f"{base_path}=s0"
        else:
            new_path = f"{path}=s0"

        return urlunparse(parsed._replace(path=new_path))
    except Exception:
        return url


def _build_full_res_googleusercontent_urls(src: str) -> List[str]:
    norm = normalize_gemini_asset_url(src)
    if not norm or norm == src:
        return []
    clean_s0 = re.sub(r"=s0-[^/?#]+", "=s0", norm)
    candidates: List[str] = []
    for cand in (clean_s0, norm):
        if cand and cand != src and cand not in candidates:
            candidates.append(cand)
    return candidates


def _inpage_fetch_bytes(page: Any, target_url: str) -> Optional[bytes]:
    try:
        b64_data = page.evaluate(
            """async (targetUrl) => {
                const ctrl = new AbortController();
                const timer = setTimeout(() => ctrl.abort(), 6500);
                const tryFetch = async (credMode) => {
                    const res = await fetch(targetUrl, {
                        credentials: credMode,
                        signal: ctrl.signal
                    });
                    if (!res.ok) return null;
                    const buf = await res.arrayBuffer();
                    if (!buf || buf.byteLength < 4096) return null;
                    const bytes = new Uint8Array(buf);
                    let binary = '';
                    const chunkSize = 0x8000;
                    for (let i = 0; i < bytes.length; i += chunkSize) {
                        binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize));
                    }
                    return btoa(binary);
                };
                try {
                    const isSameOrigin = targetUrl.startsWith('blob:') || targetUrl.startsWith(window.location.origin);
                    if (isSameOrigin) {
                        return (await tryFetch('same-origin')) || (await tryFetch('omit'));
                    }
                    return (await tryFetch('omit')) || (await tryFetch('include'));
                } catch (e) {
                    return null;
                } finally {
                    clearTimeout(timer);
                }
            }""",
            target_url,
        )
        if b64_data:
            return base64.b64decode(b64_data)
    except Exception:
        pass
    return None


def _inpage_canvas_extract_bytes(page: Any, target_src: str) -> Optional[bytes]:
    """
    Extracts lossless PNG pixels directly from an already-decoded `<img>` in the live DOM
    at its full `naturalWidth x naturalHeight` via offscreen `<canvas>`.
    Crucially, this works even when Gemini revokes a `blob:` URL immediately after decode
    (where `fetch(blobUrl)` throws `TypeError: Failed to fetch`).
    """
    if not target_src:
        return None
    try:
        data_url = page.evaluate(
            """(targetSrc) => {
                try {
                    const imgs = Array.from(document.querySelectorAll('img'));
                    let im = null;
                    for (let i = imgs.length - 1; i >= 0; i--) {
                        const cand = imgs[i];
                        if ((cand.currentSrc || cand.src || '') === targetSrc || (cand.src || '') === targetSrc) {
                            im = cand;
                            break;
                        }
                    }
                    if (!im || !im.complete || (im.naturalWidth || 0) < 256 || (im.naturalHeight || 0) < 256) {
                        return null;
                    }
                    const canvas = document.createElement('canvas');
                    canvas.width = im.naturalWidth;
                    canvas.height = im.naturalHeight;
                    const ctx = canvas.getContext('2d');
                    if (!ctx) return null;
                    ctx.drawImage(im, 0, 0);
                    const url = canvas.toDataURL('image/png');
                    return (url && url.startsWith('data:image/png;base64,')) ? url : null;
                } catch (e) {
                    return null;
                }
            }""",
            target_src,
        )
        if data_url and isinstance(data_url, str) and "," in data_url:
            b64_part = data_url.split(",", 1)[1]
            raw = base64.b64decode(b64_part)
            if raw and len(raw) >= 4096:
                return raw
    except Exception:
        pass
    return None


def _read_quarantine_download(
    qdir: Path,
    before_names: set[str],
    wait_sec: float = 6.0,
) -> Optional[bytes]:
    """
    Reads a newly downloaded image written into `qdir` by Chrome when CDP
    `Browser.setDownloadBehavior(allowAndName)` bypasses Playwright's `dl_obj.save_as()`.
    """
    deadline = time.time() + max(0.5, float(wait_sec))
    while time.time() < deadline:
        try:
            entries = [p for p in qdir.iterdir() if p.is_file() and p.name not in before_names]
        except Exception:
            entries = []

        has_partial = any(
            p.name.endswith((".crdownload", ".tmp")) for p in entries
        )
        finished = [
            p
            for p in entries
            if not p.name.startswith("_studio_dl_")
            and not p.name.endswith((".crdownload", ".tmp"))
        ]
        if finished and not has_partial:
            finished.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for cand in finished:
                try:
                    data = cand.read_bytes()
                    if data and len(data) >= 4096:
                        return data
                except Exception:
                    continue
        time.sleep(0.2)
    return None


def _context_request_bytes(
    context: Any,
    target_url: str,
    referer: str = "https://gemini.google.com/",
) -> Optional[bytes]:
    """
    Fetches `target_url` directly through Playwright's browser context network stack
    (with full session cookies & Referer, bypassing renderer CORS restrictions, without opening any new tab).
    """
    if not target_url or not target_url.startswith("http"):
        return None
    try:
        headers = {
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        }
        if referer:
            headers["Referer"] = referer
        api_resp = context.request.get(target_url, headers=headers, timeout=10000)
        if api_resp and api_resp.ok:
            body = api_resp.body()
            if body and len(body) >= 4096:
                return body
    except Exception:
        pass
    return None


def _url_cache_match_key(url: str) -> str:
    """
    Produces a collision-safe lookup key for cached browser network responses.
    ChatGPT's `/backend-api/estuary/content?id=file_...` URLs differ only by `id=`,
    so stripping query strings would collide across images.
    """
    u = (url or "").strip()
    if "/estuary/content" in u:
        try:
            fid = parse_qs(urlparse(u).query).get("id", [""])[0]
            if fid:
                return f"id={fid}"
        except Exception:
            pass
        return u
    return u.split("?")[0].rsplit("=", 1)[0]


def _extract_muse_full_res_via_lightbox(
    page: Any,
    thumb_src: str,
    thumb_area: int = 0,
) -> Optional[bytes]:
    """
    Upgrades a Muse chat thumbnail (`~498px`) to its master 2K image (`~1600px` / `~2.5MP`)
    by opening the image lightbox (via `aria-label` or localized `<button>` ancestor wrapping
    the thumbnail `<img>`), waiting for the high-res master image, and closing cleanly.
    """
    loc = page.locator('button[aria-label^="Open generated image"]:not([disabled])')
    opened = False
    for _ in range(10):
        try:
            if loc.count() > 0:
                try:
                    loc.last.scroll_into_view_if_needed(timeout=2000)
                except Exception:
                    pass
                loc.last.click(timeout=8000)
                opened = True
                break
        except Exception:
            pass
        try:
            clicked_fallback = bool(
                page.evaluate(
                    """(thumbSrc) => {
                        const imgs = Array.from(document.querySelectorAll('img'));
                        for (const im of imgs) {
                            if ((im.currentSrc || im.src || '') !== thumbSrc) continue;
                            const btn = im.closest('button');
                            if (btn && !btn.disabled) {
                                btn.scrollIntoView({ block: 'center', inline: 'center' });
                                btn.click();
                                return true;
                            }
                        }
                        return false;
                    }""",
                    thumb_src,
                )
            )
            if clicked_fallback:
                opened = True
                break
        except Exception:
            pass
        time.sleep(0.5)
    if not opened:
        logger.debug("Muse lightbox open button not found/clickable for %s", thumb_src[:64])
        return None

    try:
        min_master_area = max(1_100_000, int(thumb_area * 1.8))
        full_src = ""
        for _ in range(20):
            time.sleep(0.5)
            cand = page.evaluate(
                """({ thumbSrc, minMasterArea }) => {
                    const imgs = Array.from(document.querySelectorAll('img'));
                    const masters = [];
                    for (const im of imgs) {
                        if (!im.complete) continue;
                        const s = im.currentSrc || im.src || '';
                        if (!s || s === thumbSrc) continue;
                        const nw = im.naturalWidth || 0;
                        const nh = im.naturalHeight || 0;
                        const area = nw * nh;
                        if (area >= minMasterArea || Math.min(nw, nh) >= 900) {
                            masters.push({ src: s, area });
                        }
                    }
                    if (!masters.length) return '';
                    masters.sort((a, b) => b.area - a.area);
                    return masters[0].src;
                }""",
                {"thumbSrc": thumb_src, "minMasterArea": min_master_area},
            )
            if cand:
                full_src = cand
                break

        if not full_src:
            return None

        raw = _inpage_fetch_bytes(page, full_src)
        if not raw or len(raw) < 4096:
            raw = _inpage_canvas_extract_bytes(page, full_src)
        return raw if raw and len(raw) >= 4096 else None
    except Exception as exc:
        logger.debug("Muse lightbox extraction error: %s", exc)
        return None
    finally:
        try:
            close_btn = page.locator('button[aria-label="Close"]')
            if close_btn.count() > 0 and close_btn.first.is_visible():
                close_btn.first.click(timeout=2500)
            else:
                page.keyboard.press("Escape")
            time.sleep(0.3)
        except Exception:
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass


_MUSE_FILM_BRAND_RE = re.compile(
    r"\b(?:kodak\s+portra(?:\s+\d+)?|kodak\s+gold(?:\s+\d+)?|kodak\s+ektar(?:\s+\d+)?|"
    r"kodak\s+ultramax(?:\s+\d+)?|kodak\s+tri[- ]?x(?:\s+\d+)?|kodak|"
    r"fujifilm(?:\s+[a-z0-9-]+(?:\s+\d+)?)?|fuji\s+pro(?:\s+\d+)?|"
    r"cinestill(?:\s+\d+\w*)?|ilford(?:\s+[a-z0-9-]+(?:\s+\d+)?)?)\b",
    re.IGNORECASE,
)

_MUSE_STRUCTURED_LABEL_RE = re.compile(
    r"(?:^|(?<=[.;!?]\s)|(?<=,\s))"
    r"(?:Subject|Composition|Perspective|angle|Lighting|light|setting|Backdrop|"
    r"Real-world optics|Material finish|Craft physics|Format|Hero spotlight|"
    r"Detail focus|nuance|Creative scene staging|[A-Z][A-Za-z0-9 &/'-]{2,34}):\s+",
    re.IGNORECASE,
)

_MUSE_EXPLICIT_LIGHT_RE = re.compile(
    r"\b(?:night|midnight|blue[- ]hour|twilight|sunset|sunrise|dawn|dusk|golden[- ]hour|"
    r"neon|fluorescent|tungsten|sodium|streetlamp|headlight|taillight|lantern|candle|"
    r"moonlight|shadow|sunbeam|sun\s+shaft|clerestory|backlit|chiaroscuro|overcast|"
    r"window\s+light|dim|dark|rain[- ]slick|mist|fog|midday\s+sun|noon\s+sun|"
    r"amber\s+light|amber\s+glow)\b",
    re.IGNORECASE,
)

_MUSE_ALWAYS_REWRITES: tuple[tuple[str, str], ...] = (
    (r"\bcrisp\s+studio\s+rim\s+lighting\b", "natural ambient light"),
    (r"\bshallow\s+depth\s+of\s+field\b", "natural f/5.6 depth of focus"),
    (r"\b(?:soft|creamy|heavy)\s+bokeh\b", "naturally readable background"),
    (r"\bbokeh\b", "naturally readable background"),
    (r"\beditorial\s+photography\b", "documentary candid photography"),
)

_MUSE_GENERIC_LIGHT_REWRITES: tuple[tuple[str, str], ...] = (
    (r"\bdappled\s+outdoor\s+natural\s+sunlight\b", "soft overcast outdoor daylight"),
    (r"\bwarm\s+golden[- ]hour\s+directional\s+light\b", "even natural afternoon daylight"),
    (r"\bgolden[- ]hour\s+(?:directional\s+)?light(?:ing)?\b", "even natural afternoon daylight"),
    (r"\bhigh[- ]contrast\s+dramatic\s+key\s+light\b", "balanced natural side daylight"),
)

_MUSE_HUMAN_SKIN_REWRITES: tuple[tuple[str, str], ...] = (
    (r"\bcrisp\s+digital\s+color\b", "natural real-camera color"),
    (r"\bcrisp\s+digital\s+monochrome\b", "natural film-grade monochrome"),
    (r"\bcrisp\s+digital\s+sharpness\b", "natural optical sharpness"),
    (r"\bpolished\s+(?:campaign|commercial|studio)(?:\s+(?:sharpness|finish|look))?\b", "natural unretouched photography"),
    (r"\b(?:glossy|shiny|oily|dewy|luminous|glowing|radiant|waxy|plastic|porcelain|flawless|airbrushed|poreless)\s+skin\b", "natural matte dry-finish human skin with subtle pores"),
    (r"\bbeauty\s+retouching\b", "unretouched natural finish"),
)


def _adapt_prompt_for_muse(
    prompt_final: str,
    *,
    realism_mode: str = "real_world",
    has_reference: bool = False,
) -> str:
    """
    Rewrites structured Studio prompts into clean natural prose tailored for Muse:
    1. Removes literal film brand names (e.g. Kodak Portra 400) so Muse doesn't draw film borders/text.
    2. Strips structured key-value labels (`Subject:`, `Composition:`, `Format: ... (#1)`) that
       trigger Muse's agentic prompt-rewriter to add commercial/CGI sheen.
    3. When `realism_mode == 'real_world'`, preserves explicit scene lighting (night, blue-hour,
       fluorescent, twilight, sunbeams), adapts grounding per subject domain (flat 2D art, human,
       vehicle/architecture, or nature/still-life without leaking skin pores onto objects), and rotates
       concise anti-glossy phrasings so consecutive prompts don't share identical static boilerplate.
    """
    eff_rm = normalize_realism_mode(realism_mode, default="real_world")
    txt = " ".join(str(prompt_final or "").split()).strip()
    if not txt:
        return ""

    # 1. Prevent Muse from rendering literal film rebates or brand labels
    txt = _MUSE_FILM_BRAND_RE.sub("natural color film", txt)
    txt = re.sub(r"\bpolaroid\b", "candid snapshot", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\bnatural color film(?:\s+natural color film)+\b", "natural color film", txt, flags=re.IGNORECASE)

    # 2. Strip turn numbers `(#12)`, semicolons, and robotic key-value labels
    txt = re.sub(r"\s*\(#\d+\)", "", txt)
    txt = _MUSE_STRUCTURED_LABEL_RE.sub("", txt)
    txt = re.sub(r"\s*;\s*", ", ", txt)
    txt = re.sub(r"\bauthentic unretouched capture,\s*no text,\s*borders,\s*or watermarks\.?", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r",\s*,+", ", ", txt)
    txt = re.sub(r"\.\s*\.+", ".", txt)
    txt = re.sub(r"\s{2,}", " ", txt).strip(" ,;")

    if eff_rm == "real_world":
        has_explicit_light = bool(_MUSE_EXPLICIT_LIGHT_RE.search(txt))
        for pat, repl in _MUSE_ALWAYS_REWRITES:
            txt = re.sub(pat, repl, txt, flags=re.IGNORECASE)
        if not has_explicit_light:
            for pat, repl in _MUSE_GENERIC_LIGHT_REWRITES:
                txt = re.sub(pat, repl, txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s{2,}", " ", txt).strip(" ,;")

        # Re-check after cleanup in case original scene already carried explicit lighting cues
        has_explicit_light = bool(_MUSE_EXPLICIT_LIGHT_RE.search(txt))
        v_idx = hashlib.sha256(txt.encode("utf-8")).digest()[0] % 3

        is_photo_prompt = bool(
            re.search(
                r"\b(?:photograph|photo|photography|portrait|selfie|smartphone|35mm|film|"
                r"camera|editorial|headshot|photoshoot|snapshot|lookbook|candid|"
                r"silver[- ]gelatin|flash\s+press|studio\s+portrait|dslr|polaroid|lens)\b",
                txt,
                flags=re.IGNORECASE,
            )
        )
        is_flat_art = (not is_photo_prompt) and bool(
            re.search(
                r"\b(?:watercolor(?:\s+(?:painting|art|artwork|wash|illustration))?|"
                r"pencil\s+(?:drawing|sketch|art|artwork|illustration)|"
                r"charcoal\s+(?:drawing|sketch|art|artwork|portrait)|"
                r"acrylic\s+(?:painting|paint|art|artwork|portrait|canvas)|"
                r"oil\s+paint(?:ing)?|"
                r"pastel\s+(?:drawing|painting|art|artwork|chalk)|"
                r"gouache|flash\s+sheet|flat\s+2d|tattoo\s+flash|"
                r"woodblock|linocut|ink\s+wash|"
                r"hand[- ]drawn\s+(?:sketch|illustration)|line\s+drawing|"
                r"digital\s+illustration|(?<!framed\s)(?:sketch|drawing))\b",
                txt,
                flags=re.IGNORECASE,
            )
        )
        has_own_optics = bool(
            re.search(
                r"\b(?:lifted\s+blacks|rolled[- ]?off\s+highlights|micro[- ]contrast|"
                r"halation|bloom|shallow\s+depth|soft[- ]focus|silver[- ]gelatin|"
                r"35mm|85mm|medium[- ]format|smartphone|headshot|direct[- ]flash|"
                r"ulzzang|editorial)\b",
                txt,
                flags=re.IGNORECASE,
            )
        )
        is_human = bool(
            re.search(
                r"\b(?:woman|man|girl|boy|person|portrait|model|face|hands?|nails?|"
                r"manicure|tattoo|skin|hair|outfit|cardigan|sweater|dress|shirt|"
                r"jacket|coat|skirt|jeans|streetwear|fashion|wearing)\b",
                txt,
                flags=re.IGNORECASE,
            )
        )
        is_vehicle_or_arch = bool(
            re.search(
                r"\b(?:car|coupe|sedan|jdm|gtr|gt-r|skyline|supra|rx-?7|nsx|audi|"
                r"porsche|bmw|ferrari|garage|asphalt|headlight|taillight|wheel|spoiler|"
                r"building|architecture|architectural|facade|concrete|brutalist|courtyard|"
                r"pavilion|interior|living\s+room|kitchen|bedroom|staircase|hallway|"
                r"bridge|tower|monolith|masonry)\b",
                txt,
                flags=re.IGNORECASE,
            )
        )

        if is_human:
            for pat, repl in _MUSE_HUMAN_SKIN_REWRITES:
                txt = re.sub(pat, repl, txt, flags=re.IGNORECASE)
            txt = re.sub(r"\s{2,}", " ", txt).strip(" ,;")

        if has_explicit_light:
            light_clauses = (
                "honest physical lighting faithful to the scene",
                "true-to-scene natural light falloff",
                "authentic on-location illumination matching the described light",
            )
        else:
            light_clauses = (
                "even everyday ambient light",
                "natural unstaged outdoor light",
                "balanced unforced daylight",
            )
        light_clause = light_clauses[v_idx]

        if is_flat_art:
            groundings = (
                f"Authentic matte hand-crafted pigment on real physical paper or canvas tooth under {light_clause}, crisp fine brushwork and linework, zero glossy digital airbrush, zero CGI glow, no borders or text.",
                f"Tactile traditional medium on real textured rag paper in {light_clause}, visible honest brushwork and ink lines, no airbrushed glow, no borders or text.",
                f"Flat-scanned physical artwork showing natural paper grain and matte hand-applied strokes with {light_clause}, free of CGI sheen, borders, or text.",
            )
            grounding = groundings[v_idx]
        elif is_human and has_own_optics:
            groundings = (
                "Authentic unretouched real-life photograph faithful to the described lens optics, color grade, and lighting; natural matte non-reflective human skin with fine realistic pores, subtle dryness, and honest micro-imperfections, zero oily or glossy skin sheen, zero waxy plastic smoothing or CGI polish, no borders or text.",
                "Genuine real-camera photograph preserving the described optical character and tonal curve; realistic matte dry-finish skin texture with delicate pores and natural uneven tone, never glossy, shiny, sweaty, or airbrushed-smooth, zero CGI sheen, no borders or text.",
                "Honest unretouched human photograph faithful to the described era, lighting, and lens feel; authentic matte skin surface with natural micro-texture and muted specular reflection, free of glossy plastic shine, beauty filters, borders, or text.",
            )
            grounding = groundings[v_idx]
        elif is_human:
            groundings = (
                f"Unedited candid everyday photograph with natural f/5.6 readable background (no heavy bokeh), {light_clause}, matte non-glossy skin with unretouched pores and natural imperfections plus tactile fabric weave, zero oily or waxy skin sheen, zero studio glow or beauty retouching, no borders or text.",
                f"Authentic documentary portrait capture at natural f/5.6 depth under {light_clause}, matte non-glossy skin with honest micro-texture, natural hair and garment seams, zero oily or waxy skin sheen, zero airbrushing or CGI glow, no borders or text.",
                f"Unretouched real-life snapshot using {light_clause}, crisp readable background depth, matte non-glossy skin with genuine pores and fabric texture, zero oily or waxy skin sheen, no studio gloss, borders, or text.",
            )
            grounding = groundings[v_idx]
        elif is_vehicle_or_arch:
            groundings = (
                f"Unedited real-world location photograph with crisp f/5.6-f/8 depth across foreground and background, {light_clause}, raw tactile physical materials (painted metal, glass reflections, weathered asphalt, concrete, stone, or wood), zero CGI showroom render gloss, no borders or text.",
                f"Candid on-location documentary capture at natural f/5.6-f/8 depth featuring {light_clause}, honest metal, glass, asphalt, concrete, or timber grain, free of CGI polish, borders, or text.",
                f"Authentic real-world architectural or automotive photograph with {light_clause}, sharp readable environment depth and believable surface wear, zero synthetic 3D render sheen, no borders or text.",
            )
            grounding = groundings[v_idx]
        else:
            groundings = (
                f"Unedited real-world photograph with natural f/5.6 depth of field and readable background, {light_clause}, authentic organic micro-textures and natural imperfections, zero glossy AI polish or artificial glow, no borders or text.",
                f"Candid documentary nature and physical-object capture at natural f/5.6 focus under {light_clause}, genuine surface irregularities and tactile material grain, zero CGI glow, no borders or text.",
                f"Honest everyday photograph featuring {light_clause}, clear natural background detail, organic weathered textures, and zero synthetic polish, borders, or text.",
            )
            grounding = groundings[v_idx]
        if not txt.endswith((".", "!", "?")):
            txt += "."
        txt = f"{txt} {grounding}"
    elif eff_rm == "studio_clean":
        if not txt.endswith((".", "!", "?")):
            txt += "."
        txt = f"{txt} Clean physical textures, zero glossy CGI sheen, no borders or text."

    if not re.match(r"^(?:create|generate|draw|photograph|take)\b", txt, flags=re.IGNORECASE):
        lead = "Create a visual image using the attached reference: " if has_reference else "Create a visual image: "
        txt = f"{lead}{txt}"
    return txt


def _extract_raw_bytes_via_cdp(
    context: Any,
    page: Any,
    src: str,
    ref_dhash: Optional[str] = None,
    response_cache: Optional[Dict[str, bytes]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
    ref_info: Optional[Dict[str, Any]] = None,
    check_ref_similarity: bool = True,
    response_objects: Optional[Dict[str, Any]] = None,
    reference_strength: str = "balanced",
    soft_similarity_accept: bool = False,
) -> Optional[Dict[str, Any]]:
    def _check(raw_data: bytes) -> Optional[Dict[str, Any]]:
        return _validate_candidate_bytes(
            raw_data,
            ref_dhash=ref_dhash,
            ref_info=ref_info,
            check_ref_similarity=check_ref_similarity,
            reference_strength=reference_strength,
            soft_similarity_accept=soft_similarity_accept,
        )

    page_referer = "https://gemini.google.com/"
    try:
        if page.url and page.url.startswith("http"):
            page_referer = page.url
    except Exception:
        pass

    # 0. Muse (muse.ai): upgrade chat thumbnail blob (`~498px`) to master 2K blob (`~2.5MP`) via lightbox
    if "muse.ai" in (page_referer or "").lower() and src.startswith("blob:"):
        thumb_w, thumb_h, thumb_area = 0, 0, 0
        try:
            dims = page.evaluate(
                """(s) => {
                    for (const im of document.querySelectorAll('img')) {
                        if ((im.currentSrc || im.src || '') === s) {
                            const nw = im.naturalWidth || 0;
                            const nh = im.naturalHeight || 0;
                            return { w: nw, h: nh, area: nw * nh };
                        }
                    }
                    return { w: 0, h: 0, area: 0 };
                }""",
                src,
            ) or {}
            thumb_w = int(dims.get("w") or 0)
            thumb_h = int(dims.get("h") or 0)
            thumb_area = int(dims.get("area") or 0)
        except Exception:
            pass
        for attempt in range(2):
            if attempt > 0:
                time.sleep(0.8)
            raw_muse = _extract_muse_full_res_via_lightbox(page, src, thumb_area=thumb_area)
            if raw_muse:
                checked = _check(raw_muse)
                if checked:
                    if log_fn:
                        log_fn(
                            f"Extracted full-res Muse master {checked['format']} image "
                            f"({len(raw_muse) // 1024} KB, {checked['width']}x{checked['height']}) via lightbox."
                        )
                    return checked
        is_low_res_thumb = (
            (thumb_w > 0 and thumb_h > 0 and min(thumb_w, thumb_h) <= 540)
            or (0 < thumb_area < 500_000)
        )
        if is_low_res_thumb:
            if log_fn:
                log_fn(
                    f"Muse lightbox master extraction failed for {thumb_w}x{thumb_h} chat thumbnail; "
                    "blocking low-res fallback."
                )
            return None

    # 1. Try upgrading Gemini googleusercontent preview URLs to full master resolution (=s0) first
    full_res_urls = _build_full_res_googleusercontent_urls(src)
    for full_url in full_res_urls:
        if response_cache and full_url in response_cache:
            checked = _check(response_cache[full_url])
            if checked:
                if log_fn:
                    log_fn(
                        f"Extracted full-res (=s0) {checked['format']} image "
                        f"({len(checked['raw_bytes']) // 1024} KB, {checked['width']}x{checked['height']})."
                    )
                return checked
        raw_ctx = _context_request_bytes(context, full_url, referer=page_referer)
        if raw_ctx:
            checked = _check(raw_ctx)
            if checked:
                if log_fn:
                    log_fn(
                        f"Extracted full-res (=s0) {checked['format']} image "
                        f"({len(raw_ctx) // 1024} KB, {checked['width']}x{checked['height']}) via =s0 upgrade."
                    )
                return checked
        raw_full = _inpage_fetch_bytes(page, full_url)
        if raw_full:
            checked = _check(raw_full)
            if checked:
                if log_fn:
                    log_fn(
                        f"Extracted full-res (=s0) {checked['format']} image "
                        f"({len(raw_full) // 1024} KB, {checked['width']}x{checked['height']}) via =s0 upgrade."
                    )
                return checked

    # 2. Check response_cache & captured Response objects (reads Playwright network buffer safely outside callback)
    src_match_key = _url_cache_match_key(src)
    can_prefix_match = bool(src_match_key and (src_match_key.startswith("id=") or len(src_match_key) > 24))
    if response_cache:
        if src in response_cache:
            checked = _check(response_cache[src])
            if checked:
                return checked
        if can_prefix_match:
            for cached_url, cached_bytes in list(response_cache.items()):
                if src_match_key in cached_url:
                    checked = _check(cached_bytes)
                    if checked:
                        return checked

    if response_objects:
        matched_resps: List[Any] = []
        if src in response_objects:
            matched_resps.append(response_objects[src])
        elif can_prefix_match:
            for r_url, r_obj in list(response_objects.items()):
                if src_match_key in r_url:
                    matched_resps.append(r_obj)
        for resp_obj in matched_resps:
            try:
                raw_resp = resp_obj.body()
                checked = _check(raw_resp)
                if checked:
                    if response_cache is not None:
                        response_cache[resp_obj.url or src] = raw_resp
                    if log_fn:
                        log_fn(
                            f"Extracted original {checked['format']} image ({len(raw_resp) // 1024} KB, "
                            f"{checked['width']}x{checked['height']}) via captured network buffer."
                        )
                    return checked
            except ReferenceTooSimilarError:
                raise
            except Exception:
                continue

    # 3. Fast path without opening any tab: context.request.get(src) or in-page fetch (for blob:)
    if src.startswith("http"):
        raw_http = _context_request_bytes(context, src, referer=page_referer)
        if raw_http:
            checked = _check(raw_http)
            if checked:
                if log_fn:
                    log_fn(
                        f"Extracted original {checked['format']} image ({len(raw_http) // 1024} KB, "
                        f"{checked['width']}x{checked['height']}) via direct context request."
                    )
                return checked

    if src.startswith("blob:") or src.startswith("http"):
        raw_inpage = _inpage_fetch_bytes(page, src)
        if raw_inpage:
            checked = _check(raw_inpage)
            if checked:
                if log_fn:
                    log_fn(
                        f"Extracted original {checked['format']} image ({len(raw_inpage) // 1024} KB, "
                        f"{checked['width']}x{checked['height']}) via fast in-page fetch."
                    )
                return checked

    # 3.5 For revoked blob: URLs (e.g. modern Gemini renders 2048x2048 into <img> and revokes the blob URL),
    # extract lossless PNG pixels straight from the decoded DOM <img> before falling back to UI download buttons.
    if src.startswith("blob:"):
        raw_canvas = _inpage_canvas_extract_bytes(page, src)
        if raw_canvas:
            checked = _check(raw_canvas)
            if checked:
                if log_fn:
                    log_fn(
                        f"Extracted full-res {checked['format']} image ({len(raw_canvas) // 1024} KB, "
                        f"{checked['width']}x{checked['height']}) via lossless canvas read."
                    )
                return checked

    # 4. Inline browser context navigation (pure `=s0` inline URLs for http(s) only — blob: uses step 3/3.5)
    if src.startswith("http"):
        dl_page = None
        try:
            dl_page = context.new_page()
            for nav_url in [*full_res_urls, src]:
                try:
                    resp = dl_page.goto(nav_url, wait_until="load", timeout=12000)
                    if resp and resp.ok:
                        raw_nav_bytes = resp.body()
                        checked = _check(raw_nav_bytes)
                        if checked:
                            if log_fn:
                                log_fn(
                                    f"Extracted original {checked['format']} image ({len(raw_nav_bytes) // 1024} KB, "
                                    f"{checked['width']}x{checked['height']}) via browser context."
                                )
                            return checked
                except ReferenceTooSimilarError:
                    raise
                except Exception:
                    continue
        except ReferenceTooSimilarError:
            raise
        except Exception as exc:
            logger.debug("Same-context tab extraction note: %s", exc)
        finally:
            if dl_page is not None:
                try:
                    dl_page.close()
                except Exception:
                    pass

        # 4.5 Last in-page fallback for http(s) images if cross-origin allows canvas read
        raw_canvas_http = _inpage_canvas_extract_bytes(page, src)
        if raw_canvas_http:
            checked = _check(raw_canvas_http)
            if checked:
                if log_fn:
                    log_fn(
                        f"Extracted full-res {checked['format']} image ({len(raw_canvas_http) // 1024} KB, "
                        f"{checked['width']}x{checked['height']}) via lossless canvas read."
                    )
                return checked

    # 5. Last resort: native download button isolated inside CDP quarantine folder (`data/.cdp_downloads_tmp`)
    try:
        dl_selectors = [
            'single-image button:has(mat-icon[fonticon="download"])',
            'generated-image button:has(mat-icon[fonticon="download"])',
            'generated-image button[data-test-id="download-generated-image-button"]',
            'single-image button[data-test-id="download-generated-image-button"]',
            '[data-testid="generated-image-gallery"] button[aria-label*="Download" i]',
            '[data-testid="generated-image-gallery"] button[aria-label*="Tải xuống" i]',
            '[data-message-author-role="assistant"] button[aria-label*="Download" i]',
            '[data-message-author-role="assistant"] button[aria-label*="Tải xuống" i]',
            'article[data-testid^="conversation-turn-"] button[aria-label*="Download" i]',
            'article[data-testid^="conversation-turn-"] button[aria-label*="Tải xuống" i]',
            'button[aria-label="Download"]',
        ]
        for d_sel in dl_selectors:
            btns = page.query_selector_all(d_sel)
            if btns and btns[-1].is_visible():
                qdir = _get_cdp_download_quarantine_dir()
                before_names = {p.name for p in qdir.iterdir() if p.is_file()}
                tmp_dl = tempfile.NamedTemporaryFile(
                    prefix="_studio_dl_", suffix=".bin", dir=str(qdir), delete=False
                )
                tmp_file = Path(tmp_dl.name)
                tmp_dl.close()
                dl_obj = None
                raw_dl = b""
                try:
                    with page.expect_download(timeout=22000) as dl_info:
                        btns[-1].click()
                    dl_obj = dl_info.value
                    try:
                        dl_obj.save_as(str(tmp_file))
                        raw_dl = tmp_file.read_bytes()
                    except Exception as save_as_exc:
                        logger.debug(
                            "Playwright dl_obj.save_as fallback to quarantine dir: %s",
                            save_as_exc,
                        )
                        raw_dl = b""
                    if not raw_dl or len(raw_dl) < 4096:
                        q_bytes = _read_quarantine_download(qdir, before_names, wait_sec=6.0)
                        if q_bytes:
                            raw_dl = q_bytes
                except ReferenceTooSimilarError:
                    raise
                except Exception as expect_exc:
                    logger.debug("expect_download fallback to quarantine dir: %s", expect_exc)
                    q_bytes = _read_quarantine_download(qdir, before_names, wait_sec=5.0)
                    if q_bytes:
                        raw_dl = q_bytes
                finally:
                    tmp_file.unlink(missing_ok=True)
                    if dl_obj is not None:
                        try:
                            dl_obj.delete()
                        except Exception:
                            pass
                    _purge_cdp_download_quarantine()
                if raw_dl and len(raw_dl) >= 4096:
                    checked = _check(raw_dl)
                    if checked:
                        if log_fn:
                            log_fn(
                                f"Extracted original {checked['format']} image ({len(raw_dl) // 1024} KB, "
                                f"{checked['width']}x{checked['height']}) via native download."
                            )
                        return checked
                break
    except ReferenceTooSimilarError:
        raise
    except Exception as dl_exc:
        logger.debug("Native download fallback error: %s", dl_exc)
        _purge_cdp_download_quarantine()

    return None


def _is_generation_stream_url(url: str, method: str = "POST") -> bool:
    u = (url or "").lower()
    method_up = (method or "GET").upper()
    if "batchexecute" in u:
        return False
    if "streamgenerate" in u or "/rest/app-chat/" in u:
        return True
    if method_up == "POST" and ("bardfrontendservice" in u or "assistant.lamda" in u):
        return True
    if method_up == "POST":
        try:
            path = urlparse(u).path.rstrip("/")
        except Exception:
            path = u.split("?")[0].rstrip("/")
        if path.endswith("/backend-api/f/conversation") or path.endswith("/backend-api/conversation"):
            return True
    return False


def _is_image_cdn_url(url: str) -> bool:
    u = (url or "").lower()
    if not u or u.endswith(".svg") or "avatar" in u or "favicon" in u or "gstatic.com/lamda" in u:
        return False
    return (
        "googleusercontent.com/gg" in u
        or "googleusercontent.com/rd" in u
        or "oaiusercontent.com" in u
        or "/backend-api/estuary/content" in u
        or ("/backend-api/files/" in u and "/download" in u)
        or "twimg.com" in u
        or any(ext in u for ext in (".png", ".jpg", ".jpeg", ".webp"))
    )


class _CdpNetworkTracker:
    """
    Tracks live generation API streams and image downloads on a Playwright page
    using strictly non-blocking metadata handlers (never calls `resp.body()` inside
    event callbacks, eliminating Playwright Sync greenlet deadlocks).
    """

    def __init__(self) -> None:
        self.response_cache: Dict[str, bytes] = {}
        self.response_objects: Dict[str, Any] = {}
        self.active_gen_streams: Dict[int, str] = {}
        self.active_img_requests: Dict[int, str] = {}
        self.gen_stream_started: int = 0
        self.gen_stream_finished: int = 0
        self.gen_stream_error: Optional[str] = None
        self.gen_stream_auth_error: Optional[str] = None
        self.failed_img_count: int = 0
        self.last_net_event_ts: float = time.time()

    def _on_request(self, req: Any) -> None:
        try:
            url = req.url or ""
            method = getattr(req, "method", "GET") or "GET"
            now = time.time()
            if _is_generation_stream_url(url, method):
                self.active_gen_streams[id(req)] = url
                self.gen_stream_started += 1
                self.last_net_event_ts = now
            elif _is_image_cdn_url(url):
                self.active_img_requests[id(req)] = url
                self.last_net_event_ts = now
        except Exception:
            pass

    def _on_response(self, resp: Any) -> None:
        try:
            url = resp.url or ""
            req_method = "POST"
            try:
                req_method = getattr(resp.request, "method", "POST") or "POST"
            except Exception:
                pass
            now = time.time()
            if _is_generation_stream_url(url, req_method):
                self.last_net_event_ts = now
                if resp.status in (401, 403):
                    self.gen_stream_auth_error = f"Session returned HTTP {resp.status}"
                elif resp.status >= 400:
                    self.gen_stream_error = f"AI generation API returned HTTP {resp.status}"
            elif _is_image_cdn_url(url):
                self.last_net_event_ts = now
                if getattr(resp, "ok", False) and len(self.response_objects) < 24:
                    self.response_objects[url] = resp
        except Exception:
            pass

    def _on_request_finished(self, req: Any) -> None:
        try:
            rid = id(req)
            if rid in self.active_gen_streams:
                self.active_gen_streams.pop(rid, None)
                self.gen_stream_finished += 1
                self.last_net_event_ts = time.time()
            elif rid in self.active_img_requests:
                self.active_img_requests.pop(rid, None)
                self.last_net_event_ts = time.time()
        except Exception:
            pass

    def _on_request_failed(self, req: Any) -> None:
        try:
            rid = id(req)
            url = req.url or ""
            method = getattr(req, "method", "GET") or "GET"
            now = time.time()
            if rid in self.active_gen_streams or _is_generation_stream_url(url, method):
                self.active_gen_streams.pop(rid, None)
                fail_txt = str(getattr(req, "failure", "") or "network error")
                low_fail = fail_txt.lower()
                # Browser SPAs (especially ChatGPT) routinely cancel/abort fetch/SSE streams during route switches
                # (/ -> /c/<uuid>) or handoff without affecting image generation completion.
                if not any(tok in low_fail for tok in ("err_aborted", "aborted", "canceled", "cancelled")):
                    self.gen_stream_error = f"Generation request failed ({fail_txt})"
                self.last_net_event_ts = now
            elif rid in self.active_img_requests or _is_image_cdn_url(url):
                self.active_img_requests.pop(rid, None)
                self.failed_img_count += 1
                self.last_net_event_ts = now
        except Exception:
            pass

    def attach(self, page: Any) -> None:
        page.on("request", self._on_request)
        page.on("response", self._on_response)
        page.on("requestfinished", self._on_request_finished)
        page.on("requestfailed", self._on_request_failed)

    def detach(self, page: Any) -> None:
        for ev, fn in (
            ("request", self._on_request),
            ("response", self._on_response),
            ("requestfinished", self._on_request_finished),
            ("requestfailed", self._on_request_failed),
        ):
            try:
                page.remove_listener(ev, fn)
            except Exception:
                pass

    def snapshot(self) -> Dict[str, Any]:
        return {
            "active_gen_streams": len(self.active_gen_streams),
            "gen_stream_started": self.gen_stream_started,
            "gen_stream_finished": self.gen_stream_finished,
            "gen_stream_error": self.gen_stream_error,
            "gen_stream_auth_error": self.gen_stream_auth_error,
            "active_img_requests": len(self.active_img_requests),
            "failed_img_count": self.failed_img_count,
            "last_net_event_ts": self.last_net_event_ts,
        }

    def extract_candidate_bytes(
        self,
        *,
        context: Any,
        page: Any,
        src: str,
        ref_dhash: Optional[str],
        log_fn: Callable[[str], None],
        ref_info: Optional[Dict[str, Any]] = None,
        check_ref_similarity: bool = True,
        reference_strength: str = "balanced",
        soft_similarity_accept: bool = False,
    ) -> Optional[Dict[str, Any]]:
        return _extract_raw_bytes_via_cdp(
            context=context,
            page=page,
            src=src,
            ref_dhash=ref_dhash,
            response_cache=self.response_cache,
            response_objects=self.response_objects,
            log_fn=log_fn,
            ref_info=ref_info,
            check_ref_similarity=check_ref_similarity,
            reference_strength=reference_strength,
            soft_similarity_accept=soft_similarity_accept,
        )

    def clear_caches(self) -> None:
        self.response_objects.clear()
        self.response_cache.clear()


def _evaluate_cdp_turn_signals(
    engine: str,
    dom_state: Dict[str, Any],
    net_state: Dict[str, Any],
    *,
    prev_user_count: int,
    prev_assistant_count: int,
    new_imgs_count: int,
    dom_hang_streak: int,
    no_send_polls: int,
    nudged_send: bool,
    idle_after_finish_polls: int,
    retried_explicit: bool,
    seconds_since_progress: float,
) -> tuple[str, str]:
    """
    Signal-driven state evaluator combining Playwright network stream status
    with live DOM completion/error indicators instead of blind fixed timers.
    Returns `(action, reason)` where action is one of:
    `continue`, `nudge_send`, `retry_image_prompt`, `fail_transient`, `fail_auth`.
    """
    if dom_hang_streak >= 3:
        err = dom_state.get("domError") or "Browser tab became unresponsive."
        return "fail_transient", f"{engine.upper()} tab unresponsive ({err})."

    if net_state.get("gen_stream_auth_error"):
        return "fail_auth", f"{engine.upper()}: {net_state['gen_stream_auth_error']}. Please verify browser sign-in."

    active_streams = int(net_state.get("active_gen_streams") or 0)
    active_img_reqs = int(net_state.get("active_img_requests") or 0)
    gen_started = int(net_state.get("gen_stream_started") or 0)
    gen_finished = int(net_state.get("gen_stream_finished") or 0)

    if net_state.get("gen_stream_error") and new_imgs_count == 0 and active_streams == 0:
        return "fail_transient", f"{engine.upper()}: {net_state['gen_stream_error']}"

    streaming = bool(dom_state.get("streaming"))
    user_count = int(dom_state.get("userCount") or 0)
    assistant_count = int(dom_state.get("assistantCount") or 0)
    send_ready = bool(dom_state.get("sendReady"))
    action_bar = bool(dom_state.get("actionBarVisible"))
    loading_imgs = int(dom_state.get("loadingImagesCount") or 0)
    broken_imgs = int(dom_state.get("brokenImagesCount") or 0)
    latest_text = str(dom_state.get("latestText") or "").strip()
    error_banner = str(dom_state.get("errorBanner") or "").strip()

    if error_banner and new_imgs_count == 0 and not streaming and active_streams == 0:
        low_err = error_banner.lower()
        if any(tok in low_err for tok in ("sign in", "log in", "đăng nhập")):
            return "fail_auth", f"{engine.upper()} session error: {error_banner}"
        return "fail_transient", f"{engine.upper()} UI error: {error_banner}"

    send_confirmed = (
        user_count > prev_user_count
        or assistant_count > prev_assistant_count
        or streaming
        or gen_started > 0
        or new_imgs_count > 0
    )
    composer_text_len = int(dom_state.get("composerTextLen", -1))
    if not send_confirmed:
        # Only re-submit when text is still sitting unsent in composer (composer_text_len > 0),
        # or if composer couldn't be read after a generous wait. Prevents double-sending!
        if not nudged_send and (
            (composer_text_len > 0 and no_send_polls >= 6)
            or (composer_text_len != 0 and no_send_polls >= 9)
        ):
            return "nudge_send", "Prompt still in composer unsubmitted; clicking send..."
        if no_send_polls >= 18:
            return "fail_transient", f"{engine.upper()} tab did not register prompt submission."
        return "continue", ""

    # Safety net: if an early background request incremented gen_started while the prompt text is STILL sitting unsent
    if (
        not nudged_send
        and composer_text_len > 15
        and user_count <= prev_user_count
        and assistant_count <= prev_assistant_count
        and new_imgs_count == 0
        and not streaming
        and active_streams == 0
        and seconds_since_progress >= 4.5
    ):
        return "nudge_send", "Prompt still in composer after attachment settle; clicking send..."

    # Server stream + DOM loaders + image downloads all finished with no valid image
    if (
        new_imgs_count == 0
        and not streaming
        and active_streams == 0
        and active_img_reqs == 0
        and loading_imgs == 0
    ):
        min_idle_polls = 10 if engine == "muse" else 2
        if broken_imgs > 0 and idle_after_finish_polls >= 2:
            return "fail_transient", f"{engine.upper()} generated a broken/unloaded image element."

        if engine == "muse":
            has_fast_refusal_text = (
                len(latest_text) > 10
                and action_bar
                and idle_after_finish_polls >= 3
                and (
                    _is_tool_unavailable_refusal(latest_text)
                    or _is_safety_policy_refusal(latest_text)
                    or _is_transient_backend_error_text(latest_text)
                )
            )
            turn_completed = has_fast_refusal_text or (
                (action_bar or (send_ready and assistant_count > prev_assistant_count))
                and idle_after_finish_polls >= min_idle_polls
            )
        else:
            turn_completed = action_bar or (
                send_ready
                and (gen_finished > 0 or assistant_count > prev_assistant_count)
                and idle_after_finish_polls >= min_idle_polls
            )
        if turn_completed:
            if len(latest_text) > 10:
                snippet = latest_text[:90].replace("\n", " ")
                # Never waste a 2nd prompt inside a chat where the model explicitly states image tools are unavailable!
                if _is_tool_unavailable_refusal(latest_text):
                    return (
                        "fail_tool_unavailable",
                        f'{engine.upper()} image generation tool unavailable ("{snippet}...").',
                    )
                if _is_safety_policy_refusal(latest_text):
                    return (
                        "fail_transient",
                        f'{engine.upper()} policy/safety refusal ("{snippet}...").',
                    )
                if _is_transient_backend_error_text(latest_text):
                    return (
                        "fail_transient",
                        f'{engine.upper()} transient generation error ("{snippet}...").',
                    )
                if not retried_explicit:
                    return "retry_image_prompt", "Assistant returned text only; requesting explicit image tool invocation..."
                return "fail_transient", f'{engine.upper()} returned text instead of an image ("{snippet}...").'
            if idle_after_finish_polls >= min_idle_polls:
                return "fail_transient", f"{engine.upper()} finished/stopped the turn without generating an image."

    # Silent hang ceiling when sockets/loaders freeze without any state changes
    stall_ceiling = 42.0 if engine == "muse" else 65.0
    if engine == "chatgpt":
        stall_ceiling = 120.0 if (streaming or active_streams > 0) else 85.0
    if seconds_since_progress >= stall_ceiling and new_imgs_count == 0:
        return "fail_transient", f"{engine.upper()} stalled with zero network or DOM progress for {int(seconds_since_progress)}s."

    return "continue", ""


def _collect_metadata_on_open_page(
    page: Any,
    *,
    theme: str,
    prompt_final: str,
    metadata_language: str,
    index_num: int,
    caption_prompt: str = "",
    primary_tag: str = "",
    category: str = "",
    available_categories: Optional[List[str]] = None,
    include_visual_context: bool = False,
    recent_examples: Optional[List[Dict[str, str]]] = None,
    vision_in_thread: bool = False,
    tag_candidates: Optional[List[str]] = None,
    vision_tag_vocab: Optional[Dict[str, Any]] = None,
    timeout_sec: float = 18.0,
    should_abort: Optional[Callable[[], bool]] = None,
    heartbeat_fn: Optional[Callable[[], None]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Shared Turn-2 caption/title/description collector operating on an ALREADY OPEN engine `page`
    (eliminating redundant CDP reconnects and Playwright subprocess spawns per shot).
    Imports strictly stateless `metadata_parser` so child `cdp_worker` never opens `studio.db`.
    Never raises: returns None cleanly on timeout/abort so Turn 1 images are never lost.
    """
    try:
        from modules.metadata_parser import build_metadata_prompt, parse_metadata_json

        if heartbeat_fn:
            heartbeat_fn()
        _clear_composer_attachments(page)
        if heartbeat_fn:
            heartbeat_fn()
        before = _inspect_generation_dom(page)
        prev_count = int(before.get("assistantCount") or 0)
        prev_text = str(before.get("latestText") or "").strip()

        prompt = build_metadata_prompt(
            theme=theme,
            prompt_final=prompt_final,
            metadata_language=metadata_language,
            index_num=index_num,
            caption_prompt=caption_prompt,
            primary_tag=primary_tag,
            category=category,
            available_categories=available_categories,
            include_visual_context=include_visual_context,
            recent_examples=recent_examples,
            vision_in_thread=vision_in_thread,
            tag_candidates=tag_candidates,
            vision_tag_vocab=vision_tag_vocab,
        )
        _send_chat_message(page, prompt)
        if heartbeat_fn:
            heartbeat_fn()

        start = time.time()
        saw_new_turn = False
        nudged_send = False
        last_seen_text = ""
        stable_text_ticks = 0

        while time.time() - start < timeout_sec:
            if should_abort and should_abort():
                return None
            time.sleep(0.45)
            if heartbeat_fn:
                heartbeat_fn()
            elapsed = time.time() - start
            state = _inspect_generation_dom(page)
            if state.get("domError"):
                return None
            streaming = bool(state.get("streaming"))
            curr_count = int(state.get("assistantCount") or 0)
            latest_text = str(state.get("latestText") or "").strip()

            if curr_count > prev_count or (latest_text and latest_text != prev_text):
                saw_new_turn = True

            if not saw_new_turn and not streaming and elapsed >= 2.5 and not nudged_send:
                nudged_send = True
                try:
                    _send_chat_message(page, prompt)
                except Exception:
                    pass
                continue

            if not saw_new_turn and not streaming and elapsed >= 6.5:
                return None

            if saw_new_turn and latest_text and latest_text != prev_text:
                if latest_text == last_seen_text:
                    stable_text_ticks += 1
                else:
                    last_seen_text = latest_text
                    stable_text_ticks = 0

                parsed = parse_metadata_json(
                    latest_text,
                    theme=theme,
                    allow_freeform=(not streaming or stable_text_ticks >= 2),
                )
                if parsed:
                    if (
                        streaming
                        and (vision_tag_vocab or tag_candidates)
                        and not parsed.get("ai_tags")
                        and elapsed < timeout_sec - 4.0
                        and stable_text_ticks < 2
                    ):
                        continue
                    return parsed
    except Exception as exc:
        logger.warning("In-session CDP metadata turn fell back cleanly: %s", exc)
    return None


def generate_image_via_cdp(
    engine: str,
    prompt_final: str,
    reference_path: Optional[str] = None,
    log_fn: Optional[Callable[[str], None]] = None,
    should_abort: Optional[Callable[[], bool]] = None,
    max_wait_sec: float = 150.0,
    new_chat: bool = True,
    check_ref_similarity: bool = True,
    heartbeat_fn: Optional[Callable[[], None]] = None,
    recycle_tab: bool = False,
    metadata_request: Optional[Dict[str, Any]] = None,
    cdp_port: Optional[int] = None,
    slot_id: int = 1,
    reference_strength: str = "balanced",
    soft_similarity_accept: bool = False,
    realism_mode: str = "real_world",
) -> Dict[str, Any]:
    """
    Generates 1 image via Chrome CDP on the slot's `cdp_port` (`:9222..:9225`),
    using an isolated New Chat per shot (when `new_chat=True`), real Network + DOM
    state monitoring instead of fixed wait guesses, and immediate input-clone rejection.
    """
    from playwright.sync_api import sync_playwright

    target_port = int(cdp_port or CDP_PORT)
    target_endpoint = f"http://{CDP_HOST}:{target_port}"

    def _log(msg: str) -> None:
        logger.info("[CDP:%s#%s:%s] %s", engine.upper(), slot_id, target_port, msg)
        if log_fn:
            log_fn(msg)

    def _hb() -> None:
        if heartbeat_fn:
            heartbeat_fn()

    status = check_cdp_status(force=True, cdp_port=target_port, slot_id=slot_id)
    _hb()
    if not status["connected"]:
        _log(f"Launching / restoring Chrome Slot #{slot_id} (:{target_port})...")
        launch_res = launch_chrome_slot(
            slot_id=slot_id,
            engine=engine,
            force_restart=bool(status.get("windowless")),
            cdp_port=target_port,
        )
        status = launch_res.get("status") or check_cdp_status(
            force=True, cdp_port=target_port, slot_id=slot_id
        )
        if not status["connected"]:
            raise ProviderAuthError(
                f"Chrome Slot #{slot_id} is offline on port :{target_port}. "
                f"Click 'Launch' for Slot #{slot_id} in Settings and sign into your AI account."
            )

    ref_info: Optional[Dict[str, Any]] = None
    ref_dhash: Optional[str] = None
    if reference_path and os.path.exists(reference_path):
        try:
            ref_info = inspect_image_bytes(Path(reference_path).read_bytes())
            ref_dhash = ref_info["dhash"]
        except Exception:
            pass

    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(target_endpoint, timeout=12000)
        except Exception as conn_err:
            if "setDownloadBehavior" in str(conn_err) or "context management" in str(conn_err):
                _log(f"Detected windowless Chrome state on Slot #{slot_id}; reopening :{target_port}...")
                launch_chrome_slot(
                    slot_id=slot_id,
                    engine=engine,
                    force_restart=True,
                    cdp_port=target_port,
                )
                time.sleep(1.5)
                browser = p.chromium.connect_over_cdp(target_endpoint, timeout=12000)
            else:
                raise
        _hb()

        context = browser.contexts[0] if browser.contexts else browser.new_context()
        if recycle_tab:
            _log(f"Recycling {engine.capitalize()} browser tab on Slot #{slot_id} to keep Chrome memory lean...")
        page = _find_or_open_engine_page(context, engine, recycle=recycle_tab)
        _configure_cdp_download_quarantine(browser, context, page)
        _purge_cdp_download_quarantine(max_age_sec=30.0)
        _hb()
        try:
            page.set_default_timeout(15000)
        except Exception:
            pass

        page = _ensure_authenticated(
            page,
            engine,
            slot_id=slot_id,
            cdp_port=target_port,
            context=context,
            log_fn=_log,
            heartbeat_fn=_hb,
        )
        _hb()
        if new_chat:
            page = _start_fresh_chat(page, engine, _log, heartbeat_fn=_hb)
            page = _ensure_authenticated(
                page,
                engine,
                slot_id=slot_id,
                cdp_port=target_port,
                context=context,
                log_fn=_log,
                heartbeat_fn=_hb,
            )
            _hb()
        if engine == "gemini":
            _ensure_gemini_fast_mode(page, _log)
            _hb()
        elif engine == "chatgpt":
            try:
                active_model_label = page.evaluate(
                    """() => {
                        const btn = document.querySelector('button[aria-label="Select ChatGPT model"]');
                        return btn ? (btn.innerText || '').trim() : '';
                    }"""
                )
                if active_model_label:
                    _log(f"ChatGPT active model/effort: {active_model_label}")
            except Exception:
                pass

        attached_ref = False
        if reference_path and os.path.exists(reference_path):
            attached_ref = _attach_reference_image(page, reference_path, _log)
        else:
            _clear_composer_attachments(page)
        _hb()

        before_state = _inspect_generation_dom(page)
        known_srcs = {img.get("src") for img in before_state.get("images", []) if img.get("src")}
        prev_user_count = int(before_state.get("userCount") or 0)
        prev_assistant_count = int(before_state.get("assistantCount") or 0)

        tracker = _CdpNetworkTracker()
        tracker.attach(page)
        try:
            if engine == "muse":
                full_prompt = _adapt_prompt_for_muse(
                    prompt_final,
                    realism_mode=realism_mode,
                    has_reference=attached_ref,
                )
            else:
                full_prompt = (
                    "Generate a new visual image now (output an image, not text). "
                    f"{prompt_final}"
                    if not prompt_final.lower().startswith(("generate ", "create "))
                    else prompt_final
                )
            _log("Sending visual generation prompt to browser session...")
            _send_chat_message(page, full_prompt, has_attachment=attached_ref)
            _hb()

            start_ts = time.time()
            last_hb = start_ts
            last_progress_ts = start_ts
            last_sig = None
            nudged_send = False
            retried_explicit = False
            dom_hang_streak = 0
            no_send_polls = 0
            idle_after_finish_polls = 0
            stable_ticks = 0
            extract_fail_counts: Dict[str, int] = {}

            while time.time() - start_ts < max_wait_sec:
                if should_abort and should_abort():
                    raise RuntimeError("Turn aborted or skipped by operator.")

                time.sleep(0.65)
                now_ts = time.time()
                elapsed = int(now_ts - start_ts)
                state = _inspect_generation_dom(page)
                net = tracker.snapshot()
                _hb()

                if state.get("domError"):
                    dom_hang_streak += 1
                else:
                    dom_hang_streak = 0

                streaming = bool(state.get("streaming"))
                curr_images = state.get("images") or []
                new_imgs = [
                    im
                    for im in curr_images
                    if im.get("src") and im.get("src") not in known_srcs
                ]

                sig = (
                    int(state.get("userCount") or 0),
                    int(state.get("assistantCount") or 0),
                    streaming,
                    len(str(state.get("latestText") or "")),
                    len(curr_images),
                    int(state.get("loadingImagesCount") or 0),
                    int(net["gen_stream_started"]),
                    int(net["gen_stream_finished"]),
                    int(net["active_gen_streams"]),
                    int(net["active_img_requests"]),
                )
                if sig != last_sig or net["last_net_event_ts"] > last_progress_ts:
                    last_sig = sig
                    last_progress_ts = max(now_ts, net["last_net_event_ts"])

                if engine == "chatgpt":
                    # ChatGPT renders progressive blurred/partial previews before turn completion;
                    # wait until stop button disappears, action bar appears, or streams settle.
                    stop_vis = bool(state.get("stopVisible"))
                    action_vis = bool(state.get("actionBarVisible"))
                    if new_imgs and (
                        action_vis
                        or (
                            not stop_vis
                            and not streaming
                            and net["active_img_requests"] == 0
                            and int(state.get("loadingImagesCount") or 0) == 0
                        )
                        or (
                            not stop_vis
                            and net["active_gen_streams"] == 0
                            and net["active_img_requests"] == 0
                        )
                    ):
                        stable_ticks += 2
                    elif new_imgs and not stop_vis:
                        stable_ticks += 1
                    else:
                        stable_ticks = 0
                elif engine == "muse":
                    stop_vis = bool(state.get("stopVisible"))
                    if new_imgs and not stop_vis and not streaming:
                        stable_ticks += 2
                    elif new_imgs and not stop_vis:
                        stable_ticks += 1
                    else:
                        stable_ticks = 0
                elif new_imgs and not streaming and net["active_img_requests"] == 0:
                    stable_ticks += 2
                elif new_imgs:
                    stable_ticks += 1
                else:
                    stable_ticks = 0

                if new_imgs and stable_ticks >= 2:
                    last_sim_err: Optional[ReferenceTooSimilarError] = None
                    ignored_echo = False
                    for cand in reversed(new_imgs):
                        cand_src = cand.get("src") or ""
                        try:
                            extracted = tracker.extract_candidate_bytes(
                                context=context,
                                page=page,
                                src=cand_src,
                                ref_dhash=ref_dhash,
                                log_fn=_log,
                                ref_info=ref_info,
                                check_ref_similarity=check_ref_similarity,
                                reference_strength=reference_strength,
                                soft_similarity_accept=soft_similarity_accept,
                            )
                        except ReferenceTooSimilarError as sim_exc:
                            known_srcs.add(cand_src)
                            still_busy = (
                                streaming
                                or int(state.get("loadingImagesCount") or 0) > 0
                                or net["active_gen_streams"] > 0
                                or net["active_img_requests"] > 0
                                or elapsed < 18
                            )
                            if sim_exc.similarity.get("is_verbatim_echo") and (
                                still_busy or len(new_imgs) > 1
                            ):
                                ignored_echo = True
                                _log("Ignored echoed reference preview in DOM; waiting for generated output...")
                                continue
                            last_sim_err = sim_exc
                            continue

                        if extracted:
                            if metadata_request and not (should_abort and should_abort()):
                                idx_num = int(metadata_request.get("index_num") or 1)
                                _log(
                                    f"Collecting post-image caption prompt (#{idx_num:03d}) inside same {engine.capitalize()} session..."
                                )
                                inline_meta = _collect_metadata_on_open_page(
                                    page,
                                    theme=str(metadata_request.get("theme") or ""),
                                    prompt_final=str(metadata_request.get("prompt_final") or prompt_final),
                                    metadata_language=str(metadata_request.get("metadata_language") or "English"),
                                    index_num=idx_num,
                                    caption_prompt=str(metadata_request.get("caption_prompt") or ""),
                                    primary_tag=str(metadata_request.get("primary_tag") or ""),
                                    category=str(metadata_request.get("category") or ""),
                                    available_categories=metadata_request.get("available_categories"),
                                    include_visual_context=bool(metadata_request.get("include_visual_context", True)),
                                    recent_examples=metadata_request.get("recent_examples"),
                                    vision_in_thread=bool(
                                        metadata_request.get("vision_in_thread", engine == "muse")
                                    ),
                                    tag_candidates=metadata_request.get("tag_candidates"),
                                    vision_tag_vocab=metadata_request.get("vision_tag_vocab"),
                                    timeout_sec=float(metadata_request.get("timeout_sec") or 18.0),
                                    should_abort=should_abort,
                                    heartbeat_fn=_hb,
                                )
                                if inline_meta:
                                    extracted["inline_meta"] = inline_meta
                                    n_ai_tags = len(inline_meta.get("ai_tags") or [])
                                    _log(
                                        f"Collected Turn-2 Vision metadata (#{idx_num:03d}, {n_ai_tags} tags picked)."
                                    )
                            return extracted

                        nat_w = int(cand.get("naturalWidth") or 0)
                        nat_h = int(cand.get("naturalHeight") or 0)
                        if nat_w >= 256 and nat_h >= 256:
                            fails = extract_fail_counts.get(cand_src, 0) + 1
                            extract_fail_counts[cand_src] = fails
                            if fails >= 2:
                                raise RuntimeError(
                                    f"Rendered image detected in {engine.upper()} DOM ({nat_w}x{nat_h}) "
                                    "but could not be extracted."
                                )
                            continue
                        known_srcs.add(cand_src)

                    if last_sim_err is not None and not ignored_echo:
                        raise last_sim_err

                send_confirmed_now = (
                    int(state.get("userCount") or 0) > prev_user_count
                    or int(state.get("assistantCount") or 0) > prev_assistant_count
                    or streaming
                    or net["gen_stream_started"] > 0
                    or bool(new_imgs)
                )
                if not send_confirmed_now:
                    no_send_polls += 1
                else:
                    no_send_polls = 0

                if (
                    send_confirmed_now
                    and not new_imgs
                    and not streaming
                    and net["active_gen_streams"] == 0
                    and net["active_img_requests"] == 0
                    and int(state.get("loadingImagesCount") or 0) == 0
                ):
                    idle_after_finish_polls += 1
                else:
                    idle_after_finish_polls = 0

                action, reason = _evaluate_cdp_turn_signals(
                    engine=engine,
                    dom_state=state,
                    net_state=net,
                    prev_user_count=prev_user_count,
                    prev_assistant_count=prev_assistant_count,
                    new_imgs_count=len(new_imgs),
                    dom_hang_streak=dom_hang_streak,
                    no_send_polls=no_send_polls,
                    nudged_send=nudged_send,
                    idle_after_finish_polls=idle_after_finish_polls,
                    retried_explicit=retried_explicit,
                    seconds_since_progress=(now_ts - last_progress_ts),
                )

                if action == "fail_auth":
                    raise ProviderAuthError(reason)
                if action == "fail_tool_unavailable":
                    raise ProviderToolUnavailableError(reason)
                if action == "fail_transient":
                    raise RuntimeError(reason)
                if action == "nudge_send":
                    nudged_send = True
                    no_send_polls = 0
                    _log(reason)
                    try:
                        _send_chat_message(page, full_prompt)
                    except Exception:
                        pass
                    continue
                if action == "retry_image_prompt":
                    retried_explicit = True
                    nudged_send = True
                    no_send_polls = 0
                    idle_after_finish_polls = 0
                    prev_user_count = int(state.get("userCount") or prev_user_count)
                    prev_assistant_count = int(state.get("assistantCount") or prev_assistant_count)
                    last_progress_ts = time.time()
                    _log(reason)
                    _send_chat_message(
                        page,
                        f"Use your image generation tool right now to generate a visual image for: {prompt_final}",
                    )
                    time.sleep(1.2)
                    continue

                if now_ts - last_hb >= 10.0:
                    last_hb = now_ts
                    status_tag = (
                        f"stream={net['active_gen_streams']}, "
                        f"img_dl={net['active_img_requests'] + int(state.get('loadingImagesCount') or 0)}, "
                        f"imgs={len(new_imgs)}, stop={int(bool(state.get('stopVisible')))}, "
                        f"act={int(bool(state.get('actionBarVisible')))}"
                    )
                    _log(f"Monitoring browser generation ({elapsed}s elapsed, {status_tag})...")

            raise RuntimeError(
                f"Exceeded safety ceiling ({int(max_wait_sec)}s) waiting for {engine.upper()} image generation."
            )
        finally:
            tracker.detach(page)
            tracker.clear_caches()
            _purge_cdp_download_quarantine()
