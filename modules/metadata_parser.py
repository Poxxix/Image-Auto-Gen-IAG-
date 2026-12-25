"""
Pure stateless metadata prompt builder & response parser.

Kept intentionally free of database imports (`database.db_manager`) so isolated
child worker processes (`cdp_worker`) never open or initialize `studio.db`.
"""
import json
import re
import unicodedata
from typing import Any, Dict, List, Optional

from config import (
    DEFAULT_CAPTION_PROMPT,
    format_picassy_keyword,
    format_picassy_keyword_prose,
    format_picassy_sentence_case,
)


def _slugify_plain(text: str, max_len: int = 42) -> str:
    if not text:
        return "image-set"
    cleaned = text.replace("đ", "d").replace("Đ", "d")
    normalized = unicodedata.normalize("NFD", cleaned)
    ascii_str = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_str.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return (slug[:max_len].strip("-")) or "image-set"


_EDITORIAL_COPY_ANGLES: List[str] = [
    "Focus on tactile material, medium, or fabric/surface texture; open description with a concrete visual noun phrase.",
    "Focus on real-world styling, wearability, or placement inspiration; open description with an inviting action verb.",
    "Focus on color harmony, pigment richness, and tonal contrast; open with the interplay of shades.",
    "Focus on silhouette geometry, linework flow, or cut proportions; keep phrasing crisp and observational.",
    "Focus on surrounding setting, surface backdrop, and natural mood; anchor the reader in the physical space.",
    "Focus on close-up craftsmanship, edge precision, and subtle detail; highlight fine artisanal finish.",
    "Focus on clean negative space, framing balance, and uncluttered visual calm.",
    "Focus on everyday versatility, seasonal mood, or effortless personal expression.",
    "Focus on camera perspective, viewing scale, and focal clarity without technical jargon.",
    "Focus on organic movement, drape, curvature, or rhythmic arrangement across the frame.",
    "Focus on natural daylight, shadow roll-off, and gentle highlight warmth.",
    "Focus on complementary accents, companion elements, and cohesive visual styling.",
]


def _sanitize_seo_caption_instruction(raw_instr: str) -> str:
    """
    Replaces legacy caption prompts requesting `6-10 Hashtags` or `2-3 sentence` hooks
    with clean Search-Intent Picassy copy guidance so SEO prompts never contradict themselves.
    """
    s = " ".join(str(raw_instr or "").split()).strip()
    if not s:
        return (
            "Write natural, search-intent Picassy SEO metadata grounded in the exact visual scene "
            "using long-tail discovery keywords that real searchers type."
        )
    low = s.lower()
    if "6-10" in low or "hashtags" in low or "2-3 sentence" in low or "social hook" in low:
        return (
            "Write natural, search-intent Picassy SEO metadata grounded in the visible subject, "
            "materials, colors, and style using realistic discovery keywords (no hashtags)."
        )
    return s


def _parse_ai_tags_field(raw_val: Any) -> List[str]:
    if isinstance(raw_val, list):
        items = [str(x or "") for x in raw_val]
    elif isinstance(raw_val, str) and raw_val.strip():
        s = raw_val.strip()
        if s.startswith("[") and s.endswith("]"):
            s = s[1:-1]
        items = [p for p in re.split(r"[,;\n]+", s) if p.strip()]
    else:
        return []

    out: List[str] = []
    for raw_item in items:
        s = re.sub(r"^\s*(?:[-*•]+|\d+[.)])\s*", "", raw_item)
        s = s.strip().strip("[]").strip().strip('"').strip("'").strip()
        s = " ".join(s.split()).strip()
        if s:
            out.append(s)
    return out


def build_metadata_prompt(
    theme: str,
    prompt_final: str,
    metadata_language: str = "English",
    index_num: int = 1,
    caption_prompt: str = "",
    primary_tag: str = "",
    category: str = "",
    available_categories: Optional[List[str]] = None,
    include_visual_context: bool = True,
    recent_examples: Optional[List[Dict[str, str]]] = None,
    vision_in_thread: bool = False,
    tag_candidates: Optional[List[str]] = None,
    vision_tag_vocab: Optional[Dict[str, Any]] = None,
) -> str:
    keyword = format_picassy_keyword(primary_tag or theme) or (primary_tag or theme).strip()
    kw_prose = format_picassy_keyword_prose(keyword) or keyword.lower()
    custom_instruction = _sanitize_seo_caption_instruction(caption_prompt or DEFAULT_CAPTION_PROMPT)
    context_note = f" Visual context: {prompt_final}." if (include_visual_context and prompt_final) else ""
    cat_line = ""
    if not category and available_categories:
        cats_joined = ", ".join(available_categories)
        cat_line = f'  "category": "Pick exact 1 item from: {cats_joined}",\n'

    clean_candidates = [" ".join(str(c or "").split()).strip() for c in (tag_candidates or []) if str(c or "").strip()]
    tag_rule = ""
    tag_json_line = ""
    if isinstance(vision_tag_vocab, dict) and (
        vision_tag_vocab.get("domain_tags") or vision_tag_vocab.get("soft_tags")
    ):
        slots_needed = max(2, min(6, int(vision_tag_vocab.get("slots_needed") or 4)))
        already_pinned = [
            " ".join(str(x or "").split()).strip()
            for x in (vision_tag_vocab.get("already_pinned") or [])
            if str(x or "").strip()
        ]
        dom_tags = [
            " ".join(str(x or "").split()).strip()
            for x in (vision_tag_vocab.get("domain_tags") or [])
            if str(x or "").strip()
        ]
        soft_tags = [
            " ".join(str(x or "").split()).strip()
            for x in (vision_tag_vocab.get("soft_tags") or [])
            if str(x or "").strip()
        ]
        pinned_note = (
            f" Already auto-included (do NOT repeat in \"tags\"): [{', '.join(already_pinned)}]."
            if already_pinned
            else ""
        )
        if dom_tags and soft_tags:
            dom_pick_min = max(1, slots_needed - 2)
            dom_pick_max = max(1, slots_needed - 1)
            tag_rule = (
                f'\n4. "tags": Visually inspect the generated image above and pick exact {slots_needed} tags '
                f'(prefer {dom_pick_min}-{dom_pick_max} from GROUP A + 1-2 from GROUP B) STRICTLY verbatim '
                f'(exact spelling/casing, including any variant/typo listed) that match actual visible colors, '
                f'shape, style, motif, and mood. NEVER invent, alter, translate, or repeat already-included tags.'
                f'{pinned_note} '
                f"GROUP A (SUBJECT TAGS): [{', '.join(dom_tags)}]. "
                f"GROUP B (VISUAL/COLOR/MOOD TAGS): [{', '.join(soft_tags)}]."
            )
        else:
            only_tags = dom_tags or soft_tags
            tag_rule = (
                f'\n4. "tags": Visually inspect the generated image above and pick exact {slots_needed} tags '
                f'STRICTLY verbatim (exact spelling/casing, including any variant/typo listed) from this allowed list '
                f'that match what is actually visible in the image. NEVER invent, alter, translate, or repeat '
                f'already-included tags.{pinned_note} '
                f"Allowed CSV tags: [{', '.join(only_tags)}]."
            )
        tag_json_line = ',\n  "tags": ["ExactTag1", "ExactTag2", "ExactTag3"]'
    elif clean_candidates:
        cand_list_str = ", ".join(clean_candidates[:120])
        tag_rule = (
            f'\n4. "tags": Pick 3 to 5 of the MOST visually accurate tags for THIS image STRICTLY verbatim from this exact allowed CSV list (do NOT invent or alter words): [{cand_list_str}].'
        )
        tag_json_line = ',\n  "tags": ["Tag1", "Tag2", "Tag3"]'

    angle_directive = _EDITORIAL_COPY_ANGLES[(max(1, int(index_num)) - 1) % len(_EDITORIAL_COPY_ANGLES)]

    vision_directive = (
        "VISION CHECK (CRITICAL): Look directly at the generated image — "
        "base EVERY detail (exact dominant colors, subject shape/species/subtype, finish/material texture, "
        "mood, lighting, and setting) strictly on what is actually visible in the image, not text guesswork.\n"
        if vision_in_thread
        else ""
    )

    anti_repeat_block = ""
    if recent_examples:
        seen_lines: List[str] = []
        for ex in recent_examples[-8:]:
            ex_t = str(ex.get("title") or "").strip()
            ex_d = " ".join(str(ex.get("description") or "").split()[:6]).strip()
            ex_a = " ".join(str(ex.get("alt_text") or "").split()[:6]).strip()
            if ex_t or ex_d:
                seen_lines.append(f'- Title: "{ex_t}" | Desc start: "{ex_d}..." | Alt start: "{ex_a}..."')
        if seen_lines:
            anti_repeat_block = (
                "\nANTI-REPETITION MEMORY (already used in earlier shots of this CSV — DO NOT reuse these title tails, opening words, or sentence skeletons):\n"
                + "\n".join(seen_lines)
                + "\n"
            )

    cat_low_seo = (category or "").strip().lower()
    is_wp_seo = cat_low_seo == "wallpaper" or "wallpaper" in f"{keyword} {theme}".lower()
    if is_wp_seo:
        lsi_guidance = "2-3 natural wallpaper/lockscreen modifiers describing the visible subject, colors, and mood (vary wording across shots)"
    else:
        lsi_guidance = (
            "2-3 concrete visual search modifiers derived strictly from what is actually visible in THIS photo "
            "(specific garments, materials, colors, setting, or lighting) — vary wording on every shot and NEVER repeat "
            "generic stock phrases like 'editorial styling', 'tailored menswear', 'outfit inspiration', 'vertical background', or 'phone lockscreen'"
        )

    return (
        f"Write fresh, search-intent human SEO image metadata in {metadata_language} for item #{index_num}. "
        f'Core primary keyword: "{keyword}" (write as "{kw_prose}" inside sentences). '
        f"Editorial angle for this specific shot (#{index_num}): {angle_directive} "
        f"{custom_instruction}{context_note}\n"
        f"{vision_directive}"
        f"{anti_repeat_block}"
        "STRICT PICASSY SEARCH-INTENT SCHEMA RULES (write like a human curator for Pinterest & Google Images; NEVER keyword-stuff):\n"
        f'1. "title": MAX 60 characters total. MUST start directly with exact Title-Case keyword "{keyword}", followed by concrete search-intent long-tail modifiers seen on the image (e.g. "Silver DB5 Night Lockscreen", "Short Milky Squoval Gel Idea", "Pressed Wildflower Cotton Paper"). STRICTLY BANNED empty filler tails: "in Balanced Natural Daylight", "Featuring Clean Proportions", "in Everyday Candid Framing", "Framed with Breathing Space", "with Refined Line and Form", "for Effortless Appeal".\n'
        f'2. "description": MAX 160 characters total, complete finished grammar (NEVER end mid-clause). Sentence case ONLY (capitalize ONLY the first letter of each sentence — do NOT Title-Case "{kw_prose}" mid-sentence). Blend "{kw_prose}" with {lsi_guidance}. Vary where "{kw_prose}" appears. ZERO hashtags (#).\n'
        f'3. "alt_text": STRICTLY 100 to 125 characters (count carefully!). Sentence case ONLY. Concrete literal visual description for screen readers & Google Images describing visible colors, subject, texture, and lighting while naturally containing "{kw_prose}", with a different opening from description. ZERO hashtags.{tag_rule}\n'
        "Reply with a single valid JSON object ONLY:\n"
        "{\n"
        f'  "title": "{keyword} ...",\n'
        f'  "description": "Sentence-case complete SEO sentence naturally containing {kw_prose} and search modifiers (<=160 chars, no #).",\n'
        f"{cat_line}"
        f'  "alt_text": "Sentence-case 100-125 character literal visual description naturally containing {kw_prose}."{tag_json_line}\n'
        "}"
    )


def build_batch_metadata_prompt(
    *,
    theme: str,
    primary_tag: str,
    category: str = "",
    metadata_language: str = "English",
    caption_prompt: str = "",
    items: List[Dict[str, Any]],
    item_tag_candidates: Optional[Dict[int, List[str]]] = None,
) -> str:
    keyword = format_picassy_keyword(primary_tag or theme) or (primary_tag or theme).strip()
    kw_prose = format_picassy_keyword_prose(keyword) or keyword.lower()
    custom_instruction = _sanitize_seo_caption_instruction(caption_prompt or DEFAULT_CAPTION_PROMPT)

    has_tag_cands = bool(item_tag_candidates)
    shot_lines: List[str] = []
    for pos, it in enumerate(items):
        gid = it.get("id")
        idx = int(it.get("index_num") or (pos + 1))
        angle_hint = _EDITORIAL_COPY_ANGLES[(idx - 1) % len(_EDITORIAL_COPY_ANGLES)]
        p_short = " ".join(str(it.get("prompt_final") or "").split())[:260]
        cands = (item_tag_candidates or {}).get(int(gid)) if gid is not None else None
        cand_note = f" | Allowed CSV tags: [{', '.join(cands[:16])}]" if cands else ""
        shot_lines.append(
            f'- id={gid} (shot #{idx}): {p_short} | Copy angle: {angle_hint}{cand_note}'
        )

    tag_rule_line = (
        '\n4. "tags": Pick 3 to 5 accurate tags STRICTLY verbatim from that item\'s Allowed CSV tags list (never invent new words).'
        if has_tag_cands
        else ""
    )
    schema_line = (
        '[{"id": 1, "title": "...", "description": "...", "alt_text": "...", "tags": ["Tag1", "Tag2", "Tag3"]}]'
        if has_tag_cands
        else '[{"id": 1, "title": "...", "description": "...", "alt_text": "..."}]'
    )

    is_wp_batch = (category or "").strip().lower() == "wallpaper" or "wallpaper" in f"{keyword} {theme}".lower()
    batch_wp_guard = (
        ""
        if is_wp_batch
        else " NEVER use 'vertical background' or 'phone lockscreen' for non-wallpaper images."
    )

    return (
        f"You are writing a diverse, non-repetitive Picassy Search-Intent SEO CSV batch in {metadata_language} for {len(items)} distinct images.\n"
        f'Primary keyword: "{keyword}" (inside sentences write lowercase "{kw_prose}").\n'
        f'Category: "{category or "Visual Art"}". Guidance: {custom_instruction}\n\n'
        "CRITICAL DIVERSITY & SEARCH-INTENT REQUIREMENTS:\n"
        "- Every item MUST use a DIFFERENT sentence structure, DIFFERENT opening 3 words, DIFFERENT main verb, and a DIFFERENT specific search-intent title tail (actual object, color, finish, mood, or setting details).\n"
        "- STRICTLY BANNED filler title tails & stock templates: 'in Balanced Natural Daylight', 'Featuring Clean Proportions', 'in Everyday Candid Framing', 'Framed with Breathing Space', 'with Refined Line and Form', 'showcased through', 'Explore ... framed in', 'Thoughtfully composed'.\n"
        f'- Blend "{kw_prose}" with 2-3 natural long-tail LSI search keywords in description and vary the position of "{kw_prose}" across items so the CSV reads like curated human copywriting.{batch_wp_guard}\n\n'
        "STRICT PICASSY CHARACTER & CASE RULES FOR EVERY ITEM:\n"
        f'1. "title": <= 60 chars. MUST start with exact Title-Case "{keyword}" + unique search-intent visual modifier.\n'
        f'2. "description": <= 160 chars, complete finished sentence(s). Sentence case ONLY (only first letter of sentence capitalized). Naturally includes "{kw_prose}". Zero hashtags.\n'
        f'3. "alt_text": STRICTLY 100 to 125 chars inclusive. Sentence case ONLY. Literal screen-reader visual description including "{kw_prose}", phrased differently from description. Zero hashtags.{tag_rule_line}\n\n'
        "ITEMS TO WRITE:\n"
        + "\n".join(shot_lines)
        + "\n\nReply ONLY with a valid JSON array of objects, preserving each exact `id`:\n"
        + schema_line
    )


def parse_batch_metadata_json(text: str) -> Dict[int, Dict[str, Any]]:
    if not text or not text.strip():
        return {}
    cleaned = text.strip()
    candidates: List[str] = []
    fenced = re.findall(r"```(?:json)?\s*(\[.*?\])\s*```", cleaned, flags=re.DOTALL)
    candidates.extend(fenced)
    first_arr = cleaned.find("[")
    last_arr = cleaned.rfind("]")
    if first_arr != -1 and last_arr > first_arr:
        candidates.append(cleaned[first_arr : last_arr + 1])

    out: Dict[int, Dict[str, str]] = {}
    for cand in reversed(candidates):
        try:
            arr = json.loads(cand)
            if isinstance(arr, dict) and isinstance(arr.get("items"), list):
                arr = arr["items"]
            if not isinstance(arr, list):
                continue
            for row in arr:
                if not isinstance(row, dict):
                    continue
                try:
                    rid = int(row.get("id"))
                except Exception:
                    continue
                t = str(row.get("title") or "").strip()
                d = _strip_hashtags(str(row.get("description") or "").strip())
                a = _strip_hashtags(str(row.get("alt_text") or row.get("alt") or "").strip())
                if t and d:
                    row_out: Dict[str, Any] = {
                        "title": t[:160],
                        "caption": t[:160],
                        "description": d[:600],
                        "alt_text": a[:220],
                        "hashtags": "",
                    }
                    ai_tags = _parse_ai_tags_field(row.get("tags"))
                    if ai_tags:
                        row_out["ai_tags"] = ai_tags
                    out[rid] = row_out
            if out:
                return out
        except Exception:
            continue
    return out


def build_picassy_repair_prompt(
    *,
    primary_tag: str,
    metadata_language: str,
    title: str,
    description: str,
    alt_text: str,
    issues: List[str],
) -> str:
    clean_pt = format_picassy_keyword(primary_tag) or primary_tag.strip()
    prose_pt = format_picassy_keyword_prose(clean_pt) or clean_pt.lower()
    return (
        f"Fix the metadata JSON below strictly in {metadata_language} while keeping natural human grammar and zero keyword stuffing.\n"
        f'Primary keyword: "{clean_pt}" (in sentences write as "{prose_pt}")\n'
        f"Current draft:\n"
        f'- title ({len(title)} chars): "{title}"\n'
        f'- description ({len(description)} chars): "{description}"\n'
        f'- alt_text ({len(alt_text)} chars): "{alt_text}"\n'
        f"Issues to fix: {'; '.join(issues)}\n"
        "Rules:\n"
        f'- title: <= 60 chars, MUST start with exact "{clean_pt}" (Title Case, no hyphens/underscores).\n'
        f'- description: <= 160 chars, Sentence case ONLY (only first letter of sentence capitalized), complete sentence containing "{prose_pt}", no hashtags.\n'
        f'- alt_text: STRICTLY 100 to 125 characters inclusive, Sentence case ONLY (only first letter of sentence capitalized), natural visual narrative containing "{prose_pt}", no hashtags.\n'
        "Reply ONLY with valid JSON containing keys title, description, alt_text."
    )


def _strip_hashtags(text: str) -> str:
    cleaned = re.sub(r"(?:^|\s)#[^\s#]+", " ", text or "")
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned


def _trim_grammatical_phrase(text: str, max_len: int, keep_terminal_punct: bool = False) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    if len(s) <= max_len:
        if keep_terminal_punct and s and s[-1] not in ".!?":
            if len(s) + 1 <= max_len:
                return s + "."
        return s

    target = max_len - (1 if keep_terminal_punct else 0)
    cut = s[:target].rstrip()
    # Try last complete sentence first
    last_sent = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if last_sent >= max(35, int(target * 0.55)):
        res = cut[: last_sent + 1].strip()
        return res

    # Fallback: trim to last space / clause separator
    sp = cut.rfind(" ")
    if sp > 12:
        cut = cut[:sp].rstrip(" ,;:-")
    dangling = {
        "with", "and", "or", "in", "on", "at", "by", "for", "of", "to", "from",
        "the", "a", "an", "that", "which", "featuring", "showing", "while", "into",
        "against", "under", "across", "warm", "soft", "clean", "dark", "subtle", "completely",
        "và", "với", "của", "trong", "trên", "cho", "tại", "từ", "những", "các",
    }
    words = cut.split()
    while len(words) > 2 and words[-1].lower().strip(",;:-") in dangling:
        words.pop()
    res = " ".join(words).rstrip(" ,;:-")
    if keep_terminal_punct and res and res[-1] not in ".!?":
        res = f"{res}."
    return res[:max_len].strip()


def _ensure_keyword_casing(text: str, keyword: str) -> str:
    if not keyword:
        return text
    pattern = re.compile(re.escape(keyword), re.IGNORECASE)
    if pattern.search(text):
        return pattern.sub(lambda _: keyword, text, count=1)
    return text


def validate_picassy_metadata(
    meta: Dict[str, Any],
    primary_tag: str,
) -> List[str]:
    kw = format_picassy_keyword(primary_tag) or (primary_tag or "").strip()
    title = (meta.get("title") or "").strip()
    desc = (meta.get("description") or "").strip()
    alt = (meta.get("alt_text") or "").strip()
    issues: List[str] = []

    if not title or len(title) > 60:
        issues.append(f"title must be 1..60 chars (got {len(title)})")
    if kw and not title.lower().startswith(kw.lower()):
        issues.append(f'title must start with exact "{kw}"')

    if not desc or len(desc) > 160:
        issues.append(f"description must be 1..160 chars (got {len(desc)})")
    if kw and kw.lower() not in desc.lower():
        issues.append(f'description must include exact "{kw}"')
    if "#" in desc:
        issues.append("description must not contain hashtags")

    if len(alt) < 100 or len(alt) > 125:
        issues.append(f"alt_text must be strictly 100..125 chars (got {len(alt)})")
    if kw and kw.lower() not in alt.lower():
        issues.append(f'alt_text must include exact "{kw}"')
    if "#" in alt:
        issues.append("alt_text must not contain hashtags")
    return issues


def fit_picassy_metadata(
    raw_meta: Dict[str, Any],
    *,
    primary_tag: str,
    theme: str = "",
    metadata_language: str = "English",
    visual_hints: Optional[Dict[str, str]] = None,
    category: str = "",
    available_categories: Optional[List[str]] = None,
) -> Dict[str, str]:
    """
    Guarantees Picassy SEO schema compliance cleanly without mid-word truncation or hashtag stuffing:
    - title <= 60 chars, starts with exact `primary_tag`
    - description <= 160 chars, natural complete sentence(s) containing `primary_tag`
    - alt_text strictly 100..125 chars, truthful visual sentence containing `primary_tag`
    """
    raw_kw_source = (primary_tag or theme or "Artwork").strip()
    kw = format_picassy_keyword(raw_kw_source) or "Artwork"
    kw_prose = format_picassy_keyword_prose(raw_kw_source) or kw.lower()
    lang_low = (metadata_language or "English").strip().lower()
    is_vi = lang_low in ("vietnamese", "tiếng việt", "vi")
    hints = visual_hints or {}

    def _scrub_slug_variants(s: str, replacement: str) -> str:
        out_s = s
        for cand_raw in {raw_kw_source, (theme or "").strip()}:
            if cand_raw and ("-" in cand_raw or "_" in cand_raw) and cand_raw.lower() != replacement.lower():
                out_s = re.sub(re.escape(cand_raw), replacement, out_s, flags=re.IGNORECASE)
        return out_s

    # 1. Title (<= 60 chars, MUST start with exact Title-Cased `kw` without hyphens/underscores)
    raw_title = _scrub_slug_variants(_strip_hashtags(str(raw_meta.get("title") or "")).strip(' "\''), kw)
    raw_title = _ensure_keyword_casing(raw_title, kw)
    if not raw_title or not raw_title.lower().startswith(kw.lower()):
        tail = re.sub(re.escape(kw), "", raw_title, flags=re.IGNORECASE).strip(" :-–—|.,")
        if tail and len(f"{kw} {tail}") <= 60:
            raw_title = f"{kw} {tail}"
        elif tail:
            raw_title = f"{kw}: {tail}"
        else:
            default_tail = "với ánh sáng tinh tế" if is_vi else "in Soft Natural Light"
            raw_title = f"{kw} {default_tail}"
    if len(kw) >= 60:
        title = kw[:60].rstrip()
    else:
        title = _trim_grammatical_phrase(raw_title, 60, keep_terminal_punct=False)
        if not title.lower().startswith(kw.lower()):
            title = kw[:60]

    # 2. Description (<= 160 chars, Sentence case ONLY, natural sentence(s) containing keyword, zero hashtags)
    raw_desc = _scrub_slug_variants(_strip_hashtags(str(raw_meta.get("description") or "")).strip(' "\''), kw_prose)
    if not raw_desc:
        angle_h = hints.get("camera_angle") or ("góc nhìn tự nhiên" if is_vi else "balanced framing")
        light_h = hints.get("lighting") or ("ánh sáng hài hòa" if is_vi else "soft natural light")
        raw_desc = (
            f"Hình ảnh {kw_prose} được thể hiện tự nhiên với {angle_h.lower()} và {light_h.lower()}."
            if is_vi
            else f"A captivating {kw_prose} composition shaped with {angle_h.lower()} and {light_h.lower()}."
        )
    elif kw_prose.lower() not in raw_desc.lower():
        prefix_lead = f"Khám phá {kw_prose}: " if is_vi else f"Featuring {kw_prose}, "
        raw_desc = f"{prefix_lead}{raw_desc}"
    desc = _trim_grammatical_phrase(raw_desc, 160, keep_terminal_punct=True)
    if kw_prose.lower() not in desc.lower():
        desc = _trim_grammatical_phrase(
            f"{kw_prose} portrayed with refined visual balance and authentic atmosphere.",
            160,
            keep_terminal_punct=True,
        )
    desc = format_picassy_sentence_case(desc)

    # 3. Alt text (STRICTLY 100..125 chars, Sentence case ONLY, natural narrative describing real image)
    raw_alt = _scrub_slug_variants(_strip_hashtags(str(raw_meta.get("alt_text") or "")).strip(' "\''), kw_prose)
    if not raw_alt:
        angle_h = hints.get("camera_angle") or ("góc nhìn cân đối" if is_vi else "clear balanced framing")
        light_h = hints.get("lighting") or ("ánh sáng tự nhiên ấm áp" if is_vi else "soft natural light")
        atmos_h = hints.get("atmosphere") or ("bối cảnh hài hòa giàu chi tiết" if is_vi else "a calm, detailed setting")
        raw_alt = (
            f"Bức ảnh ghi lại {kw_prose} ở {angle_h.lower()}, nổi bật dưới {light_h.lower()} giữa {atmos_h.lower()}."
            if is_vi
            else f"View of {kw_prose} captured with {angle_h.lower()}, illuminated by {light_h.lower()} in {atmos_h.lower()}."
        )
    elif kw_prose.lower() not in raw_alt.lower():
        raw_alt = (
            f"Hình ảnh {kw_prose}: {raw_alt}"
            if is_vi
            else f"{kw_prose} shown as {raw_alt}"
        )

    alt = _trim_grammatical_phrase(raw_alt, 125, keep_terminal_punct=True)

    # If alt_text < 100 chars, naturally enrich with descriptive visual phrasing until 100..125
    vi_clauses = [
        "với đường nét sắc sảo và màu sắc hài hòa",
        "mang lại cảm giác chân thực, giàu chiều sâu",
        "cân đối nhẹ nhàng trong từng chi tiết ánh sáng",
        "tạo nên khung hình tự nhiên và rõ nét",
    ]
    en_clauses = [
        "with crisp visual texture and balanced natural tones",
        "highlighting gentle shadows and clear foreground detail",
        "composed harmoniously in natural daylight and calm depth",
        "offering a clear view of texture, form, and mood",
    ]
    clauses = vi_clauses if is_vi else en_clauses
    for clause in clauses:
        if 100 <= len(alt) <= 125:
            break
        if len(alt) >= 100:
            break
        base_no_dot = alt.rstrip(".!? ")
        candidate = f"{base_no_dot}, {clause}."
        if len(candidate) <= 125:
            alt = candidate
        else:
            # Find shorter clause or gentle trim inside 100..125
            fitted = _trim_grammatical_phrase(candidate, 125, keep_terminal_punct=True)
            if len(fitted) >= 100:
                alt = fitted
                break
            else:
                alt = candidate[:125]
                alt = _trim_grammatical_phrase(alt, 125, keep_terminal_punct=True)

    if len(alt) < 100:
        pad_phrase = "trong ánh sáng dịu nhẹ" if is_vi else "under soft natural light"
        base_no_dot = alt.rstrip(".!? ")
        cand = f"{base_no_dot} {pad_phrase}."
        alt = cand if len(cand) <= 125 else _trim_grammatical_phrase(cand, 125, keep_terminal_punct=True)

    alt = format_picassy_sentence_case(alt)

    # Exact category validation
    resolved_cat = (category or "").strip()
    if not resolved_cat and available_categories:
        ai_cat = str(raw_meta.get("category") or "").strip()
        for c in available_categories:
            if c.lower() == ai_cat.lower():
                resolved_cat = c
                break

    out: Dict[str, str] = {
        "primary_tag": kw,
        "title": title,
        "caption": title,
        "description": desc,
        "alt_text": alt,
        "hashtags": "",
    }
    if resolved_cat:
        out["category"] = resolved_cat
    return out


def _normalize_hashtags(raw_tags: Any, theme: str) -> str:
    if isinstance(raw_tags, list):
        tokens = [str(t).strip() for t in raw_tags if str(t).strip()]
    else:
        tokens = re.split(r"[\s,]+", str(raw_tags or "").strip())
    cleaned: List[str] = []
    for tok in tokens:
        if not tok:
            continue
        tag = tok if tok.startswith("#") else f"#{tok}"
        tag = re.sub(r"[^#\w\u00C0-\u024F\u1E00-\u1EFF]", "", tag)
        if len(tag) > 2 and tag.lower() not in [c.lower() for c in cleaned]:
            cleaned.append(tag)
    if not cleaned:
        return _build_theme_hashtags(theme)
    return " ".join(cleaned[:12])


def _build_theme_hashtags(theme: str, extra_words: Optional[List[str]] = None) -> str:
    words = [
        w.lower()
        for w in re.findall(r"[a-zA-Z0-9\u00C0-\u024F\u1E00-\u1EFF]+", theme or "")
        if len(w) >= 3
    ]
    slug_compact = _slugify_plain(theme, max_len=28).replace("-", "")
    tags: List[str] = []
    if slug_compact and slug_compact != "imageset":
        tags.append(f"#{slug_compact}")
        tags.append(f"#{slug_compact}inspo")
    for w in words[:3]:
        clean_w = _slugify_plain(w, max_len=18).replace("-", "")
        if clean_w and f"#{clean_w}" not in tags:
            tags.append(f"#{clean_w}aesthetic")
    if extra_words:
        for ew in extra_words:
            cw = _slugify_plain(ew, max_len=18).replace("-", "")
            if cw and len(cw) >= 3 and f"#{cw}" not in tags:
                tags.append(f"#{cw}")
    for fallback in ("#pinterestinspired", "#aestheticinspo", "#visualmoodboard", "#editorialstyle", "#dailyinspo"):
        if fallback not in tags:
            tags.append(fallback)
    return " ".join(tags[:8])


def parse_metadata_json(
    text: str,
    theme: str = "",
    allow_freeform: bool = False,
) -> Optional[Dict[str, Any]]:
    if not text or not text.strip():
        return None
    cleaned = text.strip()
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    first_b = cleaned.find("{")
    last_b = cleaned.rfind("}")
    if first_b != -1 and last_b > first_b:
        blocks.append(cleaned[first_b : last_b + 1])

    for cand in reversed(blocks):
        try:
            try:
                parsed = json.loads(cand)
            except Exception:
                cand_repaired = re.sub(r",\s*([}\]])", r"\1", cand)
                parsed = json.loads(cand_repaired)
            if not isinstance(parsed, dict):
                continue
            title = str(parsed.get("title") or parsed.get("pin_title") or "").strip()
            caption = str(parsed.get("caption") or parsed.get("hook") or "").strip()
            desc = str(parsed.get("description") or parsed.get("pin_description") or "").strip()
            alt_text = str(parsed.get("alt_text") or parsed.get("alt") or parsed.get("altText") or "").strip()
            cat = str(parsed.get("category") or "").strip()
            hashtags = _normalize_hashtags(parsed.get("hashtags") or parsed.get("tags") or "", theme)
            if not caption and title:
                caption = title
            if (
                title
                and desc
                and "concise evocative title" not in title.lower()
                and "catchy aesthetic pinterest" not in title.lower()
            ):
                clean_desc = _strip_hashtags(desc) or desc
                out_parsed: Dict[str, Any] = {
                    "title": title[:160],
                    "caption": caption[:240],
                    "description": clean_desc[:600],
                    "alt_text": _strip_hashtags(alt_text)[:200],
                    "hashtags": hashtags,
                }
                ai_tags = _parse_ai_tags_field(
                    parsed.get("tags") or parsed.get("csv_tags") or parsed.get("selected_tags")
                )
                if ai_tags:
                    out_parsed["ai_tags"] = ai_tags
                if cat:
                    out_parsed["category"] = cat
                return out_parsed
        except Exception:
            continue

    # Fallback 1: parse labeled lines (Title: ... / Description: ... / Alt text: ... / Tags: ...)
    title_m = re.search(r"(?:^|\n)\s*(?:\*\*|#)?\s*(?:pin\s+)?title\s*(?:\*\*)?\s*:\s*(.+)", cleaned, re.IGNORECASE)
    cap_m = re.search(r"(?:^|\n)\s*(?:\*\*|#)?\s*caption\s*(?:\*\*)?\s*:\s*(.+)", cleaned, re.IGNORECASE)
    desc_m = re.search(r"(?:^|\n)\s*(?:\*\*|#)?\s*description\s*(?:\*\*)?\s*:\s*(.+?)(?=\n\s*(?:\*\*|#)?\s*(?:alt[\s_-]*text|hashtags|tags)|$)", cleaned, re.IGNORECASE | re.DOTALL)
    alt_m = re.search(r"(?:^|\n)\s*(?:\*\*|#)?\s*alt[\s_-]*text\s*(?:\*\*)?\s*:\s*(.+?)(?=\n\s*(?:\*\*|#)?\s*(?:hashtags|tags|category)|$)", cleaned, re.IGNORECASE | re.DOTALL)
    tags_m = re.search(r"(?:^|\n)\s*(?:\*\*|#)?\s*(?:hashtags|tags)\s*(?:\*\*)?\s*:\s*(.+)", cleaned, re.IGNORECASE)

    if allow_freeform and title_m and desc_m:
        t_val = title_m.group(1).strip().strip('"').strip("*")
        c_val = (cap_m.group(1).strip().strip('"').strip("*") if cap_m else t_val)
        d_val = _strip_hashtags(" ".join(desc_m.group(1).strip().split()))
        a_val = _strip_hashtags(" ".join(alt_m.group(1).strip().split())) if alt_m else ""
        h_val = _normalize_hashtags(tags_m.group(1) if tags_m else "", theme)
        ai_tags_fallback = _parse_ai_tags_field(tags_m.group(1)) if tags_m else []
        if t_val and d_val:
            out_fb: Dict[str, Any] = {
                "title": t_val[:160],
                "caption": c_val[:240],
                "description": d_val[:600],
                "alt_text": a_val[:200],
                "hashtags": h_val,
            }
            if ai_tags_fallback:
                out_fb["ai_tags"] = ai_tags_fallback
            return out_fb

    # Fallback 2: Freeform prose response when streaming has finished
    if allow_freeform and len(cleaned) >= 30 and "{" not in cleaned:
        lines = [
            ln.strip().strip("*").strip("#").strip()
            for ln in cleaned.splitlines()
            if ln.strip() and not ln.strip().startswith("```")
        ]
        if lines:
            found_tags = re.findall(r"#[\w\u00C0-\u024F\u1E00-\u1EFF]+", cleaned)
            h_val = _normalize_hashtags(found_tags, theme)
            non_tag_lines = [
                _strip_hashtags(ln)
                for ln in lines
            ]
            non_tag_lines = [ln for ln in non_tag_lines if len(ln) >= 4]
            if non_tag_lines:
                t_val = non_tag_lines[0][:140]
                c_val = (non_tag_lines[1] if len(non_tag_lines) > 1 else t_val)[:220]
                d_val = " ".join(non_tag_lines[1:] if len(non_tag_lines) > 1 else non_tag_lines)
                return {
                    "title": t_val,
                    "caption": c_val,
                    "description": d_val[:600],
                    "alt_text": "",
                    "hashtags": h_val,
                }
    return None
