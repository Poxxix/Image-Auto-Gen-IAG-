"""
100% Verbatim Sheet27 Subject-Locked, Domain-Gated CSV Tag Mapper.

Design Principles:
1. 100% Verbatim CSV Fidelity: Loads EVERY non-empty tag from `data/tag_taxonomy.csv`
   (`finalized_mapping_2 - Sheet27.csv`) without deleting typos (`Lily Flower Tatoo`),
   repeated-word entries (`Flower wallpaper wallpaper`), or near-variants (`Spider Man`
   alongside `Spider-Man`), and never alters spelling or capitalization.
2. Strict Whitelist `soft_universal`: Only genuine non-subject facets (colors, pure moods,
   broad seasons/settings) are `soft_universal`; all other specific subjects stay locked
   inside concrete Hard Subject Domains (`nail`, `living_room`, `tattoo`, `fashion`,
   `car_vehicle`, `art_drawing`, `flower`, `nature_landscape`, `animal`,
   `anime_popculture`, `other_hard`).
3. Precision Guards: Word-sense disambiguation (`Space`, `Sports`, `Cool`, `*_background`),
   `Wallpaper` Format Gate, Flower Species Sub-Gate, and A1/A2 co-selection so both
   `Primary Tag`, fixed `subject_tags`, parent entities, and same-subject variants map accurately.

Intentionally kept free of `database.db_manager` imports so worker processes can import safely.
"""
import csv
from io import StringIO
import math
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from config import (
    DEFAULT_SETTINGS,
    TAG_TAXONOMY_CSV_PATH,
    format_picassy_keyword,
)

TAG_DOMAIN_OPTIONS: List[Dict[str, str]] = [
    {"id": "auto", "label": "Auto (Category & Tag)"},
    {"id": "nail", "label": "Nail / Manicure"},
    {"id": "living_room", "label": "Living Room / Interior"},
    {"id": "tattoo", "label": "Tattoo / Ink"},
    {"id": "fashion", "label": "Fashion / Apparel"},
    {"id": "portrait_model", "label": "Portrait / Model / Poses"},
    {"id": "car_vehicle", "label": "Car / Vehicle"},
    {"id": "art_drawing", "label": "Art / Painting / Drawing"},
    {"id": "flower", "label": "Flower / Botanical"},
    {"id": "nature_landscape", "label": "Nature / Grass / Landscape"},
    {"id": "animal", "label": "Animal / Wildlife"},
    {"id": "anime_popculture", "label": "Anime / Games / Pop"},
    {"id": "other_hard", "label": "Other Specific Subject"},
    {"id": "soft_universal", "label": "Soft / Non-Subject Only"},
]
VALID_TAG_DOMAINS: Set[str] = {opt["id"] for opt in TAG_DOMAIN_OPTIONS}

_CACHE_LOCK = threading.RLock()
_TAXONOMY_CACHE: Dict[str, Any] = {
    "path": "",
    "mtime": -1.0,
    "size": -1,
    "data": None,
}

# System/meta rows preserved in verbatim CSV + autocomplete, excluded only from automatic scoring
_SYSTEM_META_EXACT_LOWER: Set[str] = {
    "ai generated noise",
    "website source noise",
    "gemini generated image",
    "alpha coders",
    "alpha coders wallpapers",
}

# Typo lookup used ONLY internally for matching/grouping, NEVER modifies emitted CSV string!
_MATCH_TYPO_MAP: Dict[str, str] = {
    "tatoo": "tattoo",
    "tattos": "tattoo",
    "millitary": "military",
    "racoon": "raccoon",
    "superlegs": "superleggera",
    "watercolour": "watercolor",
    "watercolours": "watercolor",
}

_PROTECTED_S_WORDS: Set[str] = {
    "glass", "grass", "dress", "moss", "boss", "bus", "gas", "canvas", "brass", "pass",
    "cross", "loss", "focus", "lens", "series", "christmas", "jesus", "lotus", "cactus",
    "cosmos", "iris", "hibiscus", "cypress", "woods", "pants", "jeans", "shorts",
    "sunglasses", "eyeglasses", "sparkles", "lyrics", "graphics", "physics", "acoustics",
    "nails", "tattoos", "tattos", "flowers", "roses", "tulips", "lilies", "daisies", "cats",
    "dogs", "wolves", "animals", "cars", "outfits", "skirts", "dresses", "paintings", "drawings",
}

_PURE_COLOR_TAGS: Set[str] = {
    "black", "white", "red", "blue", "pink", "green", "purple", "yellow", "brown",
    "pastel", "neon", "dark",
}

# Strict Whitelist: ONLY these non-subject facets belong to `soft_universal`
_SOFT_UNIVERSAL_WHITELIST: Set[str] = {
    # Pure Colors & Shades
    "black", "white", "red", "blue", "pink", "green", "purple", "yellow", "brown",
    "pastel", "neon", "dark",
    # Mood, Style, Format Vibes
    "aesthetic", "dark aesthetic", "dark fantasy", "vintage", "retro", "gothic",
    "coquette", "kawaii", "cute", "cool", "dreamy", "epic", "fantasy", "sci-fi",
    "trippy", "badass", "funny", "scary", "spiritual", "patriotic", "3d", "4k",
    "animated", "animation", "cartoon", "plush", "camo", "camouflage",
    # Safe Broad Environments, Motifs, Seasons & Backdrops
    "art", "fashion", "architecture", "architectural photography", "interior design",
    "pattern", "luxury pattern", "nature", "botanical", "floral", "landscape",
    "scenery", "ocean", "deep sea", "city", "clouds", "stars", "fire", "waterfall",
    "space", "cosmic", "sports", "spring", "summer", "christmas",
    "black background", "white background", "blue background", "pink background",
    "purple background", "transparent background",
}

_WALLPAPER_FORMAT_TOKENS: Set[str] = {
    "wallpaper", "wallpapers", "screensaver", "desktop", "laptop", "ipad", "pc", "480x800",
}

_FORMAT_FILLER_TOKENS: Set[str] = {
    "wallpaper", "wallpapers", "background", "backgrounds", "design", "designs",
    "idea", "ideas", "inspo", "trend", "trends", "image", "images", "picture",
    "pictures", "photo", "iphone", "phone", "desktop", "laptop", "ipad", "pc",
    "4k", "theme", "inspiration", "simple", "cute", "cool", "awesome", "best",
    "beautiful", "attractive", "aesthetic", "style", "for", "with", "in", "on", "of",
}

_DOMAIN_ROOT_TOKENS: Dict[str, Set[str]] = {
    "nail": {"nail", "nails", "manicure", "pedicure", "art"},
    "living_room": {"living", "lounge", "sitting", "family", "drawing", "room", "rooms", "interior", "decor", "decorating", "space"},
    "tattoo": {"tattoo", "tattoos", "tatuaje", "tatuagem", "ink", "flash"},
    "fashion": {"dress", "dresses", "skirt", "skirts", "outfit", "outfits", "clothing", "apparel", "fashion"},
    "portrait_model": {
        "model", "models", "modeling", "modelling", "portrait", "portraits",
        "photography", "photoshoot", "photoshoots", "pose", "poses", "posing",
        "headshot", "headshots", "supermodel", "supermodels", "editorial", "lookbook",
        "photo", "photos", "pic", "pics", "picture", "pictures", "image", "images",
        "female", "male", "woman", "women", "man", "men", "guy", "guys", "girl", "boy",
    },
    "car_vehicle": {"car", "cars", "vehicle", "automobile"},
    "art_drawing": {
        "art", "painting", "paintings", "drawing", "drawings", "clip",
        "pixel", "vector", "chalk", "crayon", "sketch", "sketches",
        "sketching", "sketchbook", "watercolor", "aquarelle", "pastel",
        "ink", "engraving", "digital",
    },
    "flower": {"flower", "flowers", "floral", "botanical"},
    "nature_landscape": {"nature", "landscape", "scenery", "grass"},
    "animal": {"animal", "animals", "wildlife"},
    "anime_popculture": {"anime", "manga"},
}

_FLOWER_SPECIES_LEMMAS: Set[str] = {
    "rose", "tulip", "daisy", "lily", "sakura", "cherry", "lavender", "lotus",
    "sunflower", "hibiscus", "orchid", "hydrangea", "poppy", "carnation", "clover",
}

# Domain Regexes (checked in strict priority order after `_SOFT_UNIVERSAL_WHITELIST`)
_RE_DOM_NAIL = re.compile(r"\b(?:nails?|manicures?|pedicures?)\b", re.IGNORECASE)
_RE_DOM_LIVING_ROOM = re.compile(
    r"\b(?:living\s+rooms?|lounge\s+rooms?|sitting\s+rooms?|family\s+rooms?|"
    r"drawing\s+rooms?|interior\s+decoration|interior\s+wallcovering|farmhouse\s+style|"
    r"small\s+apt\s+living)\b",
    re.IGNORECASE,
)
_RE_DOM_TATTOO = re.compile(
    r"\b(?:tattoos?|tatoos?|tattos?|tatuajes?|tatuagem|hennas?)\b|\bamerican\s+traditional\s+flash\b",
    re.IGNORECASE,
)
_RE_DOM_FASHION = re.compile(
    r"\b(?:dresses|dress|skirts?|pants|hoodies?|jackets?|coats?|t[- ]?shirts?|tshirts?|"
    r"shirts?|sweatshirts?|sweaters?|cardigans?|blouses?|outfits?|clothing|apparel|"
    r"streetwear|abaya|adidas|abercrombie|high\s+tops)\b|\bbabydoll\s+top\b",
    re.IGNORECASE,
)
_RE_DOM_CAR = re.compile(
    r"\b(?:cars?|coupes?|sedans?|trucks?|bmws?|audi|r8|porsche|bugatti|camaro|corvette|"
    r"mustang|lamborghini|ford|chevy|chevrolet|benz|aston\s+martin|jdm|supercars?|"
    r"hypercars?|muscle\s+cars?|sports\s+cars?|racing\s+cars?|drift(?:ing)?|automobiles?|"
    r"vehicles?|motorsport|electric\s+vehicle|ev\s+truck|m3|m4|m5|zl1)\b|\bc5\s+corvette\b",
    re.IGNORECASE,
)
_RE_DOM_ART = re.compile(
    r"\b(?:paintings?|drawings?|pencils?|watercolou?rs?|water\s+paint(?:ing|ings)?|"
    r"aquarelle|acrylic|charcoal|oil\s+paint(?:ing)?|oil\s+drawing|oil\s+clip|"
    r"oil\s+abstract|color\s+chart|canvas|pixel\s+art|vector\s+art|"
    r"chalk(?:\s+pastel)?\s+art|chalk\s+art|crayon\s+(?:box\s+)?(?:clip\s+|melting\s+)?art|"
    r"sketch(?:es|ing|book)?|pastel\s+(?:oil\s+)?art|soft\s+pastel\s+art|"
    r"alcohol\s+(?:and\s+)?ink|engraving\s+art|digital\s+art|clip\s+art)\b",
    re.IGNORECASE,
)
_RE_DOM_PORTRAIT_MODEL = re.compile(
    r"\b(?:models?|modeling|modelling|supermodels?|portraits?|headshots?|photoshoots?|"
    r"poses?|posing|ulzzang|lookbook|catwalk|runway|boudoir|gravure)\b",
    re.IGNORECASE,
)
_RE_PM_MALE = re.compile(r"\b(?:male|man|men|mens|guy|guys|boy)\b", re.IGNORECASE)
_RE_PM_FEMALE_STRICT = re.compile(
    r"\b(?:female|woman|women|girl|girls|ladies|bikinis?|lingerie|boudoir|maternity|gravure)\b",
    re.IGNORECASE,
)
_RE_PM_FEMALE = re.compile(
    r"\b(?:female|woman|women|girl|girls|ladies|bikinis?|lingerie|boudoir|maternity|gravure|curvy|plus\s+size)\b",
    re.IGNORECASE,
)
_RE_PM_SENSITIVE = re.compile(
    r"\b(?:bikini|swimsuit|swimwear|bathing\s+suit|lingerie|underwear|undergarments|boudoir|gravure)\b",
    re.IGNORECASE,
)
_RE_PM_MULTI = re.compile(r"\b(?:couple|duo|family)\b", re.IGNORECASE)
_RE_PM_HEADSHOT = re.compile(r"\b(?:headshots?|corporate|business\s+professional|actor)\b", re.IGNORECASE)
_RE_PM_REVIEW_HOLD = re.compile(
    r"\b(?:teen|teens|teenage|tweens?|10\s*year|10year|nn)\b"
    r"|\byoung\b.*\b(?:bikini|swimsuit|lingerie|underwear)\b"
    r"|\bdti\b|dress\s+to\s+impress|\bgta\s*5\b|\biron\s+man\b|\bwow\s+female\s+troll\b"
    r"|\bsquirrel\s+girl\b|\bpillar\s+men\b|\bmagical\s+girl\b|\bpower\s+girl\b"
    r"|\bartstation\b|\bbody\s+bases\b|\bsketch\b|\bpose\s+reference\s+idle\b"
    r"|\bchanel\s+supermodel\s+tote\b|\bcharlotte\s+tilbury\b|\breproductive\s+system\b"
    r"|\bfashion\s+design\s+kit\b|\bsmart\s+home\s+devices\b"
    r"|america's\s+(?:next\s+)?top\s+model|\btop\s+model\s+cycle\b|\bseason\s+[0-9]+\b"
    r"|\bsheena\b|\belyse\b|\bjade\b|\bkylie\s+jenner\b|\bkathy\s+ireland\b"
    r"|\bshemar\s+moore\b|\bmissy\s+peregrym\b|\bali\s+lee\b|\banastasia\b|\byuma\b"
    r"|let's\s+make\s+a\s+deal|\bjc\s+penney\b|\bflickr\b|\babercrombie\b"
    r"|\bboutinela\b|\bcalvin\s+klein\b",
    re.IGNORECASE,
)
_RE_DOM_ANIME = re.compile(
    r"\b(?:anime|manga|demon\s+slayer|kimetsu|attack\s+on\s+titan|naruto|one\s+piece|"
    r"one[- ]punch\s+man|gojo|sukuna|sasuke|tatsumaki|cyberpunk|spider[- ]man|batman|"
    r"marvel|star\s+wars|mortal\s+kombat|dark\s+souls|minecraft|clash\s+royale|"
    r"gorilla\s+tag|club\s+penguin|poppy\s+playtime|armored\s+core|devil\s+may\s+cry|"
    r"assassin(?:'s)?\s+creed|godzilla|kaiju|drake|g[- ]dragon|bigbang|21\s+savage|"
    r"k[- ]?pop|vampire\s+diaries|buffy|family\s+guy|peter\s+griffin|disney|mermaid|"
    r"yu[- ]?gi[- ]?oh|cat\s+noir|miraculous|samurai\s+jack|afro\s+samurai|courage|"
    r"alice\s+in\s+wonderland|jack\s+skellington|the\s+crow|the\s+dark\s+knight|"
    r"arkham\s+knight|cobra\s+kai|dante|death\s+knight|dark\s+knight|dark\s+samurai|"
    r"demon\s+hunter|demon\s+hunters|elf\s+on\s+the\s+shelf|millennium\s+falcon|"
    r"catnap|surf(?:'s)?\s+up|samurai|viking|mecha|gucci|assassin|pete\s+crow[- ]armstrong|"
    r"dr\.?\s+seuss|nfl|nhl|mlb|cubs|falcons|patriots|sabres|ac\s+milan|gaming|"
    r"vr\s+game|rpg|superhero|tv\s+series|movie|rapper|hip[- ]hop|music|sakurajima|"
    r"mega\s+knight|phantom\s+liberty|chucky|nightmare\s+before\s+christmas|"
    r"damon\s+salvatore|care\s+bears?|bunny\s+girl\s+senpai|dogtown|owl\s+house)\b|"
    r"^(?:dc|knight(?:\s+wallpaper)?|spartan(?:\s+wallpaper)?|warrior(?:\s+wallpaper)?)$",
    re.IGNORECASE,
)
_RE_DOM_FLOWER = re.compile(
    r"\b(?:flowers?|floral|roses?|tulips?|dais(?:y|ies)|lil(?:y|ies)|sakura|"
    r"cherry\s+blossoms?|lavender|lotus|sunflowers?|hibiscus|orchids?|hydrangeas?|"
    r"wildflowers?|carnation|clover|lycoris\s+radiata)\b",
    re.IGNORECASE,
)
_RE_DOM_NATURE = re.compile(
    r"\b(?:grass|meadow|trees?|greenery|waterfall|forest|mountain|arctic|abyss|cloudland)\b",
    re.IGNORECASE,
)
_RE_DOM_ANIMAL = re.compile(
    r"\b(?:wol(?:f|ves)|cats?|kittens?|dogs?|pupp(?:y|ies)|dragons?|lions?|tigers?|"
    r"sharks?|bears?|butterfl(?:y|ies)|eagles?|hawks?|ravens?|crows?|owls?|birds?|"
    r"leopards?|cheetahs?|panthers?|jaguars?|deer|bucks?|elks?|moose|fox|frogs?|"
    r"ducks?|ducklings?|elephants?|giraffes?|gorillas?|horses?|cows?|bison|buffalo|"
    r"bunn(?:y|ies)|rabbits?|raccoons?|racoon|pandas?|penguins?|peacocks?|bees?|"
    r"bumblebee|marlin|zebra|spiders?|scorpions?|fish|orcas?|whales?|jellyfish|"
    r"axolotl|alligators?|crocodiles?|capybara|chihuahua|corgi|bulldog|chickens?|"
    r"dinosaurs?|t[- ]?rex|tyrannosaurus|werewol(?:f|ves)|phoenix|animals?|wildlife|"
    r"pets|marine\s+life|insect|reptile|amphibian|arachnid|big\s+cat|farm\s+animal|"
    r"mythical\s+bird|sea\s+animals|skulls?|skeleton|grim\s+reaper|reaper|vampires?|calavera)\b",
    re.IGNORECASE,
)

_NEGATION_CLAUSE_RE = re.compile(
    r"\b(?:no|zero|without|never|free\s+of|avoid|avoiding|excluding)\b[^.;!\n]*",
    re.IGNORECASE,
)
_HYPHEN_MODIFIER_RE = re.compile(
    r"\b[a-z0-9]+-(?:like|up|down|in|out|on|off|style|toned|colored|lit|based|free|proof|washed|slick)\b",
    re.IGNORECASE,
)
_FALSE_SPACE_RE = re.compile(
    r"\b(?:negative|breathing|lockscreen|small|empty|white|open|living|upper|clean|calm|extra|generous)\s+space\b",
    re.IGNORECASE,
)
_FALSE_COOL_RE = re.compile(
    r"\bcool\s+(?:light|daylight|mist|tones?|white|blue|gr[ae]y|shadows?|morning|air|palette|hues?|ambient|fluorescent|color|temperature)\b",
    re.IGNORECASE,
)
_HAS_COSMIC_SPACE_RE = re.compile(
    r"\b(?:galaxy|nebula|cosmos|planet|astronaut|outer\s+space|deep\s+space|starfield|astronomy|spaceship|black\s+hole)\b",
    re.IGNORECASE,
)
_HAS_REAL_SPORT_RE = re.compile(
    r"\b(?:football|baseball|hockey|basketball|soccer|nfl|nhl|mlb|stadium|jersey|athlete|cubs|falcons|patriots|sabres|ac\s+milan)\b",
    re.IGNORECASE,
)
_EXPLICIT_BACKDROP_RE = re.compile(
    r"\b(?:plain|solid|pure|clean|isolated\s+on|on\s+a?)\s+(?:white|black|blue|pink|purple|transparent)\s+background\b|\btransparent\s+background\b",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)


def _strip_edge_artifacts(raw: Any) -> str:
    """Preserves exact CSV spelling/case while trimming stray newline/whitespace/BOM bytes."""
    s = str(raw or "").replace("\r", "").replace("\n", "")
    s = s.replace("\ufeff", "").replace("\u00a0", " ")
    # Note: Keep original internal characters & spacing intact except collapsing tabs
    return re.sub(r"\s+", " ", s.replace("\u200b", "").replace("â€‹", "")).strip()


def _scrub_for_scoring(text: str, *, scrub_false_senses: bool = False) -> str:
    s = str(text or "")
    if not s:
        return ""
    s = _NEGATION_CLAUSE_RE.sub(" ", s)
    s = _HYPHEN_MODIFIER_RE.sub(" ", s)
    if scrub_false_senses:
        s = _FALSE_SPACE_RE.sub(" ", s)
        s = _FALSE_COOL_RE.sub(" ", s)
    return s


def _lemma(word: str, *, apply_typo_map: bool = True) -> str:
    w = word.lower().strip()
    if apply_typo_map and w in _MATCH_TYPO_MAP:
        w = _MATCH_TYPO_MAP[w]
    if len(w) <= 3 or w in _PROTECTED_S_WORDS:
        if apply_typo_map and w in ("tattos", "tatoos", "tattoos"):
            return "tattoo"
        if w == "nails":
            return "nail"
        if w == "flowers":
            return "flower"
        if w == "roses":
            return "rose"
        if w == "tulips":
            return "tulip"
        if w == "lilies":
            return "lily"
        if w == "daisies":
            return "daisy"
        if w == "cats":
            return "cat"
        if w == "dogs":
            return "dog"
        if w == "wolves":
            return "wolf"
        if w == "animals":
            return "animal"
        if w == "cars":
            return "car"
        if w == "outfits":
            return "outfit"
        if w == "skirts":
            return "skirt"
        if w == "dresses":
            return "dress"
        if w == "paintings":
            return "painting"
        if w == "drawings":
            return "drawing"
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("ves") and len(w) > 4:
        if w == "wolves":
            return "wolf"
        if w == "leaves":
            return "leaf"
        if w == "knives":
            return "knife"
        return w[:-3] + "f"
    if w.endswith(("ches", "shes", "sses", "xes", "zes")) and len(w) > 4:
        return w[:-2]
    if w.endswith("s") and not w.endswith(("ss", "us", "is", "as", "os")):
        return w[:-1]
    return w


def _tokenize_raw(text: str) -> List[str]:
    return [m.group(0).lower() for m in _WORD_RE.finditer(str(text or ""))]


def _tokenize_lemma(text: str, *, apply_typo_map: bool = True) -> List[str]:
    return [_lemma(t, apply_typo_map=apply_typo_map) for t in _tokenize_raw(text)]


def _expand_domain_aliases(raw_text: str) -> List[str]:
    """
    Expands niche brand/style vocabulary into Sheet27 canonical bridge tokens
    WITHOUT fabricating unrelated season aliases (no sunlight -> summer!).
    """
    low = str(raw_text or "").lower()
    extra: List[str] = []
    if re.search(
        r"\b(?:jdm|skyline|gt-?r|supra|rx-?7|nsx|silvia|s2000|corvette|camaro|audi|r8|"
        r"porsche|ferrari|lamborghini|mustang|civic|miata|evo|supercar|hypercar|roadster|"
        r"sedan|coupe|motorsport|automotive|chevrolet|bmw|toyota|honda|nissan|mazda|subaru|mercedes)\b",
        low,
    ):
        extra.extend(["car", "cars", "coupe", "automotive"])
    if re.search(r"\b(?:living\s+room|lounge|sitting\s+room|sofa|couch|interior)\b", low):
        extra.extend(["living", "room"])
    if re.search(r"\b(?:manicure|acrylic|almond|coffin|stiletto|squoval|french\s+tip|gel\s+nails?)\b", low):
        extra.extend(["nail", "nails"])
    if re.search(r"\b(?:coastal|seaside|shoreline|tidal|surf)\b", low):
        extra.extend(["ocean", "coastal"])
    if re.search(r"\b(?:woodland|forest|alpine|meadow|countryside)\b", low):
        extra.extend(["nature", "landscape"])
    return [_lemma(t) for t in extra]


def classify_tag_domain(raw_tag: str, *, model_group: str = "") -> str:
    """
    Classifies any Sheet27 / merged taxonomy tag into:
    - `soft_universal` (ONLY if explicitly in `_SOFT_UNIVERSAL_WHITELIST`)
    - One of 11 concrete Subject Domains (`nail`, `living_room`, `tattoo`, `fashion`,
      `portrait_model`, `car_vehicle`, `art_drawing`, `flower`, `nature_landscape`,
      `animal`, `anime_popculture`)
    - `other_hard` (any remaining subject-specific entry so it NEVER leaks into unrelated jobs)
    """
    tag = _strip_edge_artifacts(raw_tag)
    if not tag:
        return "other_hard"
    low = tag.lower()
    if low in _SOFT_UNIVERSAL_WHITELIST:
        return "soft_universal"

    if _RE_DOM_NAIL.search(low):
        return "nail"
    if _RE_DOM_LIVING_ROOM.search(low):
        return "living_room"
    if _RE_DOM_ART.search(low):
        return "art_drawing"
    if str(model_group or "").strip() or _RE_DOM_PORTRAIT_MODEL.search(low):
        return "portrait_model"
    if _RE_DOM_TATTOO.search(low):
        return "tattoo"
    if _RE_DOM_FASHION.search(low):
        return "fashion"
    if _RE_DOM_CAR.search(low):
        return "car_vehicle"
    if _RE_DOM_ANIME.search(low):
        return "anime_popculture"
    if _RE_DOM_FLOWER.search(low):
        return "flower"
    if _RE_DOM_NATURE.search(low):
        return "nature_landscape"
    if _RE_DOM_ANIMAL.search(low):
        return "animal"
    return "other_hard"


def detect_job_tag_domain(job: Dict[str, Any]) -> str:
    """
    Determines the authoritative Subject Domain for a job:
    1. Respects explicit `job["tag_domain"]` when set (not `auto`/`""`).
    2. Smart auto-routing for Category `Fashions`: routes portrait/model/pose/headshot
       jobs into `portrait_model` while keeping pure garment/outfit jobs in `fashion`.
    3. Keeps broad visual categories like `Luxury Pattern` or `Architectural Photography` in
       `soft_universal` unless a concrete subject (nail, car, painting, dress, flower, etc.) exists.
    """
    explicit = str(job.get("tag_domain") or "").strip().lower()
    if explicit and explicit != "auto" and explicit in VALID_TAG_DOMAINS:
        return explicit

    cat_low = str(job.get("category") or "").strip().lower()
    pt_theme = " ".join(
        str(x or "")
        for x in (
            job.get("primary_tag"),
            job.get("theme"),
            " ".join(job.get("subject_tags") or []),
        )
    ).strip()

    if cat_low == "nail":
        return "nail"
    if cat_low == "tattoos":
        return "tattoo"
    if cat_low == "models":
        return "portrait_model"
    if cat_low == "fashions":
        pt_low_check = pt_theme.lower()
        if _RE_DOM_PORTRAIT_MODEL.search(pt_low_check) and not _RE_DOM_ART.search(pt_low_check):
            return "portrait_model"
        return "fashion"
    if cat_low == "anime":
        return "anime_popculture"

    pt_low = str(job.get("primary_tag") or job.get("theme") or "").strip().lower()
    if pt_low in _SOFT_UNIVERSAL_WHITELIST:
        return "soft_universal"

    inferred = classify_tag_domain(pt_theme)
    if inferred != "other_hard":
        return inferred

    if cat_low == "art" and _RE_DOM_ART.search(pt_theme.lower()):
        return "art_drawing"
    return "other_hard" if pt_theme else "soft_universal"


def is_noise_csv_tag(raw_tag: str) -> bool:
    """
    In 100% Verbatim Sheet27 Mode, ONLY completely empty strings are skipped;
    all typos, `"A ..."`, `"The ..."`, and near-variants from Sheet27 are preserved verbatim.
    """
    return not bool(_strip_edge_artifacts(raw_tag))


def _infer_pm_gender(tag_low: str, csv_gender: str = "") -> str:
    g = str(csv_gender or "").strip().lower()
    if g in ("male", "female", "unspecified"):
        return g
    has_m = bool(_RE_PM_MALE.search(tag_low))
    has_f_strict = bool(_RE_PM_FEMALE_STRICT.search(tag_low))
    has_f = bool(_RE_PM_FEMALE.search(tag_low))
    if has_m and not has_f_strict:
        return "male"
    if has_f and not has_m:
        return "female"
    return "unspecified"


def _extract_portrait_context(pt_theme_low: str, all_text_low: str) -> Dict[str, Any]:
    if _RE_PM_MULTI.search(pt_theme_low):
        pm_gender = "multi"
    else:
        pt_m = bool(_RE_PM_MALE.search(pt_theme_low))
        pt_f = bool(_RE_PM_FEMALE.search(pt_theme_low))
        if pt_m and not pt_f:
            pm_gender = "male"
        elif pt_f and not pt_m:
            pm_gender = "female"
        elif not pt_m and not pt_f:
            all_m = bool(_RE_PM_MALE.search(all_text_low))
            all_f = bool(_RE_PM_FEMALE.search(all_text_low))
            if all_m and not all_f:
                pm_gender = "male"
            elif all_f and not all_m:
                pm_gender = "female"
            else:
                pm_gender = "any"
        else:
            pm_gender = "any"

    return {
        "pm_gender": pm_gender,
        "pm_allow_sensitive": bool(
            _RE_PM_SENSITIVE.search(pt_theme_low) or _RE_PM_SENSITIVE.search(all_text_low)
        ),
        "pm_allow_multi": bool(
            _RE_PM_MULTI.search(pt_theme_low) or _RE_PM_MULTI.search(all_text_low)
        ),
        "pm_is_headshot": bool(_RE_PM_HEADSHOT.search(pt_theme_low)),
    }


def _parse_csv_rows(raw_text: str) -> Tuple[int, List[Tuple[str, int, str, str, str]]]:
    """
    Loads 100% verbatim CSV rows, preserving every tag string as authored in the source CSV.
    Supports optional `model_group`, `gender`, and `auto_map_policy` columns (backward-compatible
    with single-column `tag_name` CSVs).
    """
    cleaned_rows: List[Tuple[str, int, str, str, str]] = []
    seen_exact: Set[str] = set()
    total_rows = 0

    reader = csv.DictReader(StringIO(raw_text))
    if not reader.fieldnames:
        return 0, []

    field_map = {str(fn or "").strip().lower(): fn for fn in reader.fieldnames if fn is not None}
    tag_col = (
        field_map.get("tag_name")
        or field_map.get("tag")
        or field_map.get("tags")
        or field_map.get("name")
        or field_map.get("keyword")
    )
    cnt_col = field_map.get("image_count") or field_map.get("count") or field_map.get("freq")
    mg_col = field_map.get("model_group")
    gender_col = field_map.get("gender")
    policy_col = field_map.get("auto_map_policy")

    if not tag_col:
        non_empty_headers = [h for h in reader.fieldnames if str(h or "").strip()]
        if not non_empty_headers:
            return 0, []
        tag_col = non_empty_headers[0]

    for row in reader:
        raw_t = _strip_edge_artifacts(row.get(tag_col))
        if not raw_t:
            continue
        total_rows += 1
        if raw_t in seen_exact:
            continue
        seen_exact.add(raw_t)

        cnt_val = 1
        if cnt_col and row.get(cnt_col) is not None:
            try:
                cnt_val = max(1, int(float(str(row.get(cnt_col)).strip())))
            except Exception:
                cnt_val = 1
        mg_val = str(row.get(mg_col) or "").strip() if mg_col else ""
        gender_val = str(row.get(gender_col) or "").strip().lower() if gender_col else ""
        policy_val = str(row.get(policy_col) or "").strip().lower() if policy_col else ""
        cleaned_rows.append((raw_t, cnt_val, mg_val, gender_val, policy_val))
    return total_rows, cleaned_rows


def _build_taxonomy_index_from_rows(
    total_rows: int,
    cleaned_rows: List[Tuple[str, ...]],
    *,
    file_path: Path,
    mtime: float,
) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = []
    canonical_by_lower: Dict[str, str] = {}
    canonical_by_lemma_tuple: Dict[Tuple[str, ...], str] = {}
    domain_by_lower: Dict[str, str] = {}
    entry_by_lower: Dict[str, Dict[str, Any]] = {}
    by_lemma_token: Dict[str, List[int]] = {}
    domain_counts: Dict[str, int] = {}
    review_hold_count = 0

    for row_tuple in cleaned_rows:
        tag = row_tuple[0]
        count = int(row_tuple[1])
        model_group = str(row_tuple[2]) if len(row_tuple) > 2 else ""
        csv_gender = str(row_tuple[3]) if len(row_tuple) > 3 else ""
        auto_map_policy = str(row_tuple[4]).strip().lower() if len(row_tuple) > 4 else ""

        raw_tokens = _tokenize_raw(tag)
        lemma_tokens = [_lemma(t, apply_typo_map=True) for t in raw_tokens]
        if not lemma_tokens:
            continue
        low = tag.lower()
        dom = classify_tag_domain(tag, model_group=model_group)
        is_soft = dom == "soft_universal"
        is_review_hold = (
            auto_map_policy == "review_hold"
            or (dom == "portrait_model" and bool(_RE_PM_REVIEW_HOLD.search(low)))
        )
        if is_review_hold:
            review_hold_count += 1
        root_set = _DOMAIN_ROOT_TOKENS.get(dom, set())
        distinguishing = [
            lt
            for lt in lemma_tokens
            if lt not in root_set and lt not in _FORMAT_FILLER_TOKENS and lt not in {"s", "of", "the", "a", "for", "with"}
        ]
        species_lemmas = [lt for lt in lemma_tokens if lt in _FLOWER_SPECIES_LEMMAS] if dom == "flower" else []
        pm_gender = _infer_pm_gender(low, csv_gender) if dom == "portrait_model" else "unspecified"
        pm_is_sensitive = bool(_RE_PM_SENSITIVE.search(low)) if dom == "portrait_model" else False
        pm_is_multi = bool(_RE_PM_MULTI.search(low)) if dom == "portrait_model" else False
        pm_is_headshot = bool(_RE_PM_HEADSHOT.search(low)) if dom == "portrait_model" else False
        idx = len(entries)
        entry_obj = {
            "tag": tag,
            "lower": low,
            "domain": dom,
            "is_soft": is_soft,
            "is_system_meta": low in _SYSTEM_META_EXACT_LOWER,
            "model_group": model_group,
            "gender": csv_gender,
            "auto_map_policy": auto_map_policy,
            "is_review_hold": is_review_hold,
            "pm_gender": pm_gender,
            "pm_is_sensitive": pm_is_sensitive,
            "pm_is_multi": pm_is_multi,
            "pm_is_headshot": pm_is_headshot,
            "has_wallpaper_token": any(t in _WALLPAPER_FORMAT_TOKENS for t in raw_tokens),
            "raw_tokens": raw_tokens,
            "lemma_tokens": lemma_tokens,
            "norm_lemma_tuple": tuple(lemma_tokens),
            "distinguishing": distinguishing,
            "species_lemmas": species_lemmas,
            "n_words": len(lemma_tokens),
            "count": count,
            "log_pop": math.log1p(count),
        }
        entries.append(entry_obj)
        canonical_by_lower[low] = tag
        domain_by_lower[low] = dom
        entry_by_lower[low] = entry_obj
        domain_counts[dom] = domain_counts.get(dom, 0) + 1
        l_key = tuple(lemma_tokens)
        if l_key not in canonical_by_lemma_tuple:
            canonical_by_lemma_tuple[l_key] = tag
        for lt in set(lemma_tokens):
            by_lemma_token.setdefault(lt, []).append(idx)

    sample_tags = [e["tag"] for e in sorted(entries, key=lambda x: (-x["count"], len(x["tag"])))[:15]]
    return {
        "exists": True,
        "file_path": str(file_path),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime)) if mtime > 0 else "",
        "total_rows": total_rows,
        "clean_tags": len(entries),
        "soft_tags": int(domain_counts.get("soft_universal", 0)),
        "review_hold_tags": review_hold_count,
        "filtered_noise": max(0, total_rows - len(entries)),
        "domain_counts": domain_counts,
        "top_tags": sample_tags,
        "entries": entries,
        "canonical_by_lower": canonical_by_lower,
        "canonical_by_lemma_tuple": canonical_by_lemma_tuple,
        "domain_by_lower": domain_by_lower,
        "entry_by_lower": entry_by_lower,
        "by_lemma_token": by_lemma_token,
    }


def invalidate_tag_taxonomy_cache() -> None:
    with _CACHE_LOCK:
        _TAXONOMY_CACHE["path"] = ""
        _TAXONOMY_CACHE["mtime"] = -1.0
        _TAXONOMY_CACHE["size"] = -1
        _TAXONOMY_CACHE["data"] = None


def _load_taxonomy_index(csv_path: Path = TAG_TAXONOMY_CSV_PATH) -> Dict[str, Any]:
    path_obj = Path(csv_path)
    if not path_obj.exists() or not path_obj.is_file():
        return {
            "exists": False,
            "file_path": str(path_obj),
            "updated_at": "",
            "total_rows": 0,
            "clean_tags": 0,
            "soft_tags": 0,
            "review_hold_tags": 0,
            "filtered_noise": 0,
            "domain_counts": {},
            "top_tags": [],
            "entries": [],
            "canonical_by_lower": {},
            "canonical_by_lemma_tuple": {},
            "domain_by_lower": {},
            "entry_by_lower": {},
            "by_lemma_token": {},
        }

    st = path_obj.stat()
    mtime = float(st.st_mtime)
    size = int(st.st_size)
    path_str = str(path_obj.resolve())

    with _CACHE_LOCK:
        if (
            _TAXONOMY_CACHE["data"] is not None
            and _TAXONOMY_CACHE["path"] == path_str
            and _TAXONOMY_CACHE["mtime"] == mtime
            and _TAXONOMY_CACHE["size"] == size
        ):
            return _TAXONOMY_CACHE["data"]

        raw_text = path_obj.read_text(encoding="utf-8-sig", errors="replace")
        total_rows, cleaned_rows = _parse_csv_rows(raw_text)
        index = _build_taxonomy_index_from_rows(
            total_rows,
            cleaned_rows,
            file_path=path_obj,
            mtime=mtime,
        )
        _TAXONOMY_CACHE["path"] = path_str
        _TAXONOMY_CACHE["mtime"] = mtime
        _TAXONOMY_CACHE["size"] = size
        _TAXONOMY_CACHE["data"] = index
        return index


def get_tag_taxonomy_stats(csv_path: Path = TAG_TAXONOMY_CSV_PATH) -> Dict[str, Any]:
    idx = _load_taxonomy_index(csv_path)
    return {
        "exists": bool(idx["exists"]),
        "file_path": idx["file_path"],
        "updated_at": idx["updated_at"],
        "total_rows": int(idx["total_rows"]),
        "clean_tags": int(idx["clean_tags"]),
        "soft_tags": int(idx["soft_tags"]),
        "review_hold_tags": int(idx.get("review_hold_tags", 0)),
        "filtered_noise": int(idx["filtered_noise"]),
        "domain_counts": dict(idx["domain_counts"]),
        "top_tags": list(idx["top_tags"]),
    }


def search_taxonomy_tags(
    query: str = "",
    *,
    domain: str = "all",
    kind: str = "all",
    limit: int = 20,
    csv_path: Path = TAG_TAXONOMY_CSV_PATH,
) -> List[Dict[str, Any]]:
    """Fast autocomplete search returning 100% verbatim strings from Sheet27.csv."""
    idx = _load_taxonomy_index(csv_path)
    entries = idx["entries"]
    if not entries:
        return []

    q_clean = " ".join(str(query or "").strip().lower().split())
    dom_filter = str(domain or "all").strip().lower()
    kind_filter = str(kind or "all").strip().lower()
    max_res = max(1, min(60, int(limit or 20)))

    matches: List[Tuple[int, int, str, str, bool, bool]] = []
    for e in entries:
        is_soft = bool(e["is_soft"])
        is_hold = bool(e.get("is_review_hold"))
        if kind_filter == "soft" and not is_soft:
            continue
        if kind_filter == "hard" and is_soft:
            continue
        if dom_filter not in ("all", "", "auto") and e["domain"] != dom_filter:
            continue

        low = e["lower"]
        if q_clean:
            if low == q_clean:
                rank = 0
            elif low.startswith(q_clean):
                rank = 1
            elif any(w.startswith(q_clean) for w in low.split()):
                rank = 2
            elif q_clean in low:
                rank = 3
            else:
                continue
        else:
            rank = 0 if e["n_words"] <= 2 else 1

        matches.append((rank, len(e["tag"]), e["tag"], e["domain"], is_soft, is_hold))

    matches.sort(key=lambda item: (item[0], item[1], item[2]))
    return [
        {"tag": t, "domain": d, "is_soft": s, "review_hold": h}
        for _, _, t, d, s, h in matches[:max_res]
    ]


def save_uploaded_tag_taxonomy_csv(
    raw_bytes: bytes,
    csv_path: Path = TAG_TAXONOMY_CSV_PATH,
) -> Dict[str, Any]:
    if not raw_bytes:
        raise ValueError("Uploaded CSV file is empty.")
    try:
        raw_text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raw_text = raw_bytes.decode("latin-1", errors="replace")

    total_rows, cleaned_rows = _parse_csv_rows(raw_text)
    if total_rows == 0 or not cleaned_rows:
        raise ValueError(
            "Could not find any usable tags in the uploaded CSV. "
            "Ensure the file has a `tag_name` or `tag` column."
        )

    dest = Path(csv_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.parent / f".{dest.name}.{threading.get_ident()}.tmp"
    try:
        tmp_path.write_bytes(raw_bytes)
        os.replace(tmp_path, dest)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass

    invalidate_tag_taxonomy_cache()
    return get_tag_taxonomy_stats(dest)


def _is_entry_allowed_for_domain(
    entry: Dict[str, Any],
    job_domain: str,
    *,
    is_wallpaper_job: bool,
    pt_anchor_lemmas: Set[str],
    portrait_ctx: Optional[Dict[str, Any]] = None,
) -> bool:
    if entry.get("is_system_meta") or entry.get("is_review_hold"):
        return False
    if entry.get("has_wallpaper_token") and not is_wallpaper_job:
        return False
    if entry["domain"] == "soft_universal":
        return True
    if job_domain == "soft_universal":
        return False
    if job_domain == "other_hard":
        return (
            entry["domain"] == "other_hard"
            and bool(pt_anchor_lemmas)
            and any(lt in pt_anchor_lemmas for lt in entry["lemma_tokens"] if lt not in _FORMAT_FILLER_TOKENS)
        )
    if entry["domain"] != job_domain:
        return False
    if job_domain == "portrait_model" and portrait_ctx:
        # 1. Gender Gate
        job_gender = str(portrait_ctx.get("pm_gender") or "any")
        ent_gender = str(entry.get("pm_gender") or "unspecified")
        if job_gender == "male" and ent_gender == "female":
            return False
        if job_gender == "female" and ent_gender == "male":
            return False
        if job_gender == "multi" and ent_gender in ("male", "female") and not entry.get("pm_is_multi"):
            return False
        # 2. Sensitive Sub-Niche Gate (bikini / swimsuit / lingerie / underwear / boudoir / gravure)
        if entry.get("pm_is_sensitive") and not portrait_ctx.get("pm_allow_sensitive"):
            return False
        # 3. Multi-person Gate (couple / duo / family)
        if entry.get("pm_is_multi") and not portrait_ctx.get("pm_allow_multi"):
            return False
        # 4. Headshot Gate (corporate / actor / headshot)
        if entry.get("pm_is_headshot") and not portrait_ctx.get("pm_is_headshot"):
            return False
    return True


def _is_soft_tag_applicable_for_domain(
    tag_lower: str,
    job_domain: str,
    *,
    is_wallpaper_job: bool,
    has_cosmic_space: bool = False,
    has_real_sport: bool = False,
    has_explicit_backdrop: bool = False,
) -> bool:
    """Filters context-ambiguous or inapplicable soft_universal tags by domain/job context."""
    low = tag_lower.strip().lower()
    if low == "4k" and not is_wallpaper_job:
        return False
    if low == "space" and not has_cosmic_space and job_domain in (
        "nail",
        "living_room",
        "fashion",
        "portrait_model",
        "flower",
        "car_vehicle",
        "nature_landscape",
    ):
        return False
    if low == "sports" and not has_real_sport and job_domain in (
        "nail",
        "living_room",
        "portrait_model",
        "flower",
        "nature_landscape",
        "tattoo",
    ):
        return False
    if low.endswith(" background") and not has_explicit_backdrop and job_domain in (
        "nail",
        "living_room",
        "fashion",
        "portrait_model",
        "car_vehicle",
        "nature_landscape",
        "flower",
        "animal",
        "anime_popculture",
    ):
        return False
    if low in ("interior design", "architectural photography") and job_domain in (
        "nail",
        "tattoo",
        "fashion",
        "portrait_model",
        "animal",
        "flower",
        "car_vehicle",
    ):
        return False
    if low == "fashion" and job_domain in (
        "living_room",
        "car_vehicle",
        "animal",
        "flower",
        "nature_landscape",
    ):
        return False
    return True


def _extract_context_flags(
    job: Dict[str, Any],
    generation: Optional[Dict[str, Any]] = None,
) -> Tuple[str, bool, str, str, List[str], Set[str], Set[Tuple[str, ...]], bool, bool, bool]:
    job_domain = detect_job_tag_domain(job)
    cat_low = str(job.get("category") or "").strip().lower()
    raw_pt = str(job.get("primary_tag") or "").strip()
    raw_theme = str(job.get("theme") or "").strip()
    fixed_subs_list = [str(x).strip() for x in (job.get("subject_tags") or []) if str(x or "").strip()]
    pt_theme_low = f"{raw_pt} {raw_theme}".lower()
    is_wallpaper_job = (cat_low == "wallpaper") or ("wallpaper" in pt_theme_low)

    fixed_subject_tags = " ".join(fixed_subs_list)
    pt_anchor_lemmas = set(_tokenize_lemma(f"{raw_pt} {raw_theme} {fixed_subject_tags}"))

    seed_norm_keys: Set[Tuple[str, ...]] = set()
    for seed_s in [raw_pt, raw_theme] + fixed_subs_list:
        lt_s = tuple(_tokenize_lemma(seed_s, apply_typo_map=True))
        if lt_s:
            seed_norm_keys.add(lt_s)

    gen = generation or {}
    va = gen.get("variation_axes") if isinstance(gen.get("variation_axes"), dict) else {}
    raw_text_parts = " ".join(
        str(x or "")
        for x in (
            raw_pt,
            raw_theme,
            fixed_subject_tags,
            va.get("custom_axis"),
            va.get("custom_axis_2"),
            gen.get("title"),
            gen.get("alt_text"),
            gen.get("description"),
            _NEGATION_CLAUSE_RE.sub(" ", str(gen.get("prompt_final") or "")),
            job.get("category"),
        )
    )
    has_cosmic_space = bool(_HAS_COSMIC_SPACE_RE.search(raw_text_parts))
    has_real_sport = bool(_HAS_REAL_SPORT_RE.search(raw_text_parts))
    has_explicit_backdrop = bool(_EXPLICIT_BACKDROP_RE.search(raw_text_parts))

    return (
        job_domain,
        is_wallpaper_job,
        raw_pt,
        raw_theme,
        fixed_subs_list,
        pt_anchor_lemmas,
        seed_norm_keys,
        has_cosmic_space,
        has_real_sport,
        has_explicit_backdrop,
    )


def rank_csv_tag_candidates(
    job: Dict[str, Any],
    generation: Dict[str, Any],
    *,
    limit: int = 24,
    csv_path: Path = TAG_TAXONOMY_CSV_PATH,
) -> List[str]:
    """
    Domain-Gated Tier-1 Scorer across all 1,784 verbatim Sheet27 tags:
    - Enforces Hard Domain Gate (`soft_universal` + `job_domain` ONLY)
    - Enforces Wallpaper Format Gate (no `Wallpaper`/`Desktop`/`PC` tags on non-Wallpaper jobs)
    - Enforces Flower Species Sub-Gate (species name must appear in Zone 1)
    - Enforces Disambiguation Guards (`Space`, `Sports`, `Cool`, `*_background`, colors in Zone 1/2)
    - Strongly boosts exact/near-variant siblings (e.g. `Lily Flower Tatoo` or `Spider Man`)
    """
    idx = _load_taxonomy_index(csv_path)
    entries = idx["entries"]
    by_lemma_token = idx["by_lemma_token"]
    if not entries:
        return []

    job_domain = detect_job_tag_domain(job)
    cat_low = str(job.get("category") or "").strip().lower()
    raw_pt = str(job.get("primary_tag") or "").strip()
    raw_theme = str(job.get("theme") or "").strip()
    fixed_subs_list = [str(x).strip() for x in (job.get("subject_tags") or []) if str(x or "").strip()]
    pt_theme_low = f"{raw_pt} {raw_theme}".lower()
    is_wallpaper_job = (cat_low == "wallpaper") or ("wallpaper" in pt_theme_low)

    fixed_subject_tags = " ".join(fixed_subs_list)
    pt_anchor_lemmas = set(_tokenize_lemma(f"{raw_pt} {raw_theme} {fixed_subject_tags}"))

    # Normalized exact-variant keys for A2 co-selection boost (e.g. `Lily Flower Tatoo`, `Spider Man`)
    seed_norm_keys: Set[Tuple[str, ...]] = set()
    for seed_s in [raw_pt, raw_theme] + fixed_subs_list:
        lt_s = tuple(_tokenize_lemma(seed_s, apply_typo_map=True))
        if lt_s:
            seed_norm_keys.add(lt_s)

    va = generation.get("variation_axes") if isinstance(generation.get("variation_axes"), dict) else {}
    zone1_str = " ".join(
        str(x or "")
        for x in (
            raw_pt,
            raw_theme,
            fixed_subject_tags,
            va.get("custom_axis"),
            va.get("custom_axis_2"),
            generation.get("title"),
        )
    )
    zone2_str = " ".join(
        str(x or "")
        for x in (
            generation.get("alt_text"),
            generation.get("description"),
            va.get("color_palette"),
            va.get("atmosphere"),
            va.get("lighting"),
            va.get("surface_medium"),
        )
    )
    zone3_str = " ".join(
        str(x or "")
        for x in (
            generation.get("prompt_final"),
            job.get("category"),
        )
    )

    zone1_clean = _scrub_for_scoring(zone1_str, scrub_false_senses=True)
    zone2_clean = _scrub_for_scoring(zone2_str, scrub_false_senses=True)
    zone3_clean = _scrub_for_scoring(zone3_str, scrub_false_senses=True)
    all_raw_unscrubbed = f"{zone1_str} {zone2_str} {_NEGATION_CLAUSE_RE.sub(' ', zone3_str)}"

    has_cosmic_space = bool(_HAS_COSMIC_SPACE_RE.search(all_raw_unscrubbed))
    has_real_sport = bool(_HAS_REAL_SPORT_RE.search(all_raw_unscrubbed))
    has_explicit_backdrop = bool(_EXPLICIT_BACKDROP_RE.search(all_raw_unscrubbed))
    portrait_ctx = (
        _extract_portrait_context(
            f"{raw_pt} {raw_theme} {fixed_subject_tags}".lower(),
            all_raw_unscrubbed.lower(),
        )
        if job_domain == "portrait_model"
        else None
    )

    z1_real = _tokenize_lemma(zone1_clean)
    z2_real = _tokenize_lemma(zone2_clean)
    z3_real = _tokenize_lemma(zone3_clean)

    z1_alias = _expand_domain_aliases(zone1_clean)
    z2_alias = _expand_domain_aliases(zone2_clean)
    z3_alias = _expand_domain_aliases(zone3_clean)

    z1_set = set(z1_real + z1_alias)
    z2_set = set(z2_real + z2_alias)
    z3_set = set(z3_real + z3_alias)
    all_set = z1_set | z2_set | z3_set
    if not all_set:
        return []

    adjacent_bigrams: Set[Tuple[str, str]] = set()
    near_pairs: Set[Tuple[str, str]] = set()
    for seq in (z1_real, z2_real, z3_real):
        for i in range(len(seq)):
            if i + 1 < len(seq):
                adjacent_bigrams.add((seq[i], seq[i + 1]))
            for j in range(i + 1, min(len(seq), i + 4)):
                near_pairs.add((seq[i], seq[j]))
                near_pairs.add((seq[j], seq[i]))

    alias_set = set(z1_alias + z2_alias)

    cand_indices: Set[int] = set()
    for tok in all_set:
        hits = by_lemma_token.get(tok)
        if hits:
            cand_indices.update(hits)

    scored: List[Tuple[float, int, int, str]] = []
    for ei in cand_indices:
        entry = entries[ei]
        if not _is_entry_allowed_for_domain(
            entry,
            job_domain,
            is_wallpaper_job=is_wallpaper_job,
            pt_anchor_lemmas=pt_anchor_lemmas,
            portrait_ctx=portrait_ctx,
        ):
            continue

        e_low = entry["lower"]
        # Disambiguation Guards
        if e_low == "space" and not has_cosmic_space:
            continue
        if e_low == "sports" and not has_real_sport:
            continue
        if e_low in _PURE_COLOR_TAGS:
            # Pure color tags only score from high-signal Zone 1 / Zone 2 (avoid incidental background words in prompt)
            if not any(lt in (z1_set | z2_set) for lt in entry["lemma_tokens"]):
                continue
        if entry["is_soft"] and e_low.endswith(" background") and not has_explicit_backdrop:
            continue

        # Flower Species Sub-Gate: rose/tulip/lavender/lily... tags require species in Zone 1
        if entry["species_lemmas"]:
            if not all(sp in z1_set for sp in entry["species_lemmas"]):
                continue

        l_toks: List[str] = entry["lemma_tokens"]
        if not all(t in all_set for t in l_toks):
            continue

        if not entry["is_soft"]:
            dist = entry["distinguishing"]
            if dist and not any(d in all_set for d in dist):
                continue

        # Check A2 variant match (e.g. `Lily Flower Tatoo` matches `Lily Flower Tattoo`)
        is_seed_variant = entry["norm_lemma_tuple"] in seed_norm_keys

        # Proximity rule for multi-word tags
        is_alias_bridge = False
        if entry["n_words"] >= 2 and not is_seed_variant:
            has_near = any(
                (l_toks[k], l_toks[k + 1]) in near_pairs
                for k in range(len(l_toks) - 1)
            )
            if not has_near:
                if len(l_toks) == 2 and (
                    (l_toks[0] in alias_set and (l_toks[1] in z1_set or l_toks[1] in z2_set))
                    or (l_toks[1] in alias_set and (l_toks[0] in z1_set or l_toks[0] in z2_set))
                ):
                    is_alias_bridge = True
                elif (
                    not entry["is_soft"]
                    and entry["distinguishing"]
                    and all((t in z1_set or t in z2_set) for t in entry["distinguishing"])
                ):
                    pass
                else:
                    continue

        tok_weights: List[float] = []
        for t in l_toks:
            if t in z1_set:
                tok_weights.append(3.0)
            elif t in z2_set:
                tok_weights.append(2.0)
            else:
                tok_weights.append(1.0)
        zone_score = sum(tok_weights) / len(tok_weights)
        if len(l_toks) >= 2 and all(t in z1_set or t in z2_set for t in l_toks):
            zone_score += 0.6

        phrase_mult = 1.0
        if entry["n_words"] >= 2:
            phrase_mult = 1.8
            if any((l_toks[k], l_toks[k + 1]) in adjacent_bigrams for k in range(len(l_toks) - 1)):
                phrase_mult *= 1.35
            elif any((l_toks[k], l_toks[k + 1]) in near_pairs for k in range(len(l_toks) - 1)):
                phrase_mult *= 1.1
            elif is_alias_bridge:
                phrase_mult *= 1.0

        # Boost exact parent entities & same-domain near-variants/typos (`JDM`, `Lily Flower Tatoo`, `Spider Man`)
        entity_bonus = 1.25 if (not entry["is_soft"] and entry["distinguishing"]) else 1.0
        if is_seed_variant:
            entity_bonus *= 2.4

        # Prefer concise clean tags slightly over verbose device-spammed duplicates
        conciseness = 1.06 if (not entry["has_wallpaper_token"] or entry["n_words"] <= 2) else 0.9
        pop_factor = 1.0 + 0.12 * entry["log_pop"]
        final_score = zone_score * phrase_mult * entity_bonus * conciseness * pop_factor
        scored.append((final_score, entry["count"], -len(entry["tag"]), entry["tag"]))

    scored.sort(key=lambda item: (-item[0], -item[1], -item[2], item[3]))
    return [tag for _, _, _, tag in scored[: max(1, int(limit))]]


def build_vision_tag_vocabulary(
    job: Dict[str, Any],
    generation: Optional[Dict[str, Any]] = None,
    *,
    max_tags: int = 5,
    keep_primary: bool = True,
    max_domain_tags: int = 115,
    max_domain_chars: int = 1450,
    max_soft_tags: int = 71,
    csv_path: Path = TAG_TAXONOMY_CSV_PATH,
) -> Dict[str, Any]:
    """
    Builds a compact, high-recall, Domain-Gated vocabulary from Sheet27 (`data/tag_taxonomy.csv`)
    for Muse Vision Turn-2 and Vision API metadata passes:
    - Excludes `already_pinned` (`Primary Tag` + fixed `subject_tags`) so Vision never wastes slots.
    - Enforces Hard Domain Gate, Wallpaper Format Gate, and context-aware soft filtering.
    - Includes 100% of eligible domain tags for small/medium domains and prioritizes
      A2 near-variants + Tier-1 hits + sub-subject clusters + concise core tags for large domains.
    """
    idx = _load_taxonomy_index(csv_path)
    entries = idx["entries"]
    by_lower: Dict[str, str] = idx["canonical_by_lower"]
    if not entries:
        return {
            "job_domain": "soft_universal",
            "is_wallpaper_job": False,
            "already_pinned": [],
            "slots_needed": max(1, min(6, int(max_tags or 5))),
            "domain_tags": [],
            "soft_tags": [],
            "total_candidates": 0,
        }

    (
        job_domain,
        is_wallpaper_job,
        raw_pt,
        raw_theme,
        fixed_subs_list,
        pt_anchor_lemmas,
        seed_norm_keys,
        has_cosmic_space,
        has_real_sport,
        has_explicit_backdrop,
    ) = _extract_context_flags(job, generation)

    already_pinned: List[str] = []
    pinned_lower: Set[str] = set()
    pt_cand = raw_pt or raw_theme
    if keep_primary and pt_cand:
        exact_pt = by_lower.get(pt_cand.lower())
        pt_emit = exact_pt or format_picassy_keyword(pt_cand) or pt_cand
        if pt_emit and pt_emit.lower() not in pinned_lower:
            already_pinned.append(pt_emit)
            pinned_lower.add(pt_emit.lower())
    for sub in fixed_subs_list:
        sub_clean = _strip_edge_artifacts(sub)
        if not sub_clean:
            continue
        sub_emit = by_lower.get(sub_clean.lower()) or sub_clean
        if sub_emit.lower() not in pinned_lower:
            already_pinned.append(sub_emit)
            pinned_lower.add(sub_emit.lower())

    slots_needed = max(1, min(6, int(max_tags or 5) - len(already_pinned)))

    gen_obj = generation if isinstance(generation, dict) else {}
    portrait_ctx: Optional[Dict[str, Any]] = None
    if job_domain == "portrait_model":
        va_gen = gen_obj.get("variation_axes") if isinstance(gen_obj.get("variation_axes"), dict) else {}
        all_pm_text = " ".join(
            str(x or "")
            for x in (
                raw_pt,
                raw_theme,
                " ".join(fixed_subs_list),
                va_gen.get("custom_axis"),
                va_gen.get("custom_axis_2"),
                gen_obj.get("title"),
                gen_obj.get("alt_text"),
                gen_obj.get("description"),
                _NEGATION_CLAUSE_RE.sub(" ", str(gen_obj.get("prompt_final") or "")),
            )
        ).lower()
        portrait_ctx = _extract_portrait_context(
            f"{raw_pt} {raw_theme} {' '.join(fixed_subs_list)}".lower(),
            all_pm_text,
        )
    tier1_hits = rank_csv_tag_candidates(job, gen_obj, limit=30, csv_path=csv_path)
    tier1_rank_by_lower: Dict[str, int] = {t.lower(): i for i, t in enumerate(tier1_hits)}

    root_set = _DOMAIN_ROOT_TOKENS.get(job_domain, set())
    sub_subject_lemmas: Set[str] = {
        lt
        for lt in pt_anchor_lemmas
        if lt not in root_set and lt not in _FORMAT_FILLER_TOKENS and lt not in {"s", "of", "the", "a", "for", "with"}
    }

    domain_items: List[Tuple[int, int, int, int, int, str]] = []
    soft_color_items: List[str] = []
    soft_other_items: List[str] = []

    for entry in entries:
        e_low = entry["lower"]
        if e_low in pinned_lower or entry.get("is_system_meta") or entry.get("is_review_hold"):
            continue
        if not _is_entry_allowed_for_domain(
            entry,
            job_domain,
            is_wallpaper_job=is_wallpaper_job,
            pt_anchor_lemmas=pt_anchor_lemmas,
            portrait_ctx=portrait_ctx,
        ):
            continue

        if entry["is_soft"]:
            if not _is_soft_tag_applicable_for_domain(
                e_low,
                job_domain,
                is_wallpaper_job=is_wallpaper_job,
                has_cosmic_space=has_cosmic_space,
                has_real_sport=has_real_sport,
                has_explicit_backdrop=has_explicit_backdrop,
            ):
                continue
            if e_low in _PURE_COLOR_TAGS:
                soft_color_items.append(entry["tag"])
            else:
                soft_other_items.append(entry["tag"])
            continue

        if job_domain == "soft_universal":
            continue

        is_a2 = entry["norm_lemma_tuple"] in seed_norm_keys
        t1_pos = tier1_rank_by_lower.get(e_low)
        has_sub_match = bool(sub_subject_lemmas and any(d in sub_subject_lemmas for d in entry["distinguishing"]))
        if is_a2:
            tier = 0
            sub_rank = 0
        elif t1_pos is not None:
            tier = 1
            sub_rank = t1_pos
        elif has_sub_match:
            tier = 2
            sub_rank = 0
        else:
            tier = 3
            sub_rank = 0

        is_bg_variant = 0 if has_explicit_backdrop else (1 if "background" in e_low else 0)
        domain_items.append(
            (
                tier,
                sub_rank,
                is_bg_variant,
                1 if entry["has_wallpaper_token"] else 0,
                entry["n_words"],
                entry["tag"],
            )
        )

    # Sort domain items; prefer higher CSV frequency (-count) inside same priority/conciseness
    count_by_lower = {e["lower"]: e["count"] for e in entries}
    domain_items.sort(
        key=lambda x: (
            x[0],
            x[1],
            x[2],
            x[3],
            x[4],
            -count_by_lower.get(x[5].lower(), 1),
            len(x[5]),
            x[5].lower(),
        )
    )
    domain_tags: List[str] = []
    dom_chars = 0
    max_dom_cnt = max(0, int(max_domain_tags))
    max_dom_ch = max(200, int(max_domain_chars))
    for item in domain_items:
        if len(domain_tags) >= max_dom_cnt:
            break
        tag_s = item[5]
        add_len = len(tag_s) + (2 if domain_tags else 0)
        if domain_tags and (dom_chars + add_len) > max_dom_ch:
            continue
        domain_tags.append(tag_s)
        dom_chars += add_len

    soft_color_items.sort(key=lambda s: s.lower())
    soft_other_items.sort(key=lambda s: s.lower())
    soft_tags = (soft_color_items + soft_other_items)[: max(0, int(max_soft_tags))]

    return {
        "job_domain": job_domain,
        "is_wallpaper_job": is_wallpaper_job,
        "already_pinned": already_pinned,
        "slots_needed": slots_needed,
        "domain_tags": domain_tags,
        "soft_tags": soft_tags,
        "total_candidates": len(domain_tags) + len(soft_tags),
    }


def select_and_format_mapped_tags(
    primary_tag: str,
    ranked_candidates: List[str],
    *,
    subject_tags: Optional[List[str]] = None,
    ai_selected: Optional[List[str]] = None,
    job_domain: str = "soft_universal",
    is_wallpaper_job: bool = False,
    max_tags: int = 5,
    keep_primary: bool = True,
    pt_anchor_lemmas: Optional[Set[str]] = None,
    has_cosmic_space: bool = False,
    has_real_sport: bool = False,
    has_explicit_backdrop: bool = False,
    portrait_ctx: Optional[Dict[str, Any]] = None,
    csv_path: Path = TAG_TAXONOMY_CSV_PATH,
) -> str:
    """
    A1 + A2 Co-selection Tag Assembler:
    1. A1: Primary Tag (exact verbatim CSV string if present in Sheet27, else Title-Case Primary Tag)
    2. Fixed Subject Tags selected from Step 1 (verbatim CSV strings when present)
    3. A2: Hybrid AI selections + Tier-1 Domain-Gated candidates:
       - Allows same-subject near-variants / plural / typo siblings (`Lily Flower Tatoo`, `Spider Man`)
       - Prevents non-Wallpaper jobs from getting `Wallpaper` tags and limits `Wallpaper` repeats to <= 2
       - Reserves up to 1 soft_universal slot for balanced discovery when slots >= 4.
    """
    idx = _load_taxonomy_index(csv_path)
    by_lower: Dict[str, str] = idx["canonical_by_lower"]
    dom_by_lower: Dict[str, str] = idx["domain_by_lower"]
    entry_by_lower: Dict[str, Dict[str, Any]] = idx.get("entry_by_lower") or {}
    safe_max = max(1, min(10, int(max_tags or 5)))

    chosen: List[str] = []
    seen_lower: Set[str] = set()
    wallpaper_tag_count = 0

    def _has_wallpaper(tag_str: str) -> bool:
        return any(t in _WALLPAPER_FORMAT_TOKENS for t in _tokenize_raw(tag_str))

    def _add_tag(tag_str: str, *, enforce_wp_cap: bool = True) -> bool:
        nonlocal wallpaper_tag_count
        clean = _strip_edge_artifacts(tag_str)
        if not clean:
            return False
        low = clean.lower()
        if low in seen_lower:
            return False
        is_wp = _has_wallpaper(clean)
        if enforce_wp_cap:
            if is_wp and not is_wallpaper_job:
                return False
            if is_wp and wallpaper_tag_count >= 2:
                return False
        chosen.append(clean)
        seen_lower.add(low)
        if is_wp:
            wallpaper_tag_count += 1
        return True

    # 1. A1 Primary Tag (match verbatim Sheet27 casing if present!)
    raw_pt_clean = _strip_edge_artifacts(primary_tag)
    if keep_primary and raw_pt_clean:
        exact_csv_pt = by_lower.get(raw_pt_clean.lower())
        pt_emit = exact_csv_pt or format_picassy_keyword(raw_pt_clean) or raw_pt_clean
        _add_tag(pt_emit, enforce_wp_cap=False)

    # 2. Fixed Subject Tags chosen at Step 1 (keep user's exact pinned choices)
    if subject_tags:
        for raw_sub in subject_tags:
            if len(chosen) >= safe_max:
                break
            cs = _strip_edge_artifacts(raw_sub)
            if not cs:
                continue
            canonical_sub = by_lower.get(cs.lower()) or cs
            _add_tag(canonical_sub, enforce_wp_cap=False)

    # 3. Validate AI choices strictly against Sheet27 verbatim vocabulary & Domain Gate
    validated_ai: List[str] = []
    if ai_selected and by_lower:
        for raw_ai in ai_selected:
            cand_s = _strip_edge_artifacts(raw_ai).strip().strip('"').strip("'").lstrip("#").strip()
            if not cand_s:
                continue
            exact = by_lower.get(cand_s.lower())
            if not exact:
                continue
            e_low = exact.lower()
            if e_low in _SYSTEM_META_EXACT_LOWER:
                continue
            cand_entry = entry_by_lower.get(e_low)
            if cand_entry and cand_entry.get("is_review_hold"):
                continue
            cand_dom = dom_by_lower.get(e_low, "other_hard")
            if cand_dom == "soft_universal":
                if not _is_soft_tag_applicable_for_domain(
                    e_low,
                    job_domain,
                    is_wallpaper_job=is_wallpaper_job,
                    has_cosmic_space=has_cosmic_space,
                    has_real_sport=has_real_sport,
                    has_explicit_backdrop=has_explicit_backdrop,
                ):
                    continue
            else:
                if cand_dom != job_domain:
                    continue
                if cand_entry and not _is_entry_allowed_for_domain(
                    cand_entry,
                    job_domain,
                    is_wallpaper_job=is_wallpaper_job,
                    pt_anchor_lemmas=pt_anchor_lemmas or set(_tokenize_lemma(primary_tag)),
                    portrait_ctx=portrait_ctx,
                ):
                    continue
                if job_domain == "other_hard":
                    anchors = pt_anchor_lemmas or set(_tokenize_lemma(primary_tag))
                    tag_lemmas = _tokenize_lemma(exact)
                    if not anchors or not any(
                        lt in anchors for lt in tag_lemmas if lt not in _FORMAT_FILLER_TOKENS
                    ):
                        continue
            if _has_wallpaper(exact) and not is_wallpaper_job:
                continue
            validated_ai.append(exact)

    ordered_pool = validated_ai + list(ranked_candidates or [])

    # Pass 1: Fill up to safe_max - 1 (reserving 1 slot for soft_universal when safe_max >= 4),
    # and cap soft_universal in Pass 1 when hard domain tags exist so domain identity stays balanced.
    has_soft_in_pool = any(
        dom_by_lower.get(c.lower()) == "soft_universal" for c in ordered_pool
    )
    has_hard_in_pool = any(
        dom_by_lower.get(c.lower(), "other_hard") != "soft_universal" for c in ordered_pool
    )
    has_soft_already = any(
        dom_by_lower.get(c.lower()) == "soft_universal" for c in chosen
    )
    reserve_soft_slot = safe_max >= 4 and has_soft_in_pool and not has_soft_already
    cap_before_soft = (safe_max - 1) if reserve_soft_slot else safe_max
    max_soft_in_pass1 = max(2, safe_max - 2) if (job_domain != "soft_universal" and has_hard_in_pool) else safe_max
    soft_added_pass1 = sum(
        1 for c in chosen if dom_by_lower.get(c.lower()) == "soft_universal"
    )

    for cand in ordered_pool:
        if len(chosen) >= cap_before_soft:
            break
        is_cand_soft = dom_by_lower.get(cand.lower()) == "soft_universal"
        if is_cand_soft and soft_added_pass1 >= max_soft_in_pass1:
            continue
        if _add_tag(cand, enforce_wp_cap=True) and is_cand_soft:
            soft_added_pass1 += 1

    # Pass 2: Place 1 soft_universal tag if reserved/available
    if len(chosen) < safe_max and not any(
        dom_by_lower.get(c.lower()) == "soft_universal" for c in chosen
    ):
        for cand in ordered_pool:
            if len(chosen) >= safe_max:
                break
            if dom_by_lower.get(cand.lower()) == "soft_universal":
                if _add_tag(cand, enforce_wp_cap=True):
                    break

    # Pass 3: Fill remaining slots up to safe_max
    for cand in ordered_pool:
        if len(chosen) >= safe_max:
            break
        _add_tag(cand, enforce_wp_cap=True)

    # Fallback top-up allowing extra Wallpaper tags only if still below min(safe_max, 4)
    target_floor = min(safe_max, 4)
    if len(chosen) < target_floor and is_wallpaper_job:
        for cand in ordered_pool:
            if len(chosen) >= safe_max:
                break
            _add_tag(cand, enforce_wp_cap=False)

    return ", ".join(chosen)


def should_job_auto_map_tags(
    job: Optional[Dict[str, Any]],
    settings: Optional[Dict[str, Any]] = None,
) -> bool:
    """Returns per-job `auto_map_tags` flag, falling back to global `tag_mapping_enabled`."""
    if isinstance(job, dict) and job.get("auto_map_tags") is not None:
        return bool(job["auto_map_tags"])
    eff_s = settings if settings is not None else DEFAULT_SETTINGS
    return bool(eff_s.get("tag_mapping_enabled", True))


def format_primary_tag_only(
    job: Optional[Dict[str, Any]],
    *,
    csv_path: Path = TAG_TAXONOMY_CSV_PATH,
) -> str:
    """Returns the single Primary Tag (exact verbatim CSV casing if present, else Title Case)."""
    if not isinstance(job, dict):
        return ""
    raw_pt = _strip_edge_artifacts(job.get("primary_tag") or job.get("theme") or "")
    if not raw_pt:
        return ""
    idx = _load_taxonomy_index(csv_path)
    exact_csv_pt = (idx.get("canonical_by_lower") or {}).get(raw_pt.lower())
    return exact_csv_pt or format_picassy_keyword(raw_pt) or raw_pt


def map_tags_for_generation(
    job: Dict[str, Any],
    generation: Dict[str, Any],
    *,
    settings: Optional[Dict[str, Any]] = None,
    ai_selected: Optional[List[str]] = None,
    max_tags: Optional[int] = None,
    keep_primary: Optional[bool] = None,
    csv_path: Path = TAG_TAXONOMY_CSV_PATH,
) -> str:
    """High-level helper computing the final 100% Verbatim Sheet27 CSV `tags` cell for a shot."""
    eff_s = settings if settings is not None else DEFAULT_SETTINGS
    if not should_job_auto_map_tags(job, eff_s):
        return format_primary_tag_only(job, csv_path=csv_path)
    eff_max = int(max_tags if max_tags is not None else (eff_s.get("tag_mapping_max_tags") or 5))
    eff_keep = bool(keep_primary if keep_primary is not None else eff_s.get("tag_mapping_keep_primary", True))
    (
        job_domain,
        is_wp_job,
        raw_pt,
        raw_theme,
        fixed_subs,
        pt_anchor_lemmas,
        _,
        has_cosmic_space,
        has_real_sport,
        has_explicit_backdrop,
    ) = _extract_context_flags(job, generation)
    raw_pt_or_theme = raw_pt or raw_theme
    portrait_ctx: Optional[Dict[str, Any]] = None
    if job_domain == "portrait_model":
        va_gen = generation.get("variation_axes") if isinstance(generation.get("variation_axes"), dict) else {}
        all_pm_text = " ".join(
            str(x or "")
            for x in (
                raw_pt,
                raw_theme,
                " ".join(fixed_subs),
                va_gen.get("custom_axis"),
                va_gen.get("custom_axis_2"),
                generation.get("title"),
                generation.get("alt_text"),
                generation.get("description"),
                _NEGATION_CLAUSE_RE.sub(" ", str(generation.get("prompt_final") or "")),
            )
        ).lower()
        portrait_ctx = _extract_portrait_context(
            f"{raw_pt} {raw_theme} {' '.join(fixed_subs)}".lower(),
            all_pm_text,
        )

    candidates = rank_csv_tag_candidates(
        job,
        generation,
        limit=max(24, eff_max * 5),
        csv_path=csv_path,
    )
    return select_and_format_mapped_tags(
        primary_tag=raw_pt_or_theme,
        ranked_candidates=candidates,
        subject_tags=fixed_subs,
        ai_selected=ai_selected,
        job_domain=job_domain,
        is_wallpaper_job=is_wp_job,
        max_tags=eff_max,
        keep_primary=eff_keep,
        pt_anchor_lemmas=pt_anchor_lemmas,
        has_cosmic_space=has_cosmic_space,
        has_real_sport=has_real_sport,
        has_explicit_backdrop=has_explicit_backdrop,
        portrait_ctx=portrait_ctx,
        csv_path=csv_path,
    )
