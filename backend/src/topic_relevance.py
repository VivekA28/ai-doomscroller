"""Topic profiles and deterministic relevance filters for discovered videos.

This module intentionally handles only transparent metadata signals. It does
not claim to understand the full visual contents of a video.
"""
from __future__ import annotations

import re
from unicodedata import normalize
from dataclasses import dataclass


@dataclass(frozen=True)
class TopicProfile:
    name: str
    video_category_id: str | None
    query_suffix: str


_AUTOMOTIVE_QUERY_RE = re.compile(
    r"\b(?:car|cars|automotive|automobile|automobiles|vehicle|vehicles|"
    r"jdm|supercar|supercars|hypercar|hypercars|sports\s+car|car\s+edit|"
    r"car\s+edits|car\s+meet|car\s+review|car\s+reviews|car\s+mod)\b",
    re.IGNORECASE,
)

# These terms strongly indicate toy/children's content when searching for
# automotive clips. Word boundaries avoid falsely matching Toyota as "toy".
_AUTOMOTIVE_EXCLUDE_RE = re.compile(
    r"\b(?:toy|toys|toy\s+cars?|kids?|children|child|toddler|toddlers|"
    r"playset|playsets|nursery|doll|dolls|pixar|disney\s+cars?|cartoon|"
    r"hot\s+wheels|matchbox|remote\s+control\s+cars?|rc\s+cars?)\b",
    re.IGNORECASE,
)

_AUTOMOTIVE_RELEVANCE_TERMS = (
    "automotive", "automobile", "supercar", "hypercar", "sports car",
    "car edit", "car edits", "car meet", "car spotting", "car review",
    "jdm", "drift", "drifting", "racing", "race car", "track day",
    "engine", "exhaust", "horsepower", "turbo", "tuning", "modified",
    "modification", "mustang", "nissan", "toyota", "honda", "subaru",
    "mazda", "bmw", "mercedes", "audi", "porsche", "ferrari",
    "lamborghini", "chevrolet", "chevy", "ford", "volkswagen", "vw",
    "skyline", "gt-r", "gtr", "supra", "civic", "corvette", "charger",
    "challenger", "koenigsegg", "bugatti", "mclaren", "amg", "brabus",
    "carwow", "supercar blondie",
)


def infer_topic_profile(query: str) -> TopicProfile | None:
    """Return a profile for topics we can safely disambiguate deterministically."""
    cleaned = (query or "").strip()
    if not cleaned or _AUTOMOTIVE_EXCLUDE_RE.search(cleaned):
        return None
    if _AUTOMOTIVE_QUERY_RE.search(cleaned):
        return TopicProfile(
            name="automotive",
            video_category_id="2",  # YouTube category: Autos & Vehicles
            query_suffix=(
                "#Shorts -toy -toys -kids -children -playset "
                "-toddler -nursery -dolls -cartoon -pixar -matchbox"
            ),
        )
    return None


def is_topic_relevant(video: dict, query: str) -> bool:
    """Check metadata relevance for supported profiles; unknown profiles pass.

    Automotive videos must not have strong toy/children markers and must have
    either category 2 (Autos & Vehicles) or at least one specific automotive
    term. The generic word "cars" alone is deliberately insufficient.
    """
    profile = infer_topic_profile(query)
    if profile is None or profile.name != "automotive":
        return True

    snippet = video.get("snippet") or {}
    title = str(snippet.get("title") or "")
    description = str(snippet.get("description") or "")
    channel = str(snippet.get("channelTitle") or "")
    tags = snippet.get("tags") or []
    if not isinstance(tags, list):
        tags = []

    text = " ".join([title, description, channel, *(str(tag) for tag in tags)])
    if _AUTOMOTIVE_EXCLUDE_RE.search(text):
        return False

    category_id = str(snippet.get("categoryId") or "")
    if category_id == profile.video_category_id:
        return True

    normalized = text.casefold()
    return any(term in normalized for term in _AUTOMOTIVE_RELEVANCE_TERMS)


_QUERY_FILLER = frozenset({
    "a", "an", "and", "for", "of", "on", "the", "with", "clip", "clips",
    "reel", "reels", "short", "shorts", "video", "videos",
})
_BROAD_CAR_TERMS = frozenset({
    "car", "cars", "automotive", "automobile", "automobiles", "vehicle", "vehicles",
})


def _metadata_terms(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", normalize("NFKC", text).casefold()))


def is_session_topic_match(video: dict, query: str) -> bool:
    """Require topic evidence before showing a candidate in browser mode."""
    profile = infer_topic_profile(query)
    if profile is not None and not is_topic_relevant(video, query):
        return False

    query_terms = _metadata_terms(query)
    required = query_terms - _QUERY_FILLER
    snippet = video.get("snippet") or {}
    if required == {"music"} and str(snippet.get("categoryId")) == "10":
        return True
    if profile is not None:
        required -= _BROAD_CAR_TERMS
        if not required:
            return True

    tags = snippet.get("tags")
    fields = [snippet.get("title"), snippet.get("description")]
    if isinstance(tags, list):
        fields.extend(tags)
    terms = _metadata_terms(" ".join(value for value in fields if isinstance(value, str)))
    if {"japanese", "domestic", "market"} <= terms:
        terms.add("jdm")
    required = required or query_terms
    return bool(required) and required <= terms
