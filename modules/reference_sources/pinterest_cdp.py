"""
Isolated Chrome CDP Harvester for Pinterest Reference Discovery (`:9226`).

Runs completely independently from the 4-slot AI Generation Chrome Pool (`:9222..:9225`)
using its own dedicated `--user-data-dir` (`chrome_pinterest_ref`), single Pinterest tab,
and disposable subprocess group (`killpg`) so network stalls or tab crashes never affect
the FastAPI server or Muse CDP generation slots.

Intentionally stops cleanly with `auth_required=True` whenever Pinterest displays a login,
checkpoint, or CAPTCHA challenge — operators sign in directly inside the visible Chrome window.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import queue
import random
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Set
import requests

from config import (
    BASE_DIR,
    CDP_HOST,
    PINTEREST_CDP_PORT,
    PINTEREST_CDP_PROFILE_NAME,
    get_chrome_executable_path,
    get_pinterest_cdp_profile_dir,
)
from modules.app_logging import logger

_PINTEREST_CDP_LOCK = threading.RLock()
_PINTEREST_LOCK_META = threading.Lock()
_PINTEREST_ACTIVE_OWNER = ""
_PINTEREST_LAST_RELEASE_TS = 0.0
_PINTEREST_DEPTH = threading.local()
_STATUS_CACHE_LOCK = threading.Lock()
_STATUS_CACHE: Dict[str, Any] = {"ts": 0.0, "port": 0, "data": None}
_STATUS_TTL_SEC = 3.0


@contextmanager
def acquire_pinterest_session(
    owner_label: str = "",
    *,
    cooldown_sec: float = 4.0,
    should_abort: Optional[Callable[[], bool]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Iterator[bool]:
    """
    Job-level, re-entrant, abortable lock for the single Pinterest Chrome station (:9226).
    - Prevents 2 concurrent jobs from interleaving search queries on the same Pinterest account.
    - Respects `should_abort()` both while waiting for the lock and during cooldown sleep.
    - Enforces a natural cooldown between consecutive outer sessions to stay gentle on Pinterest.
    """
    global _PINTEREST_ACTIVE_OWNER, _PINTEREST_LAST_RELEASE_TS

    prev_depth = int(getattr(_PINTEREST_DEPTH, "count", 0))
    acquired = False
    logged_wait = False

    while not acquired:
        if prev_depth > 0:
            acquired = _PINTEREST_CDP_LOCK.acquire()
            break
        acquired = _PINTEREST_CDP_LOCK.acquire(timeout=0.5)
        if acquired:
            break
        if should_abort and should_abort():
            yield False
            return
        if not logged_wait and log_fn:
            with _PINTEREST_LOCK_META:
                active = _PINTEREST_ACTIVE_OWNER or "another job"
            log_fn(f"Waiting for Pinterest station (:{PINTEREST_CDP_PORT}) to finish {active}...")
            logged_wait = True

    is_outermost = prev_depth == 0
    _PINTEREST_DEPTH.count = prev_depth + 1
    try:
        if is_outermost:
            if cooldown_sec > 0.0:
                with _PINTEREST_LOCK_META:
                    last_rel = _PINTEREST_LAST_RELEASE_TS
                if last_rel > 0.0:
                    wait_left = float(cooldown_sec) - (time.time() - last_rel)
                    if wait_left > 0.1:
                        if log_fn:
                            log_fn(
                                f"Pinterest cooldown ({wait_left:.1f}s) before harvesting {owner_label or 'job'}..."
                            )
                        end_cd = time.time() + wait_left
                        while time.time() < end_cd:
                            if should_abort and should_abort():
                                yield False
                                return
                            time.sleep(min(0.25, max(0.05, end_cd - time.time())))
            with _PINTEREST_LOCK_META:
                _PINTEREST_ACTIVE_OWNER = owner_label or "job"
        yield True
    finally:
        cur_depth = max(0, int(getattr(_PINTEREST_DEPTH, "count", 1)) - 1)
        _PINTEREST_DEPTH.count = cur_depth
        if cur_depth == 0:
            with _PINTEREST_LOCK_META:
                _PINTEREST_ACTIVE_OWNER = ""
                _PINTEREST_LAST_RELEASE_TS = time.time()
        _PINTEREST_CDP_LOCK.release()

_BLOCKED_PINIMG_SUBSTRINGS = (
    "/avatars/",
    "/profile_",
    "default_",
    "logo",
    "icon",
    "spinner",
    "/75x75_",
    "/30x30_",
    "/60x60_",
    "/140x140_",
    "/170x/",
)
_ECOMMERCE_DOMAIN_SUBSTRINGS = (
    "amazon.",
    "amzn.",
    "etsy.",
    "aliexpress.",
    "temu.",
    "shein.",
    "shopee.",
    "lazada.",
    "shopify.",
    "ebay.",
    "walmart.",
    "dhgate.",
    "alibaba.",
    "1688.",
    "taobao.",
    "tmall.",
    "tiktokshop",
    "mercari.",
    "poshmark.",
    "depop.",
    "wish.",
    "zalora.",
    "tokopedia.",
    "tiki.vn",
    "sendo.vn",
    "myshopify.",
)
_AD_OR_TEXT_TITLE_RE = re.compile(
    r"(?:"
    r"\b(?:fast\s+delivery|free\s+shipping|cash\s+on\s+delivery|cod\b|shop\s+now|buy\s+now|"
    r"order\s+now|promo\s+code|coupon\s+code|discount\s+code|limited\s+offer|flash\s+sale|"
    r"\d+\s*%\s*off|best\s+seller|add\s+to\s+cart)\b"
    r"|(?:[$€£¥₫]\s*\d+|\b\d+(?:[.,]\d+)?\s*(?:usd|vnd|eur|gbp)\b)"
    r"|\b(?:prompt\s+used|ai\s+prompt|midjourney\s+prompt|before\s*(?:and|&|/)\s*after)\b"
    r"|\b\d{2,}\s+(?:best|top|modern|cool|easy|stylish|cute|amazing|awesome|ultimate|stunning)?\s*"
    r"(?:\w+\s+){0,2}(?:ideas|outfits?|styles?|looks?|tips|ways|prompts?)\b"
    r"|\b(?:adobe\s+stock|shutterstock|getty\s+images|istockphoto|alamy|depositphotos|dreamstime|123rf)\b"
    r")",
    re.IGNORECASE,
)
_PINIMG_URL_RE = re.compile(
    r"https://i\.pinimg\.com/(?:originals|736x|564x|474x|236x)/[a-zA-Z0-9/_-]+\.(?:jpg|jpeg|png|webp)"
)
_CHALLENGE_URL_MARKERS = ("/login", "/checkpoint", "/challenge", "/verify", "/captcha")
_CHALLENGE_TEXT_MARKERS = (
    "recaptcha",
    "hcaptcha",
    "verify you are human",
    "security check",
    "unusual activity",
    "confirm your identity",
)


def _emit(event_type: str, **payload: Any) -> None:
    msg = {"type": event_type, **payload}
    sys.stdout.write(json.dumps(msg, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def _normalize_port(port: Optional[int]) -> int:
    try:
        p = int(port or PINTEREST_CDP_PORT)
    except Exception:
        p = PINTEREST_CDP_PORT
    if p < 9000 or p > 65000:
        return PINTEREST_CDP_PORT
    return p


def _terminate_process_group(proc: subprocess.Popen[bytes]) -> None:
    if os.name == "posix":
        try:
            pgid = os.getpgid(proc.pid)
        except Exception:
            pgid = None
        if pgid:
            if proc.poll() is None:
                try:
                    os.killpg(pgid, signal.SIGTERM)
                    proc.wait(timeout=0.7)
                except Exception:
                    pass
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except Exception:
                pass
    elif os.name == "nt" and proc.poll() is None:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=4,
            )
        except Exception:
            pass

    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=0.6)
        except Exception:
            pass
    if proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=0.8)
    except Exception:
        pass


def _kill_port_process(port: int) -> None:
    target = _normalize_port(port)
    if os.name == "posix":
        try:
            res = subprocess.run(
                ["lsof", "-ti", f"tcp:{target}"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            pids = [tok.strip() for tok in res.stdout.splitlines() if tok.strip().isdigit()]
            for pid_s in pids:
                try:
                    os.kill(int(pid_s), signal.SIGTERM)
                except ProcessLookupError:
                    pass
                except Exception:
                    pass
            if pids:
                time.sleep(0.8)
                res2 = subprocess.run(
                    ["lsof", "-ti", f"tcp:{target}"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                for pid_s in res2.stdout.splitlines():
                    pid_s = pid_s.strip()
                    if pid_s.isdigit():
                        try:
                            os.kill(int(pid_s), signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        except Exception:
                            pass
        except Exception:
            pass
    elif os.name == "nt":
        try:
            subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f"Get-NetTCPConnection -LocalPort {target} -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty OwningProcess -Unique | "
                    "ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }",
                ],
                capture_output=True,
                timeout=5,
            )
        except Exception:
            pass


def check_pinterest_cdp_status(
    port: Optional[int] = None,
    *,
    force: bool = False,
) -> Dict[str, Any]:
    target_port = _normalize_port(port)
    now_ts = time.time()
    if not force:
        with _STATUS_CACHE_LOCK:
            cached = _STATUS_CACHE.get("data")
            if (
                isinstance(cached, dict)
                and _STATUS_CACHE.get("port") == target_port
                and (now_ts - float(_STATUS_CACHE.get("ts") or 0.0)) < _STATUS_TTL_SEC
            ):
                return dict(cached)

    result: Dict[str, Any] = {
        "connected": False,
        "port": target_port,
        "profile_name": PINTEREST_CDP_PROFILE_NAME,
        "page_count": 0,
        "pinterest_tab_open": False,
        "browser": "",
    }
    base_url = f"http://{CDP_HOST}:{target_port}"
    try:
        v_resp = requests.get(f"{base_url}/json/version", timeout=1.5)
        if v_resp.status_code == 200:
            v_data = v_resp.json() if v_resp.content else {}
            result["connected"] = True
            result["browser"] = str(v_data.get("Browser") or "")
            l_resp = requests.get(f"{base_url}/json/list", timeout=1.5)
            if l_resp.status_code == 200 and isinstance(l_resp.json(), list):
                pages = [t for t in l_resp.json() if t.get("type") == "page"]
                result["page_count"] = len(pages)
                result["pinterest_tab_open"] = any(
                    "pinterest." in str(t.get("url") or "").lower() for t in pages
                )
    except Exception:
        pass

    with _STATUS_CACHE_LOCK:
        _STATUS_CACHE["ts"] = now_ts
        _STATUS_CACHE["port"] = target_port
        _STATUS_CACHE["data"] = dict(result)
    return result


def launch_pinterest_chrome(
    port: Optional[int] = None,
    *,
    force_restart: bool = False,
) -> Dict[str, Any]:
    target_port = _normalize_port(port)
    status = check_pinterest_cdp_status(port=target_port, force=True)
    if status["connected"] and not force_restart:
        return {
            "launched": True,
            "success": True,
            "already_running": True,
            "port": target_port,
            "profile_name": PINTEREST_CDP_PROFILE_NAME,
            "message": f"Pinterest Chrome (:{target_port}) is connected ({status['page_count']} tab(s)).",
            "status": status,
        }

    if force_restart:
        logger.info("Restarting dedicated Pinterest Chrome on port %s...", target_port)
        _kill_port_process(target_port)

    chrome_bin = get_chrome_executable_path()
    prof_dir = get_pinterest_cdp_profile_dir()
    prof_dir.mkdir(parents=True, exist_ok=True)
    for lock_name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        lock_file = prof_dir / lock_name
        if lock_file.exists() or lock_file.is_symlink():
            try:
                lock_file.unlink()
            except Exception:
                pass

    cmd = [
        chrome_bin,
        f"--remote-debugging-port={target_port}",
        f"--user-data-dir={str(prof_dir)}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disk-cache-size=52428800",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "https://www.pinterest.com/",
    ]
    try:
        popen_kw: Dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "posix":
            popen_kw["start_new_session"] = True
        elif os.name == "nt":
            popen_kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        subprocess.Popen(cmd, **popen_kw)
    except Exception as exc:
        return {
            "launched": False,
            "success": False,
            "already_running": False,
            "port": target_port,
            "profile_name": PINTEREST_CDP_PROFILE_NAME,
            "message": f"Failed to launch Pinterest Chrome (:{target_port}): {exc}",
            "status": check_pinterest_cdp_status(port=target_port, force=True),
        }

    deadline = time.time() + 10.0
    latest = status
    while time.time() < deadline:
        time.sleep(0.5)
        latest = check_pinterest_cdp_status(port=target_port, force=True)
        if latest["connected"]:
            return {
                "launched": True,
                "success": True,
                "already_running": False,
                "port": target_port,
                "profile_name": PINTEREST_CDP_PROFILE_NAME,
                "message": f"Launched Pinterest Chrome on :{target_port} ({PINTEREST_CDP_PROFILE_NAME}).",
                "status": latest,
            }

    return {
        "launched": False,
        "success": False,
        "already_running": False,
        "port": target_port,
        "profile_name": PINTEREST_CDP_PROFILE_NAME,
        "message": f"Pinterest Chrome did not open CDP port :{target_port} within 10s.",
        "status": latest,
    }


def _is_valid_pinimg_url(url: str) -> bool:
    if not url or "i.pinimg.com/" not in url:
        return False
    low = url.lower()
    if any(b in low for b in _BLOCKED_PINIMG_SUBSTRINGS):
        return False
    return any(ext in low for ext in (".jpg", ".jpeg", ".png", ".webp"))


def _pinimg_stem(url: str) -> str:
    return Path(url.split("?")[0]).stem.lower()


def _collect_node_pinimg_stems(node: Dict[str, Any]) -> Set[str]:
    stems: Set[str] = set()
    images = node.get("images")
    if not isinstance(images, dict):
        return stems
    for key in ("orig", "736x", "564x", "474x", "236x"):
        cand_img = images.get(key)
        if isinstance(cand_img, dict) and cand_img.get("url"):
            raw_url = str(cand_img.get("url") or "").replace("\\/", "/").replace("\\u002F", "/")
            if "i.pinimg.com/" in raw_url:
                stems.add(_pinimg_stem(raw_url))
    return stems


def _is_ad_or_ecommerce_url_or_title(*, title: str = "", url_blob: str = "") -> bool:
    low_u = str(url_blob or "").lower()
    if low_u and any(dom in low_u for dom in _ECOMMERCE_DOMAIN_SUBSTRINGS):
        return True
    clean_t = " ".join(str(title or "").split()).strip()
    if clean_t and _AD_OR_TEXT_TITLE_RE.search(clean_t):
        return True
    return False


def extract_pin_candidates_from_json(
    data: Any,
    *,
    source_ref: str = "",
    label: str = "Pinterest",
    min_side: int = 420,
    min_ratio: float = 0.42,
    max_ratio: float = 2.35,
    rejected_stems_out: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """
    Pure recursive extractor for Pinterest JSON API/resource responses.
    Filters out promoted ads, shopping/merchant pins, e-commerce links, promo/text-card titles,
    videos, story pins, tiny thumbnails, and extreme infographic ratios BEFORE downloading bytes.
    """
    found: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    seen_stems: Set[str] = set()

    def _reject_node(node: Dict[str, Any]) -> None:
        if rejected_stems_out is not None:
            rejected_stems_out.update(_collect_node_pinimg_stems(node))

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for el in node:
                _walk(el)
            return
        if not isinstance(node, dict):
            return

        images = node.get("images")
        if isinstance(images, dict) and any(k in images for k in ("orig", "736x", "564x")):
            # Reject ads / sponsored pins, shopping/merchant pins, videos, and multi-page story/idea pins
            is_promoted = bool(
                node.get("is_promoted")
                or node.get("promoter")
                or node.get("promoted_is_removable")
                or node.get("ad_match_reason")
                or node.get("promoted_lead_form")
                or node.get("is_promoted_by_user")
            )
            rich_meta = node.get("rich_metadata")
            shopping_flags = node.get("shopping_flags")
            is_shopping = bool(
                node.get("buyable_product")
                or node.get("product_pin_data")
                or node.get("is_shop_the_look")
                or node.get("is_shoppable")
                or node.get("catalog_id")
                or (isinstance(shopping_flags, list) and len(shopping_flags) > 0)
                or (bool(shopping_flags) and not isinstance(shopping_flags, list))
                or (isinstance(rich_meta, dict) and bool(rich_meta.get("products")))
            )
            is_video = bool(
                node.get("is_video")
                or node.get("videos")
                or (isinstance(node.get("type"), str) and "video" in node.get("type", "").lower())
            )
            is_story = bool(node.get("story_pin_data") or node.get("story_pin_data_id"))
            if is_promoted or is_shopping or is_video or is_story:
                _reject_node(node)
                return

            link_blob = " ".join(
                str(node.get(k) or "") for k in ("domain", "link", "tracked_link")
            ).lower()
            raw_title = (
                node.get("grid_title")
                or node.get("title")
                or node.get("auto_alt_text")
                or node.get("description")
                or ""
            )
            clean_title = " ".join(str(raw_title).split()).strip()[:120]
            if _is_ad_or_ecommerce_url_or_title(title=clean_title, url_blob=link_blob):
                _reject_node(node)
                return

            best_img = None
            for key in ("orig", "736x", "564x"):
                cand_img = images.get(key)
                if isinstance(cand_img, dict) and cand_img.get("url"):
                    best_img = cand_img
                    break

            if isinstance(best_img, dict):
                raw_url = str(best_img.get("url") or "").replace("\\/", "/").replace("\\u002F", "/")
                if _is_valid_pinimg_url(raw_url):
                    w = int(best_img.get("width") or 0)
                    h = int(best_img.get("height") or 0)
                    size_ok = True
                    if w > 0 and h > 0:
                        ratio = w / float(h)
                        if min(w, h) < min_side or ratio < min_ratio or ratio > max_ratio:
                            size_ok = False
                    if size_ok:
                        pin_id = str(node.get("id") or "").strip()
                        stem = _pinimg_stem(raw_url)
                        if rejected_stems_out is not None and stem in rejected_stems_out:
                            return
                        if (pin_id and pin_id in seen_ids) or stem in seen_stems:
                            return
                        if pin_id:
                            seen_ids.add(pin_id)
                        seen_stems.add(stem)
                        found.append(
                            {
                                "image_url": raw_url,
                                "pin_id": pin_id,
                                "width": w,
                                "height": h,
                                "source_ref": (
                                    f"https://www.pinterest.com/pin/{pin_id}/"
                                    if pin_id and pin_id.isdigit()
                                    else source_ref
                                ),
                                "title": clean_title or f"{label} · #{len(found) + 1}",
                                "via_json": True,
                            }
                        )
                        return

        for val in node.values():
            if isinstance(val, (dict, list)):
                _walk(val)

    _walk(data)
    return found


def _extract_dom_pinimg_urls(raw_texts: List[str]) -> List[str]:
    out: List[str] = []
    seen_stems: Set[str] = set()
    for chunk in raw_texts:
        norm = str(chunk or "").replace("\\/", "/").replace("\\u002F", "/").replace("&amp;", "&")
        for m in _PINIMG_URL_RE.findall(norm):
            if not _is_valid_pinimg_url(m):
                continue
            stem = _pinimg_stem(m)
            if stem not in seen_stems:
                seen_stems.add(stem)
                out.append(m)
    return out


def _detect_auth_or_challenge(page: Any, candidate_count: int) -> tuple[bool, str]:
    try:
        cur_url = str(page.url or "").lower()
    except Exception:
        cur_url = ""
    if any(marker in cur_url for marker in _CHALLENGE_URL_MARKERS):
        return True, f"Pinterest redirected to login/checkpoint ({cur_url}). Please sign in inside Chrome :{PINTEREST_CDP_PORT} and retry."

    try:
        diag = page.evaluate(
            """() => {
                const bodyText = (document.body?.innerText || '').toLowerCase().slice(0, 2500);
                const hasChallengeIframe = Array.from(document.querySelectorAll('iframe')).some(f => {
                    const src = (f.src || '').toLowerCase();
                    const title = (f.title || '').toLowerCase();
                    if (src.includes('/anchor')) return false;
                    const s = src + ' ' + title;
                    if (!s.includes('captcha') && !s.includes('recaptcha') && !s.includes('hcaptcha') && !s.includes('challenge') && !s.includes('arkose')) {
                        return false;
                    }
                    const r = f.getBoundingClientRect();
                    const cs = window.getComputedStyle(f);
                    const visible = cs.display !== 'none' && cs.visibility !== 'hidden' && parseFloat(cs.opacity || '1') > 0.05;
                    return visible && r.width >= 120 && r.height >= 120;
                });
                const hasPwdInput = Boolean(document.querySelector('input[type="password"]'));
                const pinImgs = Array.from(document.querySelectorAll('img')).filter(i => {
                    if (!(i.src || '').includes('i.pinimg.com/')) return false;
                    const r = i.getBoundingClientRect();
                    return r.width > 80 && r.height > 80;
                }).length;
                return { bodyText, hasChallengeIframe, hasPwdInput, pinImgs };
            }"""
        )
        pin_imgs = int(diag.get("pinImgs") or 0)
        if diag.get("hasChallengeIframe"):
            return True, f"Pinterest presented a verification/CAPTCHA check. Complete it directly in Chrome :{PINTEREST_CDP_PORT} and retry."
        body_low = str(diag.get("bodyText") or "")
        if pin_imgs < 3 and candidate_count == 0 and any(m in body_low for m in _CHALLENGE_TEXT_MARKERS):
            return True, f"Pinterest requested account verification. Complete it directly in Chrome :{PINTEREST_CDP_PORT} and retry."
        if diag.get("hasPwdInput") and pin_imgs < 3 and candidate_count == 0:
            return True, f"Pinterest login required. Sign in once in the dedicated Chrome :{PINTEREST_CDP_PORT} window and retry."
    except Exception:
        pass
    return False, ""


def _harvest_in_cdp_worker(payload: Dict[str, Any]) -> Dict[str, Any]:
    from playwright.sync_api import sync_playwright

    port = _normalize_port(payload.get("port"))
    target_url = str(payload.get("target_url") or "").strip()
    input_kind = str(payload.get("input_kind") or "keyword").strip().lower()
    label = str(payload.get("label") or "Pinterest").strip()
    desired = max(6, int(payload.get("desired_candidates") or 24))
    include_related = bool(payload.get("include_related", True))
    max_scrolls = max(2, min(40, int(payload.get("max_scrolls") or 4)))

    candidates: List[Dict[str, Any]] = []
    seen_stems: Set[str] = set()
    rejected_stems: Set[str] = set()
    seen_ids: Set[str] = set()

    def _add_candidate(item: Dict[str, Any]) -> bool:
        url = str(item.get("image_url") or "")
        if not _is_valid_pinimg_url(url):
            return False
        stem = _pinimg_stem(url)
        pid = str(item.get("pin_id") or "").strip()
        if stem in rejected_stems or stem in seen_stems or (pid and pid in seen_ids):
            return False
        seen_stems.add(stem)
        if pid:
            seen_ids.add(pid)
        candidates.append(item)
        return True

    def _on_response(response: Any) -> None:
        try:
            r_url = str(response.url or "").lower()
            if "pinterest." not in r_url:
                return
            if not any(k in r_url for k in ("/resource/", "graphql", "/v3/")):
                return
            ctype = str(response.headers.get("content-type") or "").lower()
            if "json" not in ctype:
                return
            if response.status != 200:
                return
            data = response.json()
            for item in extract_pin_candidates_from_json(
                data,
                source_ref=target_url,
                label=label,
                rejected_stems_out=rejected_stems,
            ):
                _add_candidate(item)
        except Exception:
            pass

    _emit("heartbeat")
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://{CDP_HOST}:{port}")
        if not browser.contexts:
            raise RuntimeError(f"No browser context found on Pinterest Chrome :{port}.")
        context = browser.contexts[0]
        page = None
        for pg in context.pages:
            try:
                if "pinterest." in str(pg.url or "").lower():
                    page = pg
                    break
            except Exception:
                continue
        if page is None:
            page = context.new_page()

        page.on("response", _on_response)
        _emit("log", msg=f"Navigating Pinterest CDP (:{port}) to {label}...")
        page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
        _emit("heartbeat")
        page.wait_for_timeout(2400)
        _emit("heartbeat")

        auth_req, auth_msg = _detect_auth_or_challenge(page, len(candidates))
        if auth_req:
            return {
                "candidates": [],
                "auth_required": True,
                "auth_message": auth_msg,
                "json_hits": 0,
                "dom_hits": 0,
            }

        should_scroll = (input_kind != "pin_url") or include_related
        if should_scroll:
            stale_scrolls = 0
            for scroll_idx in range(max_scrolls):
                if len(candidates) >= desired:
                    break
                prev_cnt = len(candidates)
                try:
                    page.mouse.wheel(0, random.randint(1100, 1750))
                except Exception:
                    try:
                        page.evaluate("() => window.scrollBy(0, 1400)")
                    except Exception:
                        pass
                delay_ms = int(random.uniform(1.4, 2.5) * 1000)
                page.wait_for_timeout(delay_ms)
                _emit("heartbeat")
                _emit(
                    "log",
                    msg=f"Pinterest CDP scroll {scroll_idx + 1}/{max_scrolls}: {len(candidates)} clean JSON pin(s) intercepted.",
                )
                if len(candidates) == prev_cnt:
                    stale_scrolls += 1
                    if stale_scrolls >= 3 and scroll_idx >= 2:
                        _emit(
                            "log",
                            msg="Pinterest scroll plateau reached after 3 stale scrolls — moving on.",
                        )
                        break
                else:
                    stale_scrolls = 0
                auth_req2, auth_msg2 = _detect_auth_or_challenge(page, len(candidates))
                if auth_req2:
                    return {
                        "candidates": candidates,
                        "auth_required": True,
                        "auth_message": auth_msg2,
                        "json_hits": len(candidates),
                        "dom_hits": 0,
                    }

        json_hits = len(candidates)
        dom_hits = 0
        if len(candidates) < desired:
            try:
                ecom_domains = list(_ECOMMERCE_DOMAIN_SUBSTRINGS)
                dom_srcs: List[str] = page.evaluate(
                    """(ecomDomains) => {
                        const out = [];
                        let cards = Array.from(document.querySelectorAll('[data-test-id="pin"], [data-test-id="pinWrapper"]'));
                        if (cards.length === 0) {
                            cards = Array.from(document.querySelectorAll('div[role="listitem"]'));
                        }
                        const adRe = /(?:\\bpromoted\\b|\\bsponsored\\b|\\bad\\s+by\\b|\\bshop\\s+now\\b|\\bbuy\\s+now\\b|\\bcod\\b|\\bfast\\s+delivery\\b|\\bfree\\s+shipping\\b|[$€£¥₫]\\s*\\d+)/i;
                        cards.forEach(card => {
                            const txt = ((card.innerText || '') + ' ' + (card.getAttribute('aria-label') || '')).toLowerCase();
                            if (adRe.test(txt)) return;
                            const links = Array.from(card.querySelectorAll('a[href]'));
                            const isEcom = links.some(a => {
                                const h = (a.getAttribute('href') || '').toLowerCase();
                                return ecomDomains.some(d => h.includes(d));
                            });
                            if (isEcom) return;
                            card.querySelectorAll('img').forEach(img => {
                                const nw = img.naturalWidth || 0;
                                const nh = img.naturalHeight || 0;
                                if (nw && nh && Math.min(nw, nh) < 260) return;
                                if (img.srcset) {
                                    img.srcset.split(',').forEach(part => {
                                        const u = part.trim().split(' ')[0];
                                        if (u) out.push(u);
                                    });
                                }
                                if (img.src) out.push(img.src);
                            });
                        });
                        return out;
                    }""",
                    ecom_domains,
                )
                for u in _extract_dom_pinimg_urls(dom_srcs):
                    if _add_candidate(
                        {
                            "image_url": u,
                            "pin_id": "",
                            "width": 0,
                            "height": 0,
                            "source_ref": target_url,
                            "title": f"{label} · #{len(candidates) + 1}",
                            "via_json": False,
                        }
                    ):
                        dom_hits += 1
                    if len(candidates) >= desired * 2:
                        break
            except Exception:
                pass

    return {
        "candidates": candidates[: max(desired * 2, desired)],
        "auth_required": False,
        "auth_message": "",
        "json_hits": json_hits,
        "dom_hits": dom_hits,
    }


def harvest_pinterest_via_cdp_isolated(
    target_url: str,
    input_kind: str = "keyword",
    label: str = "Pinterest",
    *,
    desired_candidates: int = 24,
    port: Optional[int] = None,
    include_related: bool = True,
    max_scrolls: int = 4,
    auto_launch: bool = True,
    watchdog_sec: float = 35.0,
    hard_timeout_sec: float = 95.0,
    log_fn: Optional[Callable[[str], None]] = None,
    should_abort: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """
    Runs a Pinterest CDP harvest inside a serialized, disposable OS process group.
    Never touches AI generation Chrome slots (`:9222..:9225`).
    """
    target_port = _normalize_port(port)
    eff_scrolls = max(int(max_scrolls or 4), min(30, max(3, int(desired_candidates) // 10)))
    eff_hard_timeout = max(float(hard_timeout_sec), 65.0 + eff_scrolls * 8.0)

    def _log(msg: str) -> None:
        if log_fn:
            log_fn(msg)

    with acquire_pinterest_session(
        owner_label=label,
        cooldown_sec=0.0,
        should_abort=should_abort,
        log_fn=_log,
    ) as acquired:
        if not acquired:
            return {
                "candidates": [],
                "auth_required": False,
                "auth_message": "",
                "error": "Aborted while waiting for Pinterest station.",
                "json_hits": 0,
                "dom_hits": 0,
            }
        st = check_pinterest_cdp_status(port=target_port, force=True)
        if not st["connected"]:
            if not auto_launch:
                return {
                    "candidates": [],
                    "auth_required": False,
                    "auth_message": "",
                    "error": f"Pinterest Chrome :{target_port} is offline.",
                    "json_hits": 0,
                    "dom_hits": 0,
                }
            _log(f"Launching dedicated Pinterest Chrome (:{target_port})...")
            launched = launch_pinterest_chrome(port=target_port)
            if not launched.get("connected") and not launched.get("success"):
                return {
                    "candidates": [],
                    "auth_required": False,
                    "auth_message": "",
                    "error": str(launched.get("message") or f"Failed to start Pinterest Chrome :{target_port}."),
                    "json_hits": 0,
                    "dom_hits": 0,
                }
            time.sleep(1.0)

        err_tmp = tempfile.NamedTemporaryFile(prefix="_studio_pincdp_", suffix=".log", delete=False)
        err_path = Path(err_tmp.name)
        err_tmp.close()

        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        popen_kwargs: Dict[str, Any] = {
            "cwd": str(BASE_DIR),
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "env": env,
        }
        if os.name == "posix":
            popen_kwargs["start_new_session"] = True
        elif os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)

        err_fh = open(err_path, "wb")
        proc = subprocess.Popen(
            [sys.executable, "-m", "modules.reference_sources.pinterest_cdp"],
            stderr=err_fh,
            **popen_kwargs,
        )
        err_fh.close()

        payload = {
            "port": target_port,
            "target_url": target_url,
            "input_kind": input_kind,
            "label": label,
            "desired_candidates": int(desired_candidates),
            "include_related": bool(include_related),
            "max_scrolls": eff_scrolls,
        }
        line_q: "queue.Queue[Optional[str]]" = queue.Queue()

        def _reader() -> None:
            try:
                assert proc.stdout is not None
                for raw_line in iter(proc.stdout.readline, b""):
                    line_q.put(raw_line.decode("utf-8", errors="replace"))
            finally:
                line_q.put(None)

        threading.Thread(target=_reader, daemon=True).start()

        try:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(payload, ensure_ascii=True).encode("utf-8"))
            proc.stdin.close()

            start_ts = time.time()
            last_hb_ts = start_ts
            final_done: Optional[Dict[str, Any]] = None
            final_err: Optional[str] = None
            eof = False

            def _handle_line(line: str) -> None:
                nonlocal last_hb_ts, final_done, final_err
                stripped = line.strip()
                if not stripped:
                    return
                try:
                    ev = json.loads(stripped)
                except Exception:
                    return
                ev_type = ev.get("type")
                if ev_type == "heartbeat":
                    last_hb_ts = time.time()
                elif ev_type == "log":
                    last_hb_ts = time.time()
                    _log(str(ev.get("msg") or ""))
                elif ev_type == "done":
                    final_done = ev.get("result") if isinstance(ev.get("result"), dict) else {}
                elif ev_type == "error":
                    final_err = str(ev.get("msg") or "Pinterest CDP harvester failed.")

            while True:
                if should_abort and should_abort():
                    _terminate_process_group(proc)
                    return {
                        "candidates": [],
                        "auth_required": False,
                        "auth_message": "",
                        "error": "Aborted by operator.",
                        "json_hits": 0,
                        "dom_hits": 0,
                    }
                try:
                    item = line_q.get(timeout=0.25)
                    while True:
                        if item is None:
                            eof = True
                            break
                        _handle_line(item)
                        if final_done is not None or final_err is not None:
                            break
                        item = line_q.get_nowait()
                except queue.Empty:
                    pass

                if final_done is not None or final_err is not None:
                    try:
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass
                    _terminate_process_group(proc)
                    break

                if eof and proc.poll() is not None:
                    break

                now_ts = time.time()
                if now_ts - last_hb_ts >= watchdog_sec:
                    _terminate_process_group(proc)
                    return {
                        "candidates": [],
                        "auth_required": False,
                        "auth_message": "",
                        "error": f"Pinterest CDP stalled for {int(watchdog_sec)}s.",
                        "json_hits": 0,
                        "dom_hits": 0,
                    }
                if now_ts - start_ts >= eff_hard_timeout:
                    _terminate_process_group(proc)
                    return {
                        "candidates": [],
                        "auth_required": False,
                        "auth_message": "",
                        "error": f"Pinterest CDP exceeded {int(eff_hard_timeout)}s timeout.",
                        "json_hits": 0,
                        "dom_hits": 0,
                    }

            if final_done is not None:
                return final_done

            stderr_tail = ""
            try:
                if err_path.exists():
                    stderr_tail = err_path.read_text(encoding="utf-8", errors="replace").strip()[-300:]
            except Exception:
                pass
            return {
                "candidates": [],
                "auth_required": False,
                "auth_message": "",
                "error": final_err or stderr_tail or f"Pinterest CDP exited unexpectedly (code {proc.returncode}).",
                "json_hits": 0,
                "dom_hits": 0,
            }
        finally:
            _terminate_process_group(proc)
            try:
                err_path.unlink(missing_ok=True)
            except Exception:
                pass


def _worker_entrypoint() -> None:
    _emit("heartbeat")
    raw_in = sys.stdin.read()
    payload = json.loads(raw_in)
    try:
        result = _harvest_in_cdp_worker(payload)
        _emit("done", result=result)
    except Exception as exc:
        _emit("error", msg=str(exc))


if __name__ == "__main__":
    _worker_entrypoint()
