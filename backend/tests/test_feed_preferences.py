import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from src.feed_preferences import FeedPreferences
from src.models import CandidateSignals, VideoCandidate


def clip(video_id, title, channel):
    return VideoCandidate(video_id, title, channel, 20, CandidateSignals(), {})


class FeedPreferencesTests(unittest.TestCase):
    def test_learns_locally_and_keeps_discovery_slot_and_repeats(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prefs.sqlite3"
            profile = FeedPreferences(path)
            watched = clip("watch", "Miata canyon", "Road Lab")
            skipped = clip("skip", "Truck review", "Truck Lab")
            profile.rank([watched, skipped], set())
            profile.playback("watch", "ended", 20)
            profile.playback("skip", "skipped", 1)
            profile.learn("watch", "like", 2)

            reopened = FeedPreferences(path)
            truck = clip("truck", "Truck review", "Truck Lab")
            unknown = clip("unknown", "Motorcycle build", "Roadside")
            favorites = [clip(str(i), "Miata canyon drive", "Road Lab") for i in range(4)]
            candidates = [truck, unknown, *favorites, watched]
            ranked = reopened.rank(candidates, {"watch"})
            self.assertEqual(ranked[:3], favorites[:3])
            self.assertEqual(ranked[3], truck)
            self.assertEqual(ranked[-1], watched)

            reopened.clear()
            self.assertEqual(reopened.rank(candidates, {"watch"}), candidates)

    def test_watch_seconds_are_persisted_and_likes_only_seed_this_run(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prefs.sqlite3"
            profile = FeedPreferences(path)
            viewed = clip("viewed", "Miata garage", "Tuner Lab")
            profile.rank([viewed], set())
            profile.playback("viewed", "left", 13.5)
            with closing(sqlite3.connect(path)) as connection:
                self.assertEqual(connection.execute("SELECT seconds, duration FROM watch_time").fetchone(), (13.5, 20))

            outsider = clip("neutral", "Art drawing", "Workshop")
            seed = clip("liked", "Jazz improvisation", "Jazz Studio")
            match = clip("match", "Jazz piano", "Jazz Studio")
            self.assertEqual(profile.set_like_seeds([seed]), 1)
            self.assertEqual(profile.rank([outsider, match], set())[0], match)
            self.assertEqual(FeedPreferences(path).rank([outsider, match], set())[0], outsider)
            profile.forget_like_seed(seed.video_id)
            self.assertEqual(profile.rank([outsider, match], set())[0], outsider)
