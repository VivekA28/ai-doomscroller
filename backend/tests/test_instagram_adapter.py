import unittest
from unittest.mock import Mock

from src.agent_action import ActionType
from src.instagram_adapter import InstagramAdapter
from src.instagram_oembed import ReelEmbed, ReelUnavailableError
from src.models import CandidateSignals, VideoCandidate
from src.platform_adapter import (
    AdapterInfrastructureError,
    AdapterRateLimitError,
    PlaybackStatus,
    UnsupportedOperationError,
)


class InstagramAdapterTests(unittest.TestCase):
    def setUp(self):
        self.items = [
            VideoCandidate(
                item_id, item_id, "", None, CandidateSignals(),
                {"canonical_url": f"https://www.instagram.com/reel/{item_id}/"},
            )
            for item_id in ("first", "second", "third")
        ]
        self.discover = Mock(return_value=self.items)
        self.fetch = Mock(side_effect=lambda url: ReelEmbed(url, "<blockquote></blockquote>"))
        self.adapter = InstagramAdapter(self.discover, self.fetch)

    def test_search_only_populates_queue_and_next_follows_selection(self):
        self.assertEqual(self.adapter.search("cars"), self.items)
        self.fetch.assert_not_called()
        self.assertFalse(self.adapter.can_advance)
        self.assertIsNone(self.adapter.current_item)
        self.assertEqual(self.adapter.open("second"), self.items[1])
        self.assertEqual(self.adapter.scroll(), self.items[2])
        self.assertEqual(
            [call.args[0] for call in self.fetch.call_args_list],
            [item.metadata["canonical_url"] for item in self.items[1:]],
        )
        self.assertEqual(
            [action.type for action in self.adapter.session.action_history],
            [ActionType.SEARCH, ActionType.OPEN, ActionType.SCROLL],
        )

    def test_unavailable_reels_are_skipped_and_remembered_across_searches(self):
        self.adapter.search("cars")
        self.fetch.side_effect = [
            ReelUnavailableError(),
            ReelEmbed(self.items[1].metadata["canonical_url"], "<blockquote></blockquote>"),
        ]
        outcome = self.adapter.open_with_outcome("first")
        self.assertEqual(outcome.status, PlaybackStatus.OPENED)
        self.assertEqual(outcome.item, self.items[1])
        self.assertEqual(outcome.unavailable_item_ids, {"first"})
        self.adapter.search("space")
        self.fetch.reset_mock(side_effect=True)
        self.fetch.return_value = ReelEmbed(self.items[2].metadata["canonical_url"], "<div></div>")
        self.assertEqual(self.adapter.open("first"), self.items[2])
        self.fetch.assert_called_once_with(self.items[2].metadata["canonical_url"])
        self.assertEqual(self.adapter.session.unavailable_item_ids, {"first"})

    def test_provider_error_preserves_current_embed_and_retries_failed_item(self):
        self.adapter.search("cars")
        self.adapter.open("first")
        previous_embed = self.adapter.current_embed
        error = AdapterRateLimitError("Rate limited")
        self.fetch.side_effect = [ReelUnavailableError(), error, ReelEmbed("third", "<div></div>")]

        outcome = self.adapter.scroll_with_outcome()
        self.assertEqual(outcome.status, PlaybackStatus.PLATFORM_FAILURE)
        self.assertIs(outcome.error, error)
        self.assertEqual(outcome.unavailable_item_ids, {"second"})
        self.assertEqual(self.adapter.session.unavailable_item_ids, {"second"})
        self.assertIs(self.adapter.current_embed, previous_embed)
        self.assertEqual(self.adapter.current_item, self.items[0])
        self.assertEqual(self.adapter.scroll(), self.items[2])
        self.assertEqual(
            [call.args[0] for call in self.fetch.call_args_list[-2:]],
            [self.items[2].metadata["canonical_url"]] * 2,
        )

    def test_exhaustion_preserves_last_selection_and_does_not_wrap(self):
        self.adapter.search("cars")
        self.adapter.open("second")
        self.fetch.side_effect = ReelUnavailableError
        outcome = self.adapter.scroll_with_outcome()
        self.assertEqual(outcome.status, PlaybackStatus.QUEUE_EXHAUSTED)
        self.assertEqual(outcome.unavailable_item_ids, {"third"})
        self.assertEqual(self.adapter.current_item, self.items[1])
        self.assertFalse(self.adapter.can_advance)
        self.fetch.reset_mock()
        self.assertIsNone(self.adapter.scroll())
        self.fetch.assert_not_called()

    def test_unknown_selection_and_scroll_before_open_send_no_embed_request(self):
        self.adapter.search("cars")
        with self.assertRaises(UnsupportedOperationError):
            self.adapter.open("unknown")
        with self.assertRaises(UnsupportedOperationError):
            self.adapter.scroll()
        self.fetch.assert_not_called()

    def test_discovery_provider_failure_preserves_queue_and_topic(self):
        self.adapter.search("cars")
        self.adapter.open("first")
        self.discover.side_effect = AdapterInfrastructureError("Brave failed")
        with self.assertRaises(AdapterInfrastructureError):
            self.adapter.search("space")
        self.assertEqual(self.adapter.session.current_topic, "cars")
        self.assertEqual(self.adapter.queue, tuple(self.items))
        self.assertEqual(self.adapter.current_item, self.items[0])
