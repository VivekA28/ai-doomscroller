"""Local preference signals for ranking eligible Shorts."""

import json
import math
import re
import sqlite3
import time
from collections import OrderedDict, defaultdict
from contextlib import closing
from pathlib import Path
from threading import Lock

from src.models import VideoCandidate

_DAY = 86400
_RETENTION = 30 * _DAY
_NOISE = {"short", "shorts", "youtube", "video", "viral", "trending", "the", "and", "with", "this", "that", "for"}


class FeedPreferences:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = path
        self._lock = Lock()
        self._like_seeds: dict[str, dict[str, float]] = {}
        self._history_seeds: dict[str, dict[str, float]] = {}
        self._candidates: OrderedDict[str, tuple[dict[str, float], int | None]] = OrderedDict()
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS feedback (
                    video TEXT, signal TEXT, features TEXT, weight REAL, at REAL,
                    PRIMARY KEY (video, signal)
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS watch_time (
                    video TEXT PRIMARY KEY, seconds REAL, duration REAL, at REAL
                )
            """)
            self._expire(connection, time.time())
            # Earlier builds treated a skip before any observed playback as negative feedback.
            connection.execute("""
                DELETE FROM feedback WHERE signal = 'watch'
                AND video IN (SELECT video FROM watch_time WHERE seconds = 0)
            """)
            connection.execute("DELETE FROM watch_time WHERE seconds = 0")

    @staticmethod
    def _expire(connection, now):
        connection.execute("DELETE FROM feedback WHERE at < ?", (now - _RETENTION,))
        connection.execute("DELETE FROM watch_time WHERE at < ?", (now - _RETENTION,))

    def set_like_seeds(self, candidates: list[VideoCandidate]) -> int:
        with self._lock:
            self._like_seeds = {candidate.video_id: self._features(candidate) for candidate in candidates}
            return len(self._like_seeds)

    def set_history_seeds(self, candidates: list[VideoCandidate]) -> int:
        with self._lock:
            self._history_seeds = {candidate.video_id: self._features(candidate) for candidate in candidates}
            return len(self._history_seeds)

    def forget_like_seed(self, video: str) -> None:
        with self._lock:
            self._like_seeds.pop(video, None)

    @staticmethod
    def _features(candidate: VideoCandidate) -> dict[str, float]:
        snippet = candidate.metadata.get("snippet", {})
        tags = snippet.get("tags", [])
        text = " ".join([candidate.title, *(tag for tag in tags[:12] if isinstance(tag, str))])
        terms = dict.fromkeys(re.findall(r"[^\W_]{3,}", text.casefold()))
        features = {f"term:{term}": 1.0 for term in list(terms)[:24] if term not in _NOISE}
        channel = snippet.get("channelId") or candidate.channel.casefold()
        if channel:
            features[f"channel:{channel}"] = 2.0
        return features

    def learn(self, video: str, signal: str, weight: float) -> None:
        with self._lock:
            details = self._candidates.get(video)
        if weight != 0 and details is None:
            return
        with closing(sqlite3.connect(self.path)) as connection, connection:
            if weight == 0:
                connection.execute("DELETE FROM feedback WHERE video = ? AND signal = ?", (video, signal))
            else:
                connection.execute(
                    "INSERT OR REPLACE INTO feedback VALUES (?, ?, ?, ?, ?)",
                    (video, signal, json.dumps(details[0]), weight, time.time()),
                )

    def playback(self, video: str, state: str, watched_seconds) -> None:
        with self._lock:
            details = self._candidates.get(video)
        if details is None:
            return
        features, duration = details
        if (isinstance(watched_seconds, bool) or not isinstance(watched_seconds, (int, float))
                or not 0 < watched_seconds <= 600):
            return
        seconds = min(watched_seconds, duration) if duration else watched_seconds
        fraction = seconds / duration if duration else min(1.0, seconds / 30)
        if state == "skipped" and seconds <= 3 and fraction < 0.6:
            weight = -1.0
        elif state == "left" and seconds < 2:
            return
        else:
            # Fraction prevents very short clips from being penalized purely for length.
            weight = 2.0 * fraction - 0.65
        now = time.time()
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("INSERT OR REPLACE INTO watch_time VALUES (?, ?, ?, ?)",
                               (video, seconds, duration, now))
            connection.execute("INSERT OR REPLACE INTO feedback VALUES (?, ?, ?, ?, ?)",
                               (video, "watch", json.dumps(features), weight, now))

    def clear(self) -> None:
        self.set_like_seeds([])
        self.set_history_seeds([])
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("DELETE FROM feedback")
            connection.execute("DELETE FROM watch_time")

    def rank(
        self, candidates: list[VideoCandidate], recent: set[str], *,
        explore: bool = True, recent_creators: tuple[str, ...] = (),
    ) -> list[VideoCandidate]:
        features = {candidate.video_id: self._features(candidate) for candidate in candidates}
        with self._lock:
            for candidate in candidates:
                self._candidates[candidate.video_id] = (features[candidate.video_id], candidate.duration_seconds)
                self._candidates.move_to_end(candidate.video_id)
            while len(self._candidates) > 1000:
                self._candidates.popitem(last=False)
            historical = set(self._history_seeds) | set(self._like_seeds)
            seeds = {video: (terms, 0.12) for video, terms in self._history_seeds.items()}
            seeds.update({video: (terms, 0.25) for video, terms in self._like_seeds.items()})

        now = time.time()
        weights: dict[str, float] = defaultdict(float)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            self._expire(connection, now)
            rows = list(connection.execute(
                "SELECT video, signal, features, weight, at FROM feedback ORDER BY at DESC LIMIT 1000"
            ))
            historical.update(video for (video,) in connection.execute("SELECT video FROM watch_time"))
        historical.update(video for video, signal, *_ in rows if signal == "watch")
        recent = recent | historical
        saved_videos: set[str] = set()
        for video, signal, terms, weight, at in rows:
            if signal.startswith("save:"):
                # The newest remaining save contributes once, regardless of playlist count.
                if video in saved_videos:
                    continue
                saved_videos.add(video)
            if signal in ("watch", "like"):
                seeds.pop(video, None)
            terms = json.loads(terms)
            decay = 0.5 ** (max(0, now - at) / (14 * _DAY))
            for term, importance in terms.items():
                weights[term] += weight * decay * importance / math.sqrt(max(1, len(terms)))
        for terms, seed_weight in seeds.values():
            for term, importance in terms.items():
                weights[term] += seed_weight * importance / math.sqrt(max(1, len(terms)))
        if not weights and not recent_creators:
            return candidates

        def score(candidate):
            terms = features[candidate.video_id]
            return sum(max(-4, min(4, weights[term])) * importance
                       for term, importance in terms.items()) / math.sqrt(max(1, len(terms)))

        fresh = [item for item in candidates if item.video_id not in recent]
        repeats = [item for item in candidates if item.video_id in recent]
        # Keep one in four slots in the discovery order so the feed can learn new interests.
        ranked = sorted(fresh, key=score, reverse=True)
        if recent_creators:
            ranked[:5] = sorted(ranked[:5], key=lambda item: recent_creators.count(item.channel.casefold()))
        if not explore:
            return ranked + repeats
        remaining = {item.video_id for item in fresh}
        discovery = iter(fresh)
        preferred = iter(ranked)
        result = []
        for index in range(len(fresh)):
            order = discovery if index % 4 == 3 else preferred
            item = next(candidate for candidate in order if candidate.video_id in remaining)
            remaining.remove(item.video_id)
            result.append(item)
        return result + repeats
