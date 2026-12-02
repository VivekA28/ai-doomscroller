import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.candidate_pipeline import CandidatePipeline
from src.quota import QuotaTracker
from src.topic_relevance import infer_topic_profile, is_topic_relevant
from src.youtube_client import YouTubeClient


class FakeResponse:
    ok = True
    text = ""
    def __init__(self, payload): self.payload = payload
    def json(self): return self.payload


class FakeHTTP:
    def __init__(self): self.calls = []
    def get(self, url, *, params, timeout):
        self.calls.append(dict(params))
        return FakeResponse({"items": []})


def video(video_id, title, *, duration="PT30S", category="2", description="", tags=None):
    return {
        "id": video_id,
        "snippet": {
            "title": title,
            "channelTitle": "Test channel",
            "description": description,
            "tags": tags or [],
            "categoryId": category,
        },
        "contentDetails": {"duration": duration},
        "statistics": {},
    }


class FakeYouTube:
    def __init__(self, details):
        self.details = details
        self.search_calls = []
        self.quota = QuotaTracker()
    def search_shorts(self, query, *, max_results=10):
        self.search_calls.append((query, max_results))
        return {"items": [{"id": {"videoId": item["id"]}} for item in self.details]}
    def search_videos(self, query, *, max_results=10):
        self.search_calls.append((query, max_results))
        return {"items": [{"id": {"videoId": item["id"]}} for item in self.details]}
    def get_videos(self, video_ids):
        wanted = set(video_ids)
        return {"items": [item for item in self.details if item["id"] in wanted]}


class ShortsRelevanceTests(unittest.TestCase):
    def test_cars_infers_automotive_profile(self):
        profile = infer_topic_profile("Cars")
        self.assertIsNotNone(profile)
        self.assertEqual(profile.video_category_id, "2")

    def test_explicit_toy_query_does_not_force_automotive_profile(self):
        self.assertIsNone(infer_topic_profile("toy cars for kids"))

    def test_search_adds_category_and_negative_query_terms(self):
        client = YouTubeClient(api_key="unit-test", quota_tracker=QuotaTracker())
        http = FakeHTTP()
        client.session = http
        client.search_shorts("Cars", max_results=12)
        params = http.calls[0]
        self.assertEqual(params["videoCategoryId"], "2")
        self.assertEqual(params["videoDuration"], "short")
        self.assertEqual(params["videoEmbeddable"], "true")
        self.assertIn("#Shorts", params["q"])
        self.assertIn("-toys", params["q"])

    def test_rejects_toy_and_children_metadata_even_in_auto_category(self):
        item = video("id000000001", "Cars toys playset #Shorts", tags=["cars", "shorts"])
        self.assertFalse(is_topic_relevant(item, "Cars"))

    def test_rejects_ambiguous_cars_only_when_category_is_not_automotive(self):
        item = video("id000000002", "Cars #Shorts", category="24")
        self.assertFalse(is_topic_relevant(item, "Cars"))

    def test_accepts_auto_category_car_video(self):
        item = video("id000000003", "Cars #Shorts", category="2")
        self.assertTrue(is_topic_relevant(item, "Cars"))

    def test_accepts_non_auto_category_if_specific_auto_terms_match(self):
        item = video("id000000004", "BMW M4 drift edit #Shorts", category="22")
        self.assertTrue(is_topic_relevant(item, "Cars"))

    def test_pipeline_excludes_toy_results_and_keeps_relevant_car_shorts(self):
        details = [
            video("id000000005", "Toy cars for kids #Shorts", category="2", tags=["shorts"]),
            video("id000000006", "BMW M4 drift edit #Shorts", category="22", tags=["shorts"]),
            video("id000000007", "Porsche GT3 #Shorts", category="2", tags=["shorts"]),
            video("id000000008", "Cars cartoon playset #Shorts", category="1", tags=["shorts"]),
            video("id000000009", "Hot Wheels collection #Shorts", category="2", tags=["shorts"]),
        ]
        pipeline = CandidatePipeline(FakeYouTube(details))
        found = pipeline.search("Cars")
        self.assertEqual(
            {candidate.video_id for candidate in found},
            {"id000000006", "id000000007"},
        )
        self.assertEqual(pipeline.last_search_report["topic_relevant"], 2)


if __name__ == "__main__":
    unittest.main()
