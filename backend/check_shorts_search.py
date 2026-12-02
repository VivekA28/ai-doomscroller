from __future__ import annotations

import argparse
import re
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# Always load backend/.env, regardless of the shell's current directory.
BACKEND_DIR = Path(__file__).resolve().parent
load_dotenv(BACKEND_DIR / ".env")

from src.short_detector import parse_duration
from src.topic_relevance import infer_topic_profile, is_topic_relevant
from src.youtube_client import YouTubeClient

SHORTS_CUTOFF = datetime(2024, 10, 15, tzinfo=timezone.utc)
SHORTS_MARKER_RE = re.compile(r"(?i)(?:#shorts?\b|\bshorts\b)")


def parse_published_at(value: str | None) -> datetime | None:
    """Parse the RFC3339 timestamp returned by YouTube."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def has_shorts_marker(snippet: dict) -> bool:
    """Detect a text marker; this is a clue, not proof of Shorts format."""
    tags = snippet.get("tags") or []
    if not isinstance(tags, list):
        tags = []
    text = " ".join([
        str(snippet.get("title") or ""),
        str(snippet.get("description") or ""),
        *(str(tag) for tag in tags),
    ])
    return bool(SHORTS_MARKER_RE.search(text))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Inspect YouTube Shorts-focused results before playback."
    )
    parser.add_argument("query", help="Topic to inspect, e.g. Cars or JDM")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    if not 1 <= args.limit <= 25:
        parser.error("--limit must be between 1 and 25")
    return args


def main() -> int:
    args = parse_args()
    profile = infer_topic_profile(args.query)

    print(f"Topic: {args.query}")
    print("Mode: Shorts-focused discovery audit (no playback)")
    print(f"Maximum results: {args.limit}")
    if profile:
        print(
            f"Topic profile: {profile.name}; "
            f"YouTube category ID={profile.video_category_id}"
        )
    else:
        print("Topic profile: generic; no topic-specific category filter")

    youtube = YouTubeClient()
    search_method = getattr(youtube, "search_shorts", None)
    if not callable(search_method):
        raise RuntimeError(
            "Your backend/src/youtube_client.py does not contain search_shorts(). "
            "Install the Shorts-focused youtube_client.py from the latest "
            "shorts-relevance update before running this audit."
        )

    search = search_method(args.query, max_results=args.limit)
    video_ids = [
        item["id"]["videoId"]
        for item in search.get("items", [])
        if isinstance(item.get("id"), dict) and item["id"].get("videoId")
    ]
    if not video_ids:
        print("\nNo search results returned.")
        return 0

    details = youtube.get_videos(video_ids)
    videos = details.get("items", [])
    print(
        f"\nSearch returned {len(video_ids)} IDs; "
        f"metadata returned {len(videos)} videos."
    )
    print("=" * 88)

    review_count = 0
    for index, video in enumerate(videos, start=1):
        snippet = video.get("snippet") or {}
        content = video.get("contentDetails") or {}
        video_id = str(video.get("id") or "")
        duration_iso = content.get("duration")

        try:
            duration_seconds = parse_duration(duration_iso) if duration_iso else None
        except (TypeError, ValueError):
            duration_seconds = None

        published_at = parse_published_at(snippet.get("publishedAt"))
        duration_ok = (
            duration_seconds is not None
            and 0 < duration_seconds <= 180
        )
        upload_date_ok = published_at is not None and published_at >= SHORTS_CUTOFF
        shorts_marker = has_shorts_marker(snippet)
        topic_ok = is_topic_relevant(video, args.query)

        # This is only a review shortlist, not confirmed Shorts classification.
        review_candidate = duration_ok and upload_date_ok and topic_ok
        review_count += int(review_candidate)

        category = str(snippet.get("categoryId") or "unknown")
        print(f"[{index}] {'REVIEW' if review_candidate else 'REJECT'}")
        print(f"Title:                 {snippet.get('title', '(untitled)')}")
        print(f"Channel:               {snippet.get('channelTitle', 'unknown')}")
        print(f"Duration:              {duration_seconds}s ({duration_iso})")
        print(f"Category ID:           {category}")
        print(f"Published:             {snippet.get('publishedAt', 'unknown')}")
        print(f"At/after 2024-10-15:   {'yes' if upload_date_ok else 'no/unknown'}")
        print(f"Shorts text marker:    {'yes' if shorts_marker else 'no'}")
        print(f"Topic relevance:       {'yes' if topic_ok else 'no'}")
        print(f"Review shortlist:      {'yes' if review_candidate else 'no'}")
        print(f"Video ID:              {video_id}")
        if video_id:
            print(f"Watch URL:             https://www.youtube.com/watch?v={video_id}")
        print("Reasoning: duration/date/topic are metadata clues; aspect ratio is unavailable.")
        print("-" * 88)

    print(f"\nReview shortlist: {review_count}/{len(videos)}")
    print("No videos were opened or played.")
    print("API calls: 1 search.list + 1 videos.list.")
    print(
        "IMPORTANT: REVIEW means worth checking, not confirmed Shorts. "
        "YouTube's Shorts classification also depends on aspect ratio, "
        "which this Data API response does not expose."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
