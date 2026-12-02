import re
from datetime import datetime, timezone

from src.models import CandidateSignals, VideoCandidate


# YouTube began treating square/vertical uploads up to three minutes as
# Shorts for standard channels when uploaded on or after this date.
THREE_MINUTE_SHORTS_CUTOFF = datetime(2024, 10, 15, tzinfo=timezone.utc)


def parse_duration(duration: str) -> int:
    """
    Convert ISO 8601 YouTube duration into total seconds.

    Examples:
        PT15S    -> 15
        PT1M     -> 60
        PT1M30S  -> 90
        PT1H2M3S -> 3723
    """
    match = re.fullmatch(
        r"PT"
        r"(?:(\d+)H)?"
        r"(?:(\d+)M)?"
        r"(?:(\d+)S)?",
        duration,
    )

    if not match:
        raise ValueError(f"Unsupported duration format: {duration}")

    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)

    return hours * 3600 + minutes * 60 + seconds


def duration_score(duration_seconds: int) -> float:
    """
    Return a duration-based short-form signal.

    This is evidence, NOT an authoritative Shorts classification.
    """
    if duration_seconds <= 60:
        return 1.0

    if duration_seconds <= 180:
        return 0.7

    if duration_seconds <= 240:
        return 0.3

    return 0.0


def text_score(title: str) -> float:
    """
    Return a text-based short-form signal using title/hashtag clues.
    """
    text = title.lower()

    strong_terms = (
        "#shorts",
        "#short",
        "shorts",
    )

    if any(term in text for term in strong_terms):
        return 1.0

    return 0.0


def detect_signals(title: str, duration: str) -> CandidateSignals:
    """
    Generate independent short-form signals for a YouTube video.
    """
    seconds = parse_duration(duration)

    return CandidateSignals(
        duration_score=duration_score(seconds),
        text_score=text_score(title),
        visual_score=None,
    )


def is_short_candidate(candidate: VideoCandidate) -> bool:
   
    duration_seconds = candidate.duration_seconds
    if (
        not isinstance(duration_seconds, int)
        or isinstance(duration_seconds, bool)
        or duration_seconds <= 0
        or duration_seconds > 180
    ):
        return False

    # The original <=60-second Shorts rules predate the three-minute change.
    if duration_seconds <= 60:
        return True

    metadata = candidate.metadata if isinstance(candidate.metadata, dict) else {}
    snippet = metadata.get("snippet") or {}
    if not isinstance(snippet, dict):
        return False

    published_at = snippet.get("publishedAt")
    if not isinstance(published_at, str) or not published_at.strip():
        return False

    try:
        published = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
    except ValueError:
        return False

    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)

    return published.astimezone(timezone.utc) >= THREE_MINUTE_SHORTS_CUTOFF
