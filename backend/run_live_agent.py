"""Run Doomscroller using free-tier provider failover with a local fallback.

Run from backend/:
    python run_live_agent.py --planner auto --max-steps 8

The .env file is loaded relative to this file. Only YOUTUBE_API_KEY is
required to run local mode. Remote LLM providers are optional.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import time
import webbrowser
from itertools import cycle
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

from src.agent import Agent
from src.agent_action import ActionType, AgentAction
from src.browser_youtube_session import BrowserYouTubeSession, RefillPlanner
from src.candidate_pipeline import CandidatePipeline
from src.executor import ActionExecutor
from src.feed_preferences import FeedPreferences
from src.local_player_bridge import LocalPlayerBridge
from src.quota import QuotaTracker
from src.resilient_planner import build_resilient_planner
from src.topic_relevance import is_session_topic_match, is_topic_relevant
from src.youtube_account import AccountError, YouTubeAccount
from src.youtube_adapter import YouTubeAdapter
from src.youtube_credentials import open_vault
from src.youtube_client import YouTubeClient
from src.live_youtube_adapter import LiveYouTubeAdapter


def print_agent_event(event: dict) -> None:
    outcome = "OK" if event.get("success") else "FAILED"
    value = f" ({event['value']})" if event.get("value") else ""
    print(
        f"[agent {outcome}] {event.get('action', '?')}{value}"
        f" -> {event.get('state', '?')}: {event.get('message', '')}",
        flush=True,
    )


def print_planner_event(event: dict[str, str]) -> None:
    print(
        f"[planner] {event.get('event', 'status')}: "
        f"{event.get('provider', '?')} — {event.get('message', '')}",
        flush=True,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Doomscroller with provider failover")
    parser.add_argument(
        "--planner",
        choices=("auto", "gemini", "groq", "openrouter", "local"),
        default="auto",
        help="auto tries configured free providers then local; default: auto",
    )
    parser.add_argument(
        "--max-steps", type=int,
        help="optional action limit (terminal defaults to 8; browser defaults to continuous)",
    )
    parser.add_argument(
        "--browser-session", action="store_true",
        help="start and control auto-advancing sessions from the browser",
    )
    parser.add_argument(
        "--auto-advance", action="store_true",
        help="wait for each video to end before choosing the next action",
    )
    parser.add_argument(
        "--port", type=int, default=0,
        help="loopback port to bind (default: 0 for an OS-assigned port)",
    )
    args = parser.parse_args()
    if args.max_steps is not None and args.max_steps < 1:
        parser.error("--max-steps must be positive")
    if not args.browser_session:
        if args.max_steps is None:
            args.max_steps = 8
        elif args.max_steps > 50:
            parser.error("terminal --max-steps must be between 1 and 50")
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    return args


def main() -> int:
    args = parse_args()
    if not os.getenv("YOUTUBE_API_KEY"):
        print(
            "Missing YOUTUBE_API_KEY. Add it to backend/.env. "
            "No OpenAI key is required."
        )
        return 2

    if not args.browser_session:
        topic = input("What topic should Doomscroller explore? ").strip()
        if not topic:
            print("No topic entered; exiting without starting the player.")
            return 2

    bridge = LocalPlayerBridge(
        port=args.port, auto_advance=args.auto_advance or args.browser_session
    )

    search_orders = cycle(("relevance", "date", "viewCount"))
    search_order = search_orders.__next__ if args.browser_session else None
    browser_quota = QuotaTracker() if args.browser_session else None

    def make_run():
        pipeline = CandidatePipeline(
            YouTubeClient(quota_tracker=browser_quota, search_order=search_order),
            recent_video_ids=bridge.recent_video_ids if args.browser_session else None,
            paginate=args.browser_session,
            rank_candidates=bridge.rank_candidates if bridge.preferences is not None else None,
            topic_filter=is_session_topic_match if args.browser_session else is_topic_relevant,
        )
        discovery = YouTubeAdapter(pipeline)
        adapter = LiveYouTubeAdapter(
            discovery, bridge,
            rank_upcoming=bridge.rank_upcoming if bridge.preferences is not None and args.planner == "local" else None,
            prepare_next=bridge.prepare_next if args.browser_session and args.planner == "local" else None,
        )
        planner = build_resilient_planner(args.planner, on_event=print_planner_event)
        if args.browser_session:
            planner = RefillPlanner(planner, pipeline.has_next_page)
        return Agent(adapter), planner

    if args.browser_session:
        bridge.browser_session = BrowserYouTubeSession(bridge, make_run, args.max_steps)
        if os.getenv("DOOMSCROLLER_PERSONALIZE") != "0":
            state_dir = Path(os.getenv("XDG_STATE_HOME") or (Path.home() / ".local/state"))
            try:
                bridge.preferences = FeedPreferences(state_dir / "doomscroller" / "shorts.sqlite3")
                bridge.preference_video_lookup = YouTubeClient(quota_tracker=browser_quota).get_videos
            except (OSError, sqlite3.Error):
                print("Could not open the local preferences database. Personalization is off.", flush=True)
        vault = open_vault()
        remembered = None
        if vault:
            try:
                saved = vault.load()
                remembered = saved if isinstance(saved, dict) else None
            except Exception:
                vault = None
        bridge.youtube_vault = vault
        if vault is None:
            print("No usable system keyring. YouTube sign-in will be session-only.", flush=True)
        oauth_config = os.getenv("YOUTUBE_OAUTH_CLIENT_FILE")
        if not oauth_config and remembered:
            oauth_config = {"installed": remembered}
        if oauth_config:
            try:
                bridge.youtube_account = YouTubeAccount(oauth_config, vault=vault, remembered=remembered)
            except AccountError as error:
                print(error, flush=True)

    try:
        player_url = bridge.start()
        print(f"Visible player: {player_url}")
        print("Opening the player in your browser…")
        webbrowser.open(player_url)

        if args.browser_session:
            print("Enter a topic in the browser. Press Ctrl+C to stop the server.")
            while True:
                time.sleep(1)

        agent, planner = make_run()
        executor = ActionExecutor(agent, event_sink=print_agent_event)

        print(f"Starting supervised agent run for: {topic!r}")
        print("LLM order: Gemini -> Groq -> OpenRouter free -> local planner.")
        print("A provider is skipped for this run after quota/auth/model errors.")
        print("Playback may require clicking Play in the visible browser.")
        if args.auto_advance:
            print("Click Enable playback for this session. The agent waits for each video to finish.")

        agent.run(
            planner,
            AgentAction(ActionType.SEARCH, topic),
            max_steps=args.max_steps,
            executor=executor,
        )
        print(f"Agent run ended in state: {agent.get_state().value}")
        if agent.get_observation() is not None:
            observation = agent.get_observation()
            print(f"Current player item: {observation.current_item_id}")
            print(f"Candidates in current observation: {len(observation.candidates)}")
        print("Player server remains open. Press Ctrl+C to stop.")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping Doomscroller…")
    finally:
        if bridge.browser_session is not None:
            bridge.browser_session.stop()
        bridge.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
