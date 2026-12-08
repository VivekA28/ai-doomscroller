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
        self._candidates: OrderedDict[str, tuple[dict[str, float], int | None]] = OrderedDict()
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS feedback (
                    video TEXT, signal TEXT, features TEXT, weight REAL, at REAL,
                    PRIMARY KEY (video, signal)
                )
            """)
            connection.execute("DELETE FROM feedback WHERE at < ?", (time.time() - _RETENTION,))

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

    def playback(self, video: str, state: str, current_time) -> None:
        with self._lock:
            details = self._candidates.get(video)
        if details is None:
            return
        duration = details[1]
        if state == "ended":
            self.learn(video, "watch", 1.0)
        elif state == "skipped" and isinstance(current_time, (int, float)) and math.isfinite(current_time):
            weight = -1.0 if current_time <= 3 else (0.4 if duration and current_time >= 0.75 * duration else 0.0)
            self.learn(video, "watch", weight)

    def clear(self) -> None:
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("DELETE FROM feedback")

    def rank(self, candidates: list[VideoCandidate], recent: set[str]) -> list[VideoCandidate]:
        features = {candidate.video_id: self._features(candidate) for candidate in candidates}
        with self._lock:
            for candidate in candidates:
                self._candidates[candidate.video_id] = (features[candidate.video_id], candidate.duration_seconds)
                self._candidates.move_to_end(candidate.video_id)
            while len(self._candidates) > 1000:
                self._candidates.popitem(last=False)

        now = time.time()
        weights: dict[str, float] = defaultdict(float)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("DELETE FROM feedback WHERE at < ?", (now - _RETENTION,))
            rows = connection.execute("SELECT features, weight, at FROM feedback ORDER BY at DESC LIMIT 1000")
            for terms, weight, at in rows:
                terms = json.loads(terms)
                decay = 0.5 ** (max(0, now - at) / (14 * _DAY))
                for term, importance in terms.items():
                    weights[term] += weight * decay * importance / math.sqrt(max(1, len(terms)))
        if not weights:
            return candidates

        def score(candidate):
            terms = features[candidate.video_id]
            return sum(max(-4, min(4, weights[term])) * importance
                       for term, importance in terms.items()) / math.sqrt(max(1, len(terms)))

        fresh = [item for item in candidates if item.video_id not in recent]
        repeats = [item for item in candidates if item.video_id in recent]
        # Keep one in four slots in the discovery order so the feed can learn new interests.
        ranked = sorted(fresh, key=score, reverse=True)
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
