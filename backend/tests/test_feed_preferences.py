import json
import sqlite3
import time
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

    def test_unplayed_skips_do_not_train_and_old_zero_samples_are_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prefs.sqlite3"
            profile = FeedPreferences(path)
            unloaded = clip("unloaded", "Drift race", "Track")
            profile.rank([unloaded], set())
            profile.playback("unloaded", "skipped", 0)
            with closing(sqlite3.connect(path)) as connection, connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM feedback").fetchone(), (0,))
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM watch_time").fetchone(), (0,))
                now = time.time()
                connection.execute("INSERT INTO watch_time VALUES (?, 0, 20, ?)", ("unloaded", now))
                connection.execute("INSERT INTO feedback VALUES (?, 'watch', ?, -1, ?)",
                                   ("unloaded", json.dumps({"channel:track": 2}), now))
                connection.execute("INSERT INTO feedback VALUES (?, 'like', ?, 2, ?)",
                                   ("unloaded", json.dumps({"channel:track": 2}), now))

            FeedPreferences(path)
            with closing(sqlite3.connect(path)) as connection:
                self.assertEqual(connection.execute("SELECT signal FROM feedback").fetchall(), [("like",)])
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM watch_time").fetchone(), (0,))

    def test_playlist_count_does_not_multiply_the_save_signal(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = FeedPreferences(Path(directory) / "prefs.sqlite3")
            saved = clip("saved", "Jazz session", "Music Lab")
            favorite = clip("favorite", "Miata build", "Car Lab")
            profile.rank([saved, favorite], set())
            for playlist in ("one", "two", "three"):
                profile.learn("saved", f"save:{playlist}", 2.5)
            profile.learn("favorite", "like", 2)
            profile.playback("favorite", "ended", 20)
            jazz = clip("jazz", "Jazz session", "Music Lab")
            miata = clip("miata", "Miata build", "Car Lab")
            candidates = [jazz, miata]
            self.assertEqual(profile.rank(candidates, set()), [miata, jazz])

            profile.learn("saved", "save:one", 0)
            profile.learn("favorite", "like", 0)
            profile.playback("favorite", "skipped", 1)
            self.assertEqual(profile.rank(candidates, set()), [jazz, miata])

    def test_creator_discovery_never_promotes_a_repeat_ahead_of_fresh_clips(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = FeedPreferences(Path(directory) / "prefs.sqlite3")
            repeat = clip("repeat", "Repeat", "Another Studio")
            familiar = clip("fresh-familiar", "Fresh", "Seen Studio")
            unfamiliar = clip("fresh-unfamiliar", "New", "New Studio")
            profile.set_history_seeds([repeat])
            ranked = profile.rank([repeat, familiar, unfamiliar], set(),
                                  explore=False, recent_creators=("seen studio",))
            self.assertEqual(ranked, [unfamiliar, familiar, repeat])
