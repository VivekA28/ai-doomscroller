import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.models import CandidateSignals, VideoCandidate
from src.short_detector import is_short_candidate


def make_candidate(duration_seconds, published_at=None):
    return VideoCandidate(
        video_id="abcdefghijk",
        title="Test video",
        channel="Test channel",
        duration_seconds=duration_seconds,
        signals=CandidateSignals(duration_score=None, text_score=None),
        metadata={"snippet": {"publishedAt": published_at}},
    )


class IsShortCandidateTests(unittest.TestCase):
    def test_up_to_60_seconds_does_not_require_published_date(self):
        self.assertTrue(is_short_candidate(make_candidate(60)))

    def test_61_seconds_before_policy_cutoff_is_rejected(self):
        self.assertFalse(
            is_short_candidate(make_candidate(61, "2024-10-14T23:59:59Z"))
        )

    def test_61_seconds_on_policy_cutoff_is_review_candidate(self):
        self.assertTrue(
            is_short_candidate(make_candidate(61, "2024-10-15T00:00:00Z"))
        )

    def test_180_seconds_on_policy_cutoff_is_review_candidate(self):
        self.assertTrue(
            is_short_candidate(make_candidate(180, "2024-10-15T12:00:00Z"))
        )

    def test_over_180_seconds_is_rejected(self):
        self.assertFalse(
            is_short_candidate(make_candidate(181, "2026-12-02T12:00:00Z"))
        )

    def test_missing_date_rejects_video_over_60_seconds(self):
        self.assertFalse(is_short_candidate(make_candidate(61)))

    def test_invalid_date_rejects_video_over_60_seconds(self):
        self.assertFalse(is_short_candidate(make_candidate(61, "not-a-date")))

    def test_timezone_offset_is_normalized_before_comparison(self):
        self.assertTrue(
            is_short_candidate(make_candidate(61, "2024-10-15T05:30:00+05:30"))
        )

    def test_zero_duration_is_rejected(self):
        self.assertFalse(is_short_candidate(make_candidate(0)))

    def test_unknown_duration_is_rejected(self):
        self.assertFalse(is_short_candidate(make_candidate(None)))


if __name__ == "__main__":
    unittest.main()
