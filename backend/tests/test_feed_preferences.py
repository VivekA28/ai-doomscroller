import tempfile
import unittest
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
