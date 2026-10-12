import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.provider_clients import (
    GeminiClient,
    GroqClient,
    OpenRouterFreeClient,
    ProviderCallError,
)
from src.resilient_planner import ResilientPlanner, build_resilient_planner
from src.planner import PlannerError


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.ok = 200 <= status_code < 300

    def json(self):
        return self._payload


class FakePlanner:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.sessions = []
        self.calls = 0

    def set_session(self, session):
        self.sessions.append(session)

    def decide(self, observation):
        self.calls += 1
        item = self.outcomes.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class FakeLocalPlanner(FakePlanner):
    pass


class ProviderClientTests(unittest.TestCase):
    @patch("src.provider_clients.requests.post")
    def test_gemini_client_extracts_text_and_uses_json_mode(self, post):
        post.return_value = FakeResponse({
            "candidates": [{"content": {"parts": [{"text": '{"action":"stop","value":null}'}]}}]
        })
        client = GeminiClient(api_key="test-key")

        text = client.complete("Choose an action", {"topic": "JDM"})

        self.assertEqual(text, '{"action":"stop","value":null}')
        self.assertEqual(post.call_args.args[0], client.endpoint_template.format(model=client.model))
        self.assertEqual(post.call_args.kwargs["headers"]["x-goog-api-key"], "test-key")
        self.assertEqual(post.call_args.kwargs["json"]["generationConfig"]["responseMimeType"], "application/json")

    @patch("src.provider_clients.requests.post")
    def test_gemini_quota_exhaustion_marks_provider_disabled(self, post):
        post.return_value = FakeResponse({"error": {"status": "RESOURCE_EXHAUSTED", "message": "quota reached"}}, 429)
        client = GeminiClient(api_key="test-key")

        with self.assertRaises(ProviderCallError) as raised:
            client.complete("Choose an action", {})

        self.assertTrue(raised.exception.disable_provider)
        self.assertEqual(raised.exception.status_code, 429)

    @patch("src.provider_clients.requests.post")
    def test_groq_client_uses_configured_free_plan_model(self, post):
        post.return_value = FakeResponse({
            "choices": [{"message": {"content": '{"action":"wait","value":null}'}}]
        })
        client = GroqClient(api_key="test-key")

        text = client.complete("Choose an action", {"topic": "JDM"})

        self.assertEqual(text, '{"action":"wait","value":null}')
        self.assertEqual(post.call_args.args[0], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "openai/gpt-oss-20b")

    @patch("src.provider_clients.requests.post")
    def test_openrouter_always_uses_free_router(self, post):
        post.return_value = FakeResponse({
            "choices": [{"message": {"content": '{"action":"stop","value":null}'}}]
        })
        client = OpenRouterFreeClient(api_key="test-key", model="paid/model-name")

        client.complete("Choose an action", {})

        self.assertEqual(post.call_args.kwargs["json"]["model"], "openrouter/free")
        self.assertEqual(post.call_args.args[0], "https://openrouter.ai/api/v1/chat/completions")


class FallbackPlannerTests(unittest.TestCase):
    def test_quota_exhaustion_disables_provider_and_uses_next(self):
        gemini = FakePlanner([ProviderCallError("Gemini", "quota", disable_provider=True)])
        groq = FakePlanner(["groq-action", "groq-action-2"])
        local = FakeLocalPlanner(["local-action"])
        events = []
        planner = ResilientPlanner(
            [("Gemini", gemini), ("Groq", groq)],
            local_planner=local,
            on_event=events.append,
        )

        first = planner.decide(object())
        second = planner.decide(object())

        self.assertEqual(first, "groq-action")
        self.assertEqual(second, "groq-action-2")
        self.assertEqual(gemini.calls, 1)
        self.assertEqual(groq.calls, 2)
        self.assertIn("quota", planner._disabled["Gemini"])
        self.assertTrue(any(event["provider"] == "Gemini" for event in events))

    def test_transient_network_error_does_not_disable_provider(self):
        gemini = FakePlanner([
            ProviderCallError("Gemini", "network timeout", disable_provider=False),
            "gemini-action",
        ])
        groq = FakePlanner(["groq-action"])
        planner = ResilientPlanner([("Gemini", gemini), ("Groq", groq)], local_planner=FakeLocalPlanner(["local"]))

        self.assertEqual(planner.decide(object()), "groq-action")
        self.assertEqual(planner.decide(object()), "gemini-action")
        self.assertNotIn("Gemini", planner._disabled)

    def test_planner_validation_error_falls_through_without_disabling_provider(self):
        gemini = FakePlanner([PlannerError("invalid action"), "gemini-action"])
        groq = FakePlanner(["groq-action"])
        planner = ResilientPlanner([("Gemini", gemini), ("Groq", groq)], local_planner=FakeLocalPlanner(["local"]))

        self.assertEqual(planner.decide(object()), "groq-action")
        self.assertNotIn("Gemini", planner._disabled)
        self.assertEqual(planner.decide(object()), "gemini-action")

    def test_all_failed_providers_fall_back_to_local_planner(self):
        gemini = FakePlanner([ProviderCallError("Gemini", "quota", disable_provider=True)])
        groq = FakePlanner([ProviderCallError("Groq", "quota", disable_provider=True)])
        local = FakeLocalPlanner(["local-action"])
        planner = ResilientPlanner([("Gemini", gemini), ("Groq", groq)], local_planner=local)

        self.assertEqual(planner.decide(object()), "local-action")
        self.assertEqual(planner.last_provider, "local")

    def test_session_is_propagated_to_remote_and_local_planners(self):
        gemini = FakePlanner(["action"])
        local = FakeLocalPlanner(["local"])
        planner = ResilientPlanner([("Gemini", gemini)], local_planner=local)
        session = object()

        planner.set_session(session)

        self.assertEqual(gemini.sessions, [session])
        self.assertEqual(local.sessions, [session])

    def test_auto_mode_without_provider_keys_uses_local_planner(self):
        planner = build_resilient_planner("auto", environ={})

        self.assertEqual(planner.providers, [])
        self.assertEqual(planner.last_provider, None)

    def test_auto_mode_orders_configured_providers_and_excludes_openai(self):
        planner = build_resilient_planner("auto", environ={
            "GEMINI_API_KEY": "g-test",
            "GROQ_API_KEY": "q-test",
            "OPENROUTER_API_KEY": "or-test",
            "OPENAI_API_KEY": "must-not-be-used",
        })

        self.assertEqual(
            [name for name, _ in planner.providers],
            ["Gemini", "Groq", "OpenRouter free"],
        )
        self.assertEqual(planner.providers[2][1].llm.model, "openrouter/free")

    def test_provider_specific_mode_requires_its_key(self):
        with self.assertRaisesRegex(ValueError, "GROQ_API_KEY"):
            build_resilient_planner("groq", environ={})


if __name__ == "__main__":
    unittest.main()
