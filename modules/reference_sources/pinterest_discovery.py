import os
from pathlib import Path
import re
import tempfile
import threading
import urllib.parse
import uuid
from typing import Any, Callable, Dict, List, Optional, Set
import requests

from config import PINTEREST_CDP_PORT, REFERENCES_DIR, get_chrome_executable_path
from database.db_manager import db, slugify_theme
from modules.reference_sources.auto_curator import (
    commit_curated_candidates_to_db,
    curate_candidates_via_vision,
    download_and_filter_candidates,
)
from modules.reference_sources.image_utils import dhash_distance, inspect_image_bytes
from modules.reference_sources.pinterest_cdp import (
    acquire_pinterest_session,
    harvest_pinterest_via_cdp_isolated,
)

_IN_FLIGHT_LOCK = threading.Lock()
_IN_FLIGHT_PIN_STEMS: Set[str] = set()

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    # Explicitly avoid image/avif so i.pinimg.com serves standard JPEG/PNG/WebP
    "Accept": "image/jpeg,image/png,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

BLOCKED_SUBSTRINGS = (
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


def detect_pinterest_input_kind(raw_input: str) -> Dict[str, str]:
    """
    Classifies a Pinterest query into:
    - 'pin_url': e.g. https://www.pinterest.com/pin/123456789/
    - 'board_url': e.g. https://www.pinterest.com/username/board-slug/
    - 'keyword': free-text keyword or tag
    """
    text = (raw_input or "").strip()
    if text.startswith(("http://", "https://")) and ("pinterest." in text or "pin.it" in text):
        pin_match = re.search(r"/pin/(?:[\w-]+--)?(\d+)", text)
        if pin_match:
            return {
                "kind": "pin_url",
                "pin_id": pin_match.group(1),
                "url": text,
                "label": f"Pin #{pin_match.group(1)}",
            }
        parsed = urllib.parse.urlparse(text)
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] not in ("search", "ideas", "today", "pin"):
            return {
                "kind": "board_url",
                "board_path": f"{parts[0]}/{parts[1]}",
                "url": text,
                "label": f"Board @{parts[0]}/{parts[1]}",
            }
    clean_kw = text.lstrip("#").strip()
    return {
        "kind": "keyword",
        "keyword": clean_kw,
        "url": f"https://www.pinterest.com/search/pins/?q={urllib.parse.quote(clean_kw)}&rs=typed",
        "label": f"Keyword '{clean_kw}'",
    }


def _is_valid_pinimg_url(url: str) -> bool:
    if not url or "i.pinimg.com/" not in url:
        return False
    lower = url.lower()
    if any(b in lower for b in BLOCKED_SUBSTRINGS):
        return False
    return any(ext in lower for ext in (".jpg", ".jpeg", ".png", ".webp"))


def _upgrade_pinimg_resolution(url: str) -> List[str]:
    clean = url.split("?")[0].replace("\\/", "/").replace("\\u002F", "/")
    upgraded = re.sub(r"/(?:236x|474x|564x)/", "/736x/", clean)
    originals = re.sub(r"/(?:236x|474x|564x|736x)/", "/originals/", clean)
    candidates: List[str] = []
    for u in (originals, upgraded, clean):
        if u not in candidates:
            candidates.append(u)
    return candidates


def _extract_pinimg_urls(raw_text: str) -> List[str]:
    normalized = (
        raw_text.replace("\\/", "/")
        .replace("\\u002F", "/")
        .replace("&amp;", "&")
    )
    pattern = r"https://i\.pinimg\.com/(?:originals|736x|564x|474x|236x)/[a-zA-Z0-9/_-]+\.(?:jpg|jpeg|png|webp)"
    matches = re.findall(pattern, normalized)
    ordered: List[str] = []
    seen_keys: set[str] = set()
    for m in matches:
        if not _is_valid_pinimg_url(m):
            continue
        key = Path(m).stem
        if key not in seen_keys:
            seen_keys.add(key)
            ordered.append(m)
    return ordered


def _discover_via_official_api(
    info: Dict[str, str],
    access_token: str,
    limit: int = 8,
) -> List[Dict[str, Any]]:
    """Attempts Pinterest API v5 when an official access token is configured."""
    headers = {
        "Authorization": f"Bearer {access_token.strip()}",
        "Accept": "application/json",
    }
    results: List[Dict[str, Any]] = []
    try:
        if info["kind"] == "pin_url" and info.get("pin_id"):
            resp = requests.get(
                f"https://api.pinterest.com/v5/pins/{info['pin_id']}",
                headers=headers,
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                images = (data.get("media") or {}).get("images") or {}
                best = (
                    images.get("1200x")
                    or images.get("600x")
                    or images.get("400x300")
                    or next(iter(images.values()), {})
                )
                if best and best.get("url"):
                    results.append(
                        {
                            "image_url": best["url"],
                            "source_ref": f"pinterest:pin:{info['pin_id']}",
                            "title": data.get("title") or data.get("description") or info["label"],
                        }
                    )
        else:
            resp = requests.get(
                "https://api.pinterest.com/v5/pins",
                headers=headers,
                params={"page_size": min(limit, 25)},
                timeout=10,
            )
            if resp.status_code == 200:
                items = resp.json().get("items") or []
                for item in items:
                    images = (item.get("media") or {}).get("images") or {}
                    best = (
                        images.get("1200x")
                        or images.get("600x")
                        or next(iter(images.values()), {})
                    )
                    if best and best.get("url"):
                        results.append(
                            {
                                "image_url": best["url"],
                                "source_ref": f"pinterest:pin:{item.get('id', '')}",
                                "title": item.get("title") or item.get("description") or info["label"],
                            }
                        )
    except Exception:
        pass
    return results


def _discover_via_browser_and_http(
    info: Dict[str, str],
    limit: int = 8,
) -> List[Dict[str, Any]]:
    """Fetches candidate pin URLs from a Pin URL, Board URL, or Keyword search."""
    target_url = info["url"]
    found_urls: List[str] = []

    # Layer 1: Headless Chromium rendering of the target Pinterest URL
    try:
        from playwright.sync_api import sync_playwright

        chrome_path = get_chrome_executable_path()
        with sync_playwright() as p:
            launch_kwargs: Dict[str, Any] = {
                "headless": True,
                "args": ["--no-sandbox", "--disable-blink-features=AutomationControlled"],
            }
            if chrome_path and os.path.exists(chrome_path):
                launch_kwargs["executable_path"] = chrome_path
            browser = p.chromium.launch(**launch_kwargs)
            context = browser.new_context(
                user_agent=HEADERS["User-Agent"],
                viewport={"width": 1440, "height": 960},
            )
            page = context.new_page()
            try:
                page.goto(target_url, wait_until="domcontentloaded", timeout=20000)
                page.wait_for_timeout(2200)
                if info["kind"] != "pin_url":
                    page.mouse.wheel(0, 1400)
                    page.wait_for_timeout(1200)
                dom_srcs: List[str] = page.evaluate(
                    """() => {
                        const out = [];
                        document.querySelectorAll('img').forEach(img => {
                            if (img.srcset) {
                                img.srcset.split(',').forEach(part => {
                                    const u = part.trim().split(' ')[0];
                                    if (u) out.push(u);
                                });
                            }
                            if (img.src) out.push(img.src);
                        });
                        return out;
                    }"""
                )
                html = page.content()
                for u in dom_srcs + _extract_pinimg_urls(html):
                    if _is_valid_pinimg_url(u) and u not in found_urls:
                        found_urls.append(u)
            finally:
                browser.close()
    except Exception:
        pass

    # Layer 2: Direct HTTP fetch if still below limit
    if len(found_urls) < limit:
        try:
            resp = requests.get(target_url, headers=HEADERS, timeout=12)
            if resp.status_code == 200:
                for u in _extract_pinimg_urls(resp.text):
                    if u not in found_urls:
                        found_urls.append(u)
        except Exception:
            pass

    results: List[Dict[str, Any]] = []
    seen_stems: set[str] = set()
    for u in found_urls:
        stem = Path(u.split("?")[0]).stem
        if stem in seen_stems:
            continue
        seen_stems.add(stem)
        results.append(
            {
                "image_url": u,
                "source_ref": target_url,
                "title": f"{info['label']} · #{len(results) + 1}",
            }
        )
        if len(results) >= limit * 2:
            break
    return results


def expand_discovery_queries(query_or_url: str, *, target_count: int = 6, wave: int = 0) -> List[str]:
    raw = str(query_or_url or "").strip()
    if not raw:
        return []
    info = detect_pinterest_input_kind(raw)
    cnt = int(target_count or 6)
    low = raw.lower()
    if info["kind"] != "keyword":
        return [raw] if wave == 0 else []

    if wave == 1:
        suffix_candidates = (
            ("street style", "street style"),
            ("candid portrait", "candid"),
            ("natural light photography", "natural light"),
            ("fashion photography", "fashion"),
        )
        out_w: List[str] = []
        for suffix, guard_tok in suffix_candidates:
            if guard_tok not in low:
                out_w.append(f"{raw} {suffix}")
        return out_w

    if wave >= 2:
        suffix_candidates = (
            ("minimalist aesthetic", "minimalist"),
            ("film photography", "film"),
            ("magazine shoot", "magazine"),
            ("casual outfit", "casual"),
        )
        out_w = []
        for suffix, guard_tok in suffix_candidates:
            if guard_tok not in low:
                out_w.append(f"{raw} {suffix}")
        return out_w

    if cnt <= 10:
        return [raw]
    out = [raw]
    if cnt <= 20:
        suffix_candidates = (("editorial photography", "editorial"),)
    elif cnt <= 45:
        suffix_candidates = (
            ("editorial photography", "editorial"),
            ("portrait photoshoot", "photoshoot"),
            ("lookbook style", "lookbook"),
        )
    else:
        suffix_candidates = (
            ("editorial photography", "editorial"),
            ("portrait photoshoot", "photoshoot"),
            ("lookbook style", "lookbook"),
            ("fashion campaign", "campaign"),
            ("studio aesthetic", "aesthetic"),
        )
    for suffix, guard_tok in suffix_candidates:
        if guard_tok not in low:
            out.append(f"{raw} {suffix}")
    return out


def _find_matching_local_curated_refs(
    query_norm: str,
    limit: int,
) -> List[Dict[str, Any]]:
    if not query_norm or limit <= 0:
        return []
    q_low = " ".join(query_norm.lower().split())
    matched: List[Dict[str, Any]] = []
    try:
        for ref in db.list_references(source_type="pinterest", limit=1000):
            if not ref.get("exists_on_disk"):
                continue
            meta = ref.get("metadata") if isinstance(ref.get("metadata"), dict) else {}
            if not meta.get("curated"):
                continue
            r_qn = " ".join(str(meta.get("query_norm") or "").lower().split())
            if r_qn and r_qn == q_low:
                matched.append(ref)
                if len(matched) >= limit:
                    break
    except Exception:
        return []
    return matched


def discover_pinterest_references(
    query_or_url: str,
    limit: int = 6,
    log_fn: Optional[Callable[[str], None]] = None,
    *,
    use_cdp: Optional[bool] = None,
    include_related: bool = True,
) -> Dict[str, Any]:
    """
    Discovers candidate reference images from Pinterest (Keyword, Pin URL, or Board URL),
    downloads validated images into `data/references/` as reference records with
    `source_type='pinterest'` and `usage_rights='inspiration_reference_only'`.
    Prioritizes dedicated Pinterest Chrome CDP (`:9226`) when `pinterest_cdp_enabled` is ON,
    falling back seamlessly to legacy API v5 / Playwright headless discovery if OFF or empty.
    Never copies Pinterest files into `exports/`.
    """
    def _log(msg: str) -> None:
        if log_fn:
            log_fn(msg)

    info = detect_pinterest_input_kind(query_or_url)
    settings = db.get_settings(include_secrets=True)
    token = str(settings.get("pinterest_access_token") or "").strip()
    cdp_enabled = (
        bool(use_cdp)
        if use_cdp is not None
        else bool(settings.get("pinterest_cdp_enabled", True))
    )
    cdp_port = int(settings.get("pinterest_cdp_port") or PINTEREST_CDP_PORT)

    _log(f"Discovering Pinterest candidates for {info['label']} (kind={info['kind']})...")
    raw_candidates: List[Dict[str, Any]] = []
    discovery_via = "legacy"
    auth_required = False
    auth_message = ""

    if cdp_enabled:
        cdp_res = harvest_pinterest_via_cdp_isolated(
            target_url=info["url"],
            input_kind=info["kind"],
            label=info["label"],
            desired_candidates=max(12, limit * 3),
            port=cdp_port,
            include_related=include_related,
            max_scrolls=min(30, max(3, (limit * 3) // 10)),
            log_fn=_log,
        )
        if cdp_res.get("auth_required"):
            auth_required = True
            auth_message = str(cdp_res.get("auth_message") or "")
            _log(auth_message or f"Pinterest login required on Chrome :{cdp_port}.")
            return {
                "input_info": info,
                "api_token_configured": bool(token),
                "discovery_via": "pinterest_cdp",
                "auth_required": True,
                "auth_message": auth_message,
                "count": 0,
                "references": [],
            }
        cdp_cands = list(cdp_res.get("candidates") or [])
        if cdp_cands:
            raw_candidates.extend(cdp_cands)
            discovery_via = "pinterest_cdp"
        elif cdp_res.get("error"):
            _log(f"Pinterest CDP note: {cdp_res['error']} — falling back to legacy discovery.")

    if len(raw_candidates) < limit and token:
        api_cands = _discover_via_official_api(info, token, limit=limit)
        if api_cands:
            raw_candidates.extend(api_cands)
            if discovery_via == "legacy":
                discovery_via = "pinterest_api_v5"

    if len(raw_candidates) < limit:
        browser_candidates = _discover_via_browser_and_http(info, limit=limit)
        if browser_candidates:
            raw_candidates.extend(browser_candidates)
            if discovery_via == "legacy":
                discovery_via = "legacy_headless"

    saved_references: List[Dict[str, Any]] = []
    seen_md5s: Set[str] = set()
    seen_dhashes: List[str] = []
    REFERENCES_DIR.mkdir(parents=True, exist_ok=True)

    for cand in raw_candidates:
        if len(saved_references) >= limit:
            break
        base_url = cand["image_url"]
        for candidate_url in _upgrade_pinimg_resolution(base_url):
            try:
                resp = requests.get(candidate_url, headers=HEADERS, timeout=12)
                if resp.status_code != 200 or not resp.content:
                    continue
                img_info = inspect_image_bytes(resp.content)
                if img_info["width"] < 320 or img_info["height"] < 320:
                    continue
                if img_info["md5"] in seen_md5s:
                    break
                if img_info.get("dhash") and any(
                    dhash_distance(img_info["dhash"], prev_dh) <= 8 for prev_dh in seen_dhashes
                ):
                    break
                seen_md5s.add(img_info["md5"])
                if img_info.get("dhash"):
                    seen_dhashes.append(img_info["dhash"])

                short_uid = uuid.uuid4().hex[:8]
                slug_part = slugify_theme(info.get("label") or "pin", max_len=24)
                filename = f"pin_{slug_part}_{short_uid}.{img_info['ext']}"
                final_path = REFERENCES_DIR / filename
                tmp_path = REFERENCES_DIR / f".{filename}.tmp"

                with open(tmp_path, "wb") as f:
                    f.write(resp.content)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, final_path)

                ref_record = db.add_reference(
                    source_type="pinterest",
                    source_ref=cand.get("source_ref") or candidate_url,
                    title=cand.get("title") or info["label"],
                    file_path=str(final_path),
                    filename=filename,
                    mime_type=img_info["mime_type"],
                    width=img_info["width"],
                    height=img_info["height"],
                    file_size=img_info["file_size"],
                    md5=img_info["md5"],
                    dhash=img_info["dhash"],
                    usage_rights="inspiration_reference_only",
                    metadata={
                        "input_kind": info["kind"],
                        "query_or_url": query_or_url,
                        "origin_image_url": candidate_url,
                        "api_authorized": bool(token),
                        "discovery_via": discovery_via,
                    },
                )
                saved_references.append(ref_record)
                break
            except Exception:
                continue

    return {
        "input_info": info,
        "api_token_configured": bool(token),
        "discovery_via": discovery_via,
        "auth_required": auth_required,
        "auth_message": auth_message,
        "count": len(saved_references),
        "references": saved_references,
    }


def auto_discover_and_curate_references(
    query_or_url: str,
    *,
    theme: str = "",
    category: str = "",
    limit: int = 6,
    curate: bool = True,
    curator_engine: Optional[str] = None,
    reuse_local_pool: bool = False,
    include_related: bool = True,
    ai_cdp_port: Optional[int] = None,
    ai_cdp_ports: Optional[List[int]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
    should_abort: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """
    Full automated zero-API reference pipeline:
    1. Optional local curated pool reuse (`0 network call`).
    2. Dedicated Pinterest Chrome CDP (`:9226`) JSON-intercept harvest (with legacy rollback fallback).
    3. Temp-dir download + mechanical filter (size, aspect ratio, MD5 + dHash dedupe vs DB, sharpness).
    4. 1-call Contact-Sheet AI Curator (Muse CDP default -> Vision API / mechanical fallback).
    5. Atomic commit of ONLY winning references into `data/references/` & SQLite; temp junk deleted.
    """
    def _log(msg: str) -> None:
        if log_fn:
            log_fn(msg)

    raw_query = str(query_or_url or theme or "").strip()
    info = detect_pinterest_input_kind(raw_query)
    query_norm = " ".join(
        (info.get("keyword") or info.get("board_path") or info.get("pin_id") or raw_query).split()
    )
    eff_limit = max(1, int(limit or 6))
    settings = db.get_settings(include_secrets=True)
    token = str(settings.get("pinterest_access_token") or "").strip()
    cdp_enabled = bool(settings.get("pinterest_cdp_enabled", True))
    cdp_port = int(settings.get("pinterest_cdp_port") or PINTEREST_CDP_PORT)
    eff_curator = str(
        curator_engine or settings.get("pinterest_auto_curate_engine") or "muse_cdp"
    ).strip().lower()
    if not curate:
        eff_curator = "mechanical_only"

    reused_refs: List[Dict[str, Any]] = []
    if reuse_local_pool and info["kind"] == "keyword":
        reused_refs = _find_matching_local_curated_refs(query_norm, eff_limit)
        if reused_refs:
            _log(f"Reused {len(reused_refs)} curated local reference(s) for '{query_norm}'.")

    still_needed = max(0, eff_limit - len(reused_refs))
    if still_needed <= 0:
        return {
            "input_info": info,
            "count": len(reused_refs),
            "references": reused_refs,
            "reused_count": len(reused_refs),
            "harvested_count": 0,
            "mechanical_kept": 0,
            "curated_via": "local_pool",
            "discovery_via": "local_pool",
            "auth_required": False,
            "auth_message": "",
        }

    # Collect existing DB hashes to avoid importing duplicate re-pins across runs
    existing_md5s: Set[str] = {str(r.get("md5") or "") for r in reused_refs if r.get("md5")}
    existing_dhashes: List[str] = [str(r.get("dhash") or "") for r in reused_refs if r.get("dhash")]
    try:
        for ref_row in db.list_references(source_type="pinterest", limit=2000):
            if ref_row.get("md5"):
                existing_md5s.add(str(ref_row["md5"]))
            if ref_row.get("dhash"):
                existing_dhashes.append(str(ref_row["dhash"]))
    except Exception:
        pass

    seen_urls: Set[str] = set()
    seen_stems: Set[str] = set()
    ran_queries: Set[str] = set()
    discovery_via = "legacy"
    auth_required = False
    auth_message = ""
    saved_new: List[Dict[str, Any]] = []
    total_harvested = 0
    total_mech_kept = 0
    curated_via_list: List[str] = []
    reserved_stems: Set[str] = set()

    try:
        for wave_idx in range(3):
            remaining = eff_limit - len(reused_refs) - len(saved_new)
            if remaining <= 0 or auth_required or (should_abort and should_abort()):
                break
            if wave_idx >= 1 and info["kind"] != "keyword":
                break

            wave_queries_all = expand_discovery_queries(
                raw_query,
                target_count=(remaining if wave_idx == 0 else max(remaining, 12)),
                wave=wave_idx,
            )
            wave_queries = [q for q in wave_queries_all if q.lower() not in ran_queries]
            if not wave_queries:
                break
            for q_seen in wave_queries:
                ran_queries.add(q_seen.lower())

            if wave_idx >= 1:
                _log(
                    f"Auto-Ref top-up wave #{wave_idx}: still need {remaining} more unique clean ref(s) — expanding search..."
                )

            desired_raw = max(24, int(remaining * 4))
            per_query_scrolls = min(35, max(4, desired_raw // 10))
            wave_raw_candidates: List[Dict[str, Any]] = []

            def _add_raw(c: Dict[str, Any]) -> bool:
                u = str(c.get("image_url") or "")
                if not u or u in seen_urls:
                    return False
                stem = Path(u.split("?")[0]).stem.lower()
                if stem in seen_stems:
                    return False
                seen_urls.add(u)
                seen_stems.add(stem)
                wave_raw_candidates.append(c)
                return True

            with acquire_pinterest_session(
                owner_label=f"'{query_norm}' (w{wave_idx})",
                cooldown_sec=(4.0 if wave_idx == 0 else 2.5),
                should_abort=should_abort,
                log_fn=_log,
            ) as acquired:
                if not acquired:
                    if wave_idx == 0 and not saved_new:
                        return {
                            "input_info": info,
                            "count": len(reused_refs),
                            "references": reused_refs,
                            "reused_count": len(reused_refs),
                            "harvested_count": 0,
                            "mechanical_kept": 0,
                            "curated_via": "aborted",
                            "discovery_via": "pinterest_cdp",
                            "auth_required": False,
                            "auth_message": "",
                        }
                    break

                with _IN_FLIGHT_LOCK:
                    seen_stems.update(_IN_FLIGHT_PIN_STEMS)

                for q_item in wave_queries:
                    if should_abort and should_abort():
                        break
                    q_info = detect_pinterest_input_kind(q_item)
                    if cdp_enabled:
                        cdp_res = harvest_pinterest_via_cdp_isolated(
                            target_url=q_info["url"],
                            input_kind=q_info["kind"],
                            label=q_info["label"],
                            desired_candidates=desired_raw,
                            port=cdp_port,
                            include_related=include_related,
                            max_scrolls=per_query_scrolls,
                            log_fn=_log,
                            should_abort=should_abort,
                        )
                        if cdp_res.get("auth_required"):
                            auth_required = True
                            auth_message = str(cdp_res.get("auth_message") or "")
                            break
                        c_list = list(cdp_res.get("candidates") or [])
                        if c_list:
                            discovery_via = "pinterest_cdp"
                            for c in c_list:
                                _add_raw(c)
                        elif cdp_res.get("error"):
                            _log(f"Pinterest CDP note: {cdp_res['error']} — trying fallback discovery.")

                    if len(wave_raw_candidates) < desired_raw and token:
                        api_cands = _discover_via_official_api(q_info, token, limit=remaining * 2)
                        for c in api_cands:
                            if _add_raw(c) and discovery_via == "legacy":
                                discovery_via = "pinterest_api_v5"

                    if len(wave_raw_candidates) < remaining * 2 and not auth_required:
                        fb_cands = _discover_via_browser_and_http(q_info, limit=desired_raw)
                        for c in fb_cands:
                            if _add_raw(c) and discovery_via == "legacy":
                                discovery_via = "legacy_headless"

                    if len(wave_raw_candidates) >= desired_raw:
                        break

                with _IN_FLIGHT_LOCK:
                    for c in wave_raw_candidates:
                        u = str(c.get("image_url") or "")
                        if u:
                            st = Path(u.split("?")[0]).stem.lower()
                            if st and st not in _IN_FLIGHT_PIN_STEMS:
                                _IN_FLIGHT_PIN_STEMS.add(st)
                                reserved_stems.add(st)

            total_harvested += len(wave_raw_candidates)
            if auth_required and not wave_raw_candidates and not saved_new:
                return {
                    "input_info": info,
                    "count": len(reused_refs),
                    "references": reused_refs,
                    "reused_count": len(reused_refs),
                    "harvested_count": 0,
                    "mechanical_kept": 0,
                    "curated_via": "none",
                    "discovery_via": "pinterest_cdp",
                    "auth_required": True,
                    "auth_message": auth_message,
                }
            if not wave_raw_candidates:
                if wave_idx >= 1:
                    break
                continue

            wave_saved: List[Dict[str, Any]] = []
            with tempfile.TemporaryDirectory(prefix="_studio_autocurate_") as tmp_str:
                tmp_dir = Path(tmp_str)
                kept = download_and_filter_candidates(
                    wave_raw_candidates,
                    tmp_dir,
                    max_keep=max(int(remaining * 2.5), 18 if wave_idx >= 1 else 24),
                    min_side=500,
                    min_ratio=0.45,
                    max_ratio=2.2,
                    dhash_threshold=8,
                    existing_md5s=existing_md5s,
                    existing_dhashes=existing_dhashes,
                    headers=HEADERS,
                    log_fn=_log,
                )
                total_mech_kept += len(kept)
                if kept:
                    winners, wave_curated_via = curate_candidates_via_vision(
                        kept,
                        theme=(theme or query_norm),
                        category=category,
                        pick_count=remaining,
                        engine=eff_curator,
                        settings=settings,
                        ai_cdp_port=ai_cdp_port,
                        ai_cdp_ports=ai_cdp_ports,
                        tmp_dir=tmp_dir,
                        should_abort=should_abort,
                        log_fn=_log,
                    )
                    if wave_curated_via and wave_curated_via != "none":
                        curated_via_list.append(wave_curated_via)
                    wave_saved = commit_curated_candidates_to_db(
                        winners,
                        query_or_url=raw_query,
                        input_kind=info["kind"],
                        query_norm=query_norm,
                        discovery_via=discovery_via,
                        curator_engine=wave_curated_via,
                        api_authorized=bool(token),
                    )
                    for sr in wave_saved:
                        if sr.get("md5"):
                            existing_md5s.add(str(sr["md5"]))
                        if sr.get("dhash"):
                            existing_dhashes.append(str(sr["dhash"]))
                    saved_new.extend(wave_saved)
                    _log(
                        f"Auto-Curate wave #{wave_idx} committed {len(wave_saved)} winning ref(s) "
                        f"(total {len(reused_refs) + len(saved_new)}/{eff_limit}) via {wave_curated_via}."
                    )
            if wave_idx >= 1 and len(wave_saved) == 0:
                break
    finally:
        if reserved_stems:
            with _IN_FLIGHT_LOCK:
                _IN_FLIGHT_PIN_STEMS.difference_update(reserved_stems)

    curated_via = (
        curated_via_list[0]
        if len(set(curated_via_list)) == 1
        else ("+".join(dict.fromkeys(curated_via_list)) if curated_via_list else "none")
    )
    all_refs = reused_refs + saved_new
    return {
        "input_info": info,
        "count": len(all_refs),
        "references": all_refs,
        "reused_count": len(reused_refs),
        "harvested_count": total_harvested,
        "mechanical_kept": total_mech_kept,
        "curated_via": curated_via,
        "discovery_via": discovery_via,
        "auth_required": auth_required,
        "auth_message": auth_message,
    }
