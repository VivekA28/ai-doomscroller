# AI Doomscroller --- Project Progress

## 0. Project Vision

Build a full-fledged AI agent that can autonomously doomscroll
short-form video content based on a user-provided keyword/topic.

Example:

> User: `JDM`

The agent should:

1.  Open a supported short-form content platform through an
    allowed/authorized interface.
2.  Search or navigate toward the requested topic.
3.  Observe the currently displayed short/video.
4.  Determine whether it is relevant to the user's goal.
5.  Scroll/navigate to the next item.
6.  Explore related topics when useful.
7.  Maintain session memory so it does not repeatedly explore the same
    things.
8.  Continue autonomously until paused/stopped.
9.  Show the entire process live so the user can watch the agent
    doomscrolling.
10. Provide controls such as Start, Pause, Resume, Stop, and Change
    Topic.

### Core principle

The agent should behave like a normal user navigating a permitted
interface, but **must not bypass authentication, CAPTCHAs, rate limits,
anti-bot protections, access controls, or platform restrictions**.

The project should use official APIs, permitted browser/UI automation,
or other authorized mechanisms wherever required.

------------------------------------------------------------------------

# 1. Product Concept

``` text
                    USER
                     |
              "doomscroll JDM"
                     |
                     v
              +--------------+
              |  AI AGENT    |
              +------+-------+
                     |
          +----------+----------+
          |          |          |
          v          v          v
      Navigator   Observer    Memory
          |          |          |
          +----------+----------+
                     |
                     v
              LIVE PLATFORM UI
                     |
                     v
                 Short Video
                     |
                     v
                  Observe
                     |
                     v
              Agent Decision
                /        \
          Scroll          Explore
             |               |
             +-------+-------+
                     |
                     v
                   LOOP
```

The key difference from a normal recommender is that the agent is not
merely producing a list of recommendations.

**The agent is actively navigating a content environment and deciding
what to do next.**

------------------------------------------------------------------------

# 2. Example User Experience

User enters:

``` text
Topic: JDM
```

Agent starts:

``` text
🤖 Starting doomscroll session

🔎 Searching: JDM
👀 Inspecting video
🏷️ Detected: Nissan R34, JDM, car edit
✅ Relevant
⬇️ Scrolling

👀 Inspecting video
🏷️ Detected: Ferrari, supercar
⚠️ Weak relevance
⬇️ Scrolling

👀 Inspecting video
🏷️ Detected: RB26, Skyline
✅ Highly relevant
🧠 Related topic discovered: RB26

🔎 Exploring: RB26
⬇️ Scrolling
...
```

The user sees the actual content/navigation while the side panel shows
high-level agent activity.

Do **not** expose hidden chain-of-thought. Show concise action/status
explanations instead.

------------------------------------------------------------------------

# 3. High-Level Architecture

``` text
                         +----------------+
                         |      USER      |
                         +-------+--------+
                                 |
                                 v
                       +-------------------+
                       |   Web/Desktop UI  |
                       +---------+---------+
                                 |
                     Start / Pause / Stop
                                 |
                                 v
                       +-------------------+
                       |   Agent Manager   |
                       +---------+---------+
                                 |
                +----------------+----------------+
                |                |                |
                v                v                v
        +-------------+   +-------------+   +-------------+
        |   Planner   |   |   Observer  |   |   Memory    |
        +------+------+   +------+------+   +------+------+
               |                 |                 |
               v                 v                 v
        +-------------+   +-------------+   +-------------+
        |  Navigator  |   | Multimodal  |   | Session DB |
        | / Tool Use  |   | Understander|   | / Vector DB|
        +------+------+   +------+------+   +-------------+
               |
               v
        +-------------------+
        | Platform Adapter  |
        +---------+---------+
                  |
          +-------+-------+
          |               |
          v               v
      YouTube APIs   Instagram public-search +
      + IFrame        official public embeds
```

------------------------------------------------------------------------

# 4. Main Components

## 4.1 User Interface

Responsibilities:

-   Enter topic/keyword
-   Start session
-   Pause
-   Resume
-   Stop
-   Change topic
-   Show current video/page
-   Show agent status
-   Show discovered topics
-   Show session history
-   Show basic statistics

Initial UI can be a web application.

Possible stack:

-   Frontend: React/TypeScript
-   Backend: Python/FastAPI
-   Browser display: Playwright/browser integration where permitted

Do not commit to a framework until the platform feasibility stage is
complete.

------------------------------------------------------------------------

## 4.2 Agent Manager

The central controller.

Responsibilities:

-   Start/stop sessions
-   Maintain current state
-   Call the planner
-   Execute tools
-   Process observations
-   Maintain session context
-   Handle errors/timeouts
-   Enforce safety/platform constraints

Conceptual loop:

``` python
while session.running:

    observation = observe()

    decision = planner.decide(
        goal=session.goal,
        observation=observation,
        memory=session.memory
    )

    result = execute(decision)

    memory.update(observation, decision, result)
```

The actual implementation should use explicit state rather than an
uncontrolled infinite loop.

------------------------------------------------------------------------

# 5. Agent State Machine

Use a finite state machine instead of letting the LLM control
everything.

``` text
              +-------+
              | IDLE  |
              +---+---+
                  |
                START
                  |
                  v
             +---------+
             | SEARCH  |
             +----+----+
                  |
                  v
             +---------+
             | OBSERVE |
             +----+----+
                  |
            +-----+------+
            |            |
            v            v
        RELEVANT      IRRELEVANT
            |            |
            v            v
        EXPLORE       SCROLL
            |            |
            +-----+------+
                  |
                  v
             +---------+
             | OBSERVE |
             +---------+
                  |
             ... repeat
```

Additional states:

-   PAUSED
-   ERROR
-   AUTH_REQUIRED
-   RATE_LIMITED
-   STOPPED
-   SESSION_COMPLETE

------------------------------------------------------------------------

# 6. Planner / Decision Engine

The planner decides the next permitted action.

Possible actions:

``` text
SEARCH(topic)
SCROLL()
OPEN(item)
BACK()
EXPLORE(topic)
WAIT()
STOP()
```

Example:

``` json
{
  "action": "EXPLORE",
  "topic": "RB26",
  "reason": "Current content strongly relates to JDM and introduced RB26"
}
```

Keep action outputs structured and validated.

The LLM should **not** directly execute arbitrary browser commands.

------------------------------------------------------------------------

# 7. Observer

The observer converts the current UI/content into structured
information.

Potential inputs:

-   Visible text
-   Caption
-   Title
-   Creator/channel
-   Hashtags
-   Audio/song metadata where available
-   Video frames
-   Platform metadata
-   Current page state

Potential output:

``` json
{
  "topic_matches": ["JDM", "R34"],
  "entities": ["Nissan Skyline R34"],
  "content_type": "car_edit",
  "relevance": 0.94,
  "new_topics": ["RB26", "Tokyo drift"],
  "already_seen": false
}
```

Multimodal models can be used where visual understanding is required.

------------------------------------------------------------------------

# 8. Memory

Two levels:

## Session memory

Stores:

-   Videos/items encountered
-   Topics discovered
-   Searches performed
-   Actions taken
-   Relevance scores
-   Errors
-   Current exploration path

Example:

``` text
JDM
 ├── R34
 │    └── RB26
 ├── drifting
 └── Initial D
```

## Long-term memory

Optional later feature.

Could remember:

-   Frequently requested topics
-   User preferences
-   Topics the user repeatedly stops/starts
-   Preferred exploration depth

Do not build long-term personalization until the core agent works.

------------------------------------------------------------------------

# 9. Topic Exploration

This is one of the most important agent features.

Starting topic:

``` text
JDM
```

Agent discovers:

``` text
JDM
 |
 +-- R34
 |    +-- RB26
 |    +-- tuning
 |
 +-- drifting
 |    +-- Formula Drift
 |
 +-- Initial D
      +-- Eurobeat
```

The agent should balance:

``` text
70% direct relevance
20% related exploration
10% novelty
```

These percentages are initial hypotheses, not fixed requirements.

They should eventually be configurable and evaluated experimentally.

------------------------------------------------------------------------

# 10. Content Selection

The system should maintain a candidate/content representation.

Possible features:

``` text
text similarity
visual similarity
topic similarity
creator/channel
audio similarity
freshness
previously seen
session frequency
exploration value
```

Initially use simple rules + embeddings.

Later build an ML ranking model.

------------------------------------------------------------------------

# 11. Recommendation / Ranking Layer

Do not make the LLM responsible for every recommendation.

Long-term architecture:

``` text
Content
   |
   v
Feature extraction
   |
   v
Embedding + metadata
   |
   v
Candidate generation
   |
   v
Ranking model
   |
   v
Agent decision
```

The agent decides **what to explore/do**.

The ranking system helps determine **which available content is worth
prioritizing**.

------------------------------------------------------------------------

# 12. Platform Adapter Architecture

Do not hard-code Instagram/YouTube logic throughout the project.

Use adapters:

``` text
PlatformAdapter
|
+-- YouTubeAdapter
|
+-- InstagramAdapter
|
+-- FutureAdapter
```

Possible interface:

``` python
class PlatformAdapter:

    def search(self, query):
        pass

    def current_content(self):
        pass

    def next_content(self):
        pass

    def open_content(self, content_id):
        pass

    def get_metadata(self):
        pass
```

Actual methods will depend on what each platform officially permits.

------------------------------------------------------------------------

# 13. Platform Compliance Requirement

Before implementation of any real platform integration, document:

-   Official API availability
-   Authentication requirements
-   Permissions
-   Rate limits
-   Content access restrictions
-   Automation restrictions
-   Data storage/caching rules
-   Display/redistribution requirements
-   Terms applicable to the chosen integration

Never:

-   bypass CAPTCHAs
-   bypass rate limits
-   defeat anti-bot systems
-   evade authentication
-   steal session tokens/cookies
-   bypass access controls
-   build mechanisms specifically intended to evade platform detection

If a platform does not permit a required capability, redesign the
integration rather than circumventing it.

------------------------------------------------------------------------

# 14. Live Visualization

The user must be able to watch the agent operate.

Two possible architectures:

## Browser-view approach

``` text
Agent
  |
  v
Browser automation layer
  |
  v
Visible browser
  |
  +----> UI displays browser
```

## Remote browser stream

``` text
Agent Browser
      |
      v
Screen/frame stream
      |
      v
Frontend
      |
      v
User watches live
```

The second approach is preferable if we eventually deploy the system
remotely.

------------------------------------------------------------------------

# 15. Agent Activity Panel

Show high-level events:

``` text
23:41:03  🔎 Searching "JDM"
23:41:05  👀 Inspecting current video
23:41:07  ✅ Strong topic match
23:41:08  🧠 Discovered "RB26"
23:41:09  ⬇️ Scrolling
23:41:12  ❌ Low relevance
23:41:13  ⬇️ Scrolling
23:41:16  🔎 Exploring "RB26"
```

Do not display private chain-of-thought.

------------------------------------------------------------------------

# 16. Technology Roadmap and Current Completion

Status markers: `[x]` implemented/verified, `[-]` partially implemented or needs validation, `[ ]` not implemented.

## Phase 0 — Feasibility and platform boundaries

- [x] Review YouTube Data API and IFrame Player API capabilities.
- [x] Establish that `videoDuration=short` is not authoritative Shorts classification.
- [x] Review Instagram personal-account API constraints.
- [x] Identify public indexed-web search as the initial Instagram discovery route.
- [x] Identify Meta's tokenless oEmbed API as a way to display eligible public Instagram content.
- [x] Rule out native personalized Instagram Reels-feed automation for this personal-account version.
- [x] Record compliance boundaries: no scraping of logged-in feeds, credential collection, CAPTCHA bypass, anti-bot evasion, or access-control bypass.

## Phase 1 — Foundations

- [x] Python backend structure and Git repository.
- [x] Python 3.12 development environment and `.env` configuration.
- [x] YouTube API client and local quota accounting.
- [x] Structured agent actions and LLM planner integration.
- [x] Free-tier provider fallback: Gemini → Groq → OpenRouter free → local planner.
- [-] Logging and event reporting exist in parts of the backend; central configuration/observability remains.
- [ ] FastAPI application/API surface.
- [ ] Finished frontend/dashboard.

## Phase 2 — Agent core

- [x] Explicit finite-state agent and bounded planner/action loop.
- [x] `PlatformAdapter` interface and deterministic `ActionExecutor`.
- [x] In-memory `SessionState`, action history, searched topics, seen IDs, and discovered topics.
- [x] Structured action validation and planner output validation.
- [x] Error classification, unavailable-item planner filtering, and item-level recovery pass both locally (120 tests with P2 shared contract) and in baseline GitHub Actions (`f7a88c5`, run #17, 113 tests).
- [ ] Durable session persistence and restart/resume from saved state.
- [ ] Agent-level pause/resume controls and user-configurable stopping policies.

## Phase 3 — Platform integrations

- [x] YouTube Data API discovery and metadata enrichment.
- [x] YouTube short-form candidate heuristic and topic-relevance filtering.
- [x] YouTube `LiveYouTubeAdapter` and local IFrame player bridge.
- [x] Candidate-level recovery for YouTube player errors 100/101/150 passes locally and in baseline CI (`f7a88c5`, run #17, 113 tests).
- [-] 9:16 YouTube player viewport exists; it does not turn landscape video into a Short or reproduce YouTube's native Shorts feed.
- [x] Real YouTube browser validation for playback, auto-advance, and embed recovery completed locally.
- [x] P2 shared-contract CI passed on `d3b3a2a` ([GitHub Actions run #18](https://github.com/VivekA28/ai-doomscroller/actions/runs/47822122654), 120 tests).
- [ ] Platform-neutral content candidate model (preserve existing YouTube compatibility).
- [ ] Instagram public Reel discovery adapter using Brave Web Search API.
- [ ] Instagram official Meta oEmbed display adapter.
- [x] Unified adapter capability reporting (`AdapterCapabilities`), typed `PlaybackOutcome`, and adapter-boundary error translation implemented locally.

## Phase 4 — Content observation and understanding

- [-] YouTube title, channel, duration, description, tags/category metadata and basic relevance signals.
- [-] Instagram search-result title/snippet/URL metadata is planned; no Instagram implementation yet.
- [ ] Consistent normalized observation schema across platforms.
- [ ] Multimodal content understanding through a permitted, technically accessible media source.
- [ ] Topic/entity extraction, relevance confidence, and explanation labels.
- [ ] Clear separation between metadata-based inference and actual visual/audio observation.

## Phase 5 — Agentic topic exploration

- [x] `SEARCH`, `EXPLORE`, `OPEN`, `SCROLL`, `BACK`, `WAIT`, and `STOP` action vocabulary.
- [x] Session-level searched-topic and discovered-topic tracking.
- [-] Planner can choose related-topic exploration; quality and bounded exploration behavior need evaluation.
- [ ] Explicit topic graph with parent/child provenance and exploration depth.
- [ ] Novelty/diversity controls, exploration budget, and duplicate-rate controls.
- [ ] User-adjustable relevance versus novelty balance.

## Phase 6 — Retrieval and ranking

- [-] Initial deterministic candidate filters and metadata relevance logic.
- [ ] Shared candidate feature schema and embeddings where justified.
- [ ] Platform-aware candidate retrieval and ranking.
- [ ] Feedback signals and ranking evaluation.
- [ ] Personalization only with clear user consent and useful data.

## Phase 7 — Live user interface

- [x] Basic local YouTube player page and browser-to-agent command bridge.
- [x] Agent execution events printed through an event sink.
- [-] Manual player playback/pause/stop controls exist; they are not yet a unified agent session dashboard.
- [ ] Topic input, platform selection, Start/Pause/Resume/Stop and Change Topic dashboard.
- [ ] Candidate queue, current-item details, agent activity timeline and error surface.
- [ ] Exploration graph, history and session statistics.
- [ ] Instagram Reel embed view with original-post link and graceful unavailable states.

## Phase 8 — Memory and persistence

- [x] Deterministic in-memory session memory.
- [ ] Database-backed session and action history.
- [ ] Persisted candidate and topic provenance, with platform-aware identifiers.
- [ ] Optional semantic/vector memory after basic persistence is reliable.
- [ ] User-controlled retention, export and deletion.

## Phase 9 — Evaluation and reliability

- [x] Offline unit tests for the agent, planner, adapters, quota and provider fallback.
- [x] Full local backend suite passed all 120 tests (including planner, auto-advance, timed-out bridge command, and P2 shared-contract tests).
- [x] Architecture audit completed against the repository and the reference projects.
- [x] Real YouTube browser validation for playback, auto-advance, and error 150 recovery passed locally.
- [x] Green GitHub CI on baseline `f7a88c5` ([Backend tests run #17](https://github.com/VivekA28/ai-doomscroller/actions/runs/47817989690), 113 tests passed). P2 shared-contract CI passed on `d3b3a2a` ([GitHub Actions run #18](https://github.com/VivekA28/ai-doomscroller/actions/runs/47822122654), 120 tests).
- [ ] Instagram discovery and oEmbed smoke tests using eligible public posts.
- [ ] Evaluation for relevance, novelty, duplicates, exploration quality, latency, quotas, failures and user satisfaction.

## Phase 10 — Production readiness

- [ ] Secure deployment configuration and secret management.
- [ ] Authentication for Doomscroller users (separate from platform login where not needed).
- [ ] Observability, structured logs, health checks and graceful shutdown.
- [ ] Request budgets, rate-limit handling, retries and circuit breakers.
- [ ] Privacy/data-retention review and platform-specific compliance review.
- [ ] Installation instructions, operating documentation and support diagnostics.

------------------------------------------------------------------------

# 17. Repository Layout: Existing Code and Future Direction

The earlier architecture diagram is a **target concept**, not a description of the current file tree. The live repository is a flat Python package under `backend/src`; preserve that architecture while the next features are small. Do not perform a broad folder migration just to match this sketch.

## Existing implementation areas (verified in the latest inspected source)

```text
backend/
├── run_live_agent.py
├── player/
│   └── index.html
├── src/
│   ├── agent.py
│   ├── agent_action.py
│   ├── agent_state.py
│   ├── executor.py
│   ├── observation.py
│   ├── planner.py
│   ├── local_planner.py
│   ├── resilient_planner.py
│   ├── provider_clients.py
│   ├── platform_adapter.py
│   ├── models.py
│   ├── session_state.py
│   ├── youtube_client.py
│   ├── youtube_adapter.py
│   ├── live_youtube_adapter.py
│   ├── candidate_pipeline.py
│   ├── candidate_builder.py
│   ├── candidate_store.py
│   ├── short_detector.py
│   ├── topic_relevance.py
│   ├── quota.py
│   └── local_player_bridge.py
└── tests/
    ├── test_agent.py
    ├── test_executor.py
    ├── test_planner.py
    ├── test_session_state.py
    ├── test_live_youtube_adapter.py
    └── ...
```

## Likely additions for the Instagram Explorer (proposed, not implemented)

```text
backend/src/
├── brave_search_client.py
├── instagram_candidate_pipeline.py
├── instagram_oembed_client.py
├── instagram_explorer_adapter.py
└── local_explorer_bridge.py
backend/explorer/
└── index.html
backend/run_instagram_explorer.py
```

Before adding these files, first introduce a compatible platform-neutral content model. The current `PlatformAdapter` and `Agent` are typed around `VideoCandidate` and fields such as `video_id`, `channel` and `duration_seconds`. Instagram candidates need a canonical URL/shortcode and platform identifier. Preserve the existing YouTube code and tests while generalizing this contract.

------------------------------------------------------------------------

# 18. Development Rules

1.  Build one component at a time.
2.  Test every component independently.
3.  Do not introduce an agent framework before understanding the
    underlying loop.
4.  Keep platform-specific code isolated.
5.  Never hard-code credentials.
6.  Log agent actions.
7.  Keep LLM outputs structured.
8.  Validate every tool/action before execution.
9.  Never allow arbitrary LLM-generated browser commands to execute
    directly.
10. Design for platform compliance from the beginning.
11. Prefer simple deterministic logic where an LLM is unnecessary.
12. Measure the system instead of assuming it works.

------------------------------------------------------------------------

# 19. Definition of Done

The project reaches the first major milestone when:

``` text
User enters a keyword
        ↓
Agent starts
        ↓
Real permitted content interface opens
        ↓
Agent navigates content
        ↓
User can see the agent operating live
        ↓
Agent observes content
        ↓
Agent determines relevance
        ↓
Agent scrolls/navigates
        ↓
Agent discovers related topics
        ↓
Agent remembers the session
        ↓
Agent continues autonomously
        ↓
User can pause/resume/stop
```

The final product should feel like:

> **"I gave an AI a topic and it went down the rabbit hole for me."**

------------------------------------------------------------------------

# 20. Current Repository Checkpoint — 2026-12-07

## Repository state

- Repository: `VivekA28/ai-doomscroller`
- Latest verified `main` baseline is `d3b3a2a` ([GitHub Actions run #18](https://github.com/VivekA28/ai-doomscroller/actions/runs/47822122654), all 120 tests passed).
- Earlier pre-fix baseline: [`c41f6fac886e14e84aa8e93fa7519ad63d5a5ed8`](https://github.com/VivekA28/ai-doomscroller/tree/c41f6fac886e14e84aa8e93fa7519ad63d5a5ed8).

## Existing capabilities confirmed in source

### Agent and planner

- `Agent` runs a bounded, explicit state-machine loop.
- `AgentAction` defines `SEARCH`, `SCROLL`, `OPEN`, `BACK`, `EXPLORE`, `WAIT` and `STOP`.
- `ActionExecutor` validates actions and produces structured execution outcomes/events.
- `Planner` accepts structured output and validates action/value constraints.
- `ResilientPlanner` attempts Gemini → Groq → OpenRouter free → local planner, when configured. OpenAI is deliberately not included in automatic fallback.
- `SessionState` stores the session goal, current topic, seen item IDs, unavailable item IDs, searches, discovered topics and recent action history.

### YouTube discovery and viewing

- `YouTubeClient` searches public videos and fetches metadata through YouTube Data API v3.
- `CandidatePipeline` builds, filters and deduplicates candidates.
- `search_shorts()` uses the API's short-duration bucket and an embeddable filter; the API's `videoDuration=short` filter is **not proof** that a result is a Short.
- `short_detector.py` supplies a duration/date heuristic. The API data currently used does not reveal aspect ratio, so candidates must not be labelled as confirmed Shorts solely from this heuristic.
- `topic_relevance.py` contains a deterministic automotive profile; unsupported topic profiles currently do not receive equally strong domain-specific filtering.
- `LiveYouTubeAdapter` connects discovered candidates to the official YouTube IFrame Player API through `LocalPlayerBridge`.
- `run_live_agent.py` defaults `--port` to `0` (OS-assigned loopback port, preserving explicit `--port` values and printing the bound URL), and supports `--auto-advance`.
- `LocalPlayerBridge` discards agent commands that time out before a browser claims them, while preserving valid agent commands and `/api/manual-open`.
- `backend/player/index.html` now presents the player in a responsive 9:16 viewport. This changes the frame, not the source video; landscape videos remain landscape.
- The IFrame player is a single-video embed. Doomscroller scrolls its own discovered candidate queue; it does not control YouTube's personalized/native Shorts feed.

### Candidate-level playback recovery

The current source includes:

- `LiveYouTubeAdapter` recognizes explicit YouTube player errors 100, 101 and 150 as item-level unavailability, records the affected IDs and tries the next candidate.
- Bridge timeouts and other infrastructure failures are still meant to propagate rather than being silently treated as unavailable videos.
- `SessionState` stores unavailable IDs separately from successfully viewed IDs.
- `Agent` syncs the adapter's unavailable IDs into session memory and records the item actually opened if the adapter falls forward.
- Tests were added in `test_live_youtube_adapter_recovery.py`, `test_unavailable_session_items.py`, and `test_local_player_bridge.py` (including auto-advance and timed-out command disposal).

## Validation status

| Check | Result |
| --- | --- |
| GitHub Actions on `c41f6fa` | [Backend tests run #15](https://github.com/VivekA28/ai-doomscroller/actions/runs/46974615591) failed with 3 unavailable-item planner failures out of 111 tests. |
| GitHub Actions on `f7a88c5` | [Backend tests run #17](https://github.com/VivekA28/ai-doomscroller/actions/runs/47817989690) passed all 113 tests (verified baseline). |
| Full local backend suite (with P2 contract) | Passed all 120 tests locally via `python -m unittest discover -s . -p 'test_*.py' -v` (including capability-constrained planning, typed `PlaybackOutcome`, boundary error translation, and rejected-embed-then-infrastructure-failure tests). |
| Live playback & auto-advance | Passed locally in single-tab `jdm` runs (before and after P2): post-P2 `run_live_agent.py` played `ot5gHABfzyM` to completion, then auto-advanced (`SCROLL`), skipped `_dPO-MG5hDA` and `4qiBaOp68mM`, and played `1ESey6A7Ax8` to `ended`. |
| Live YouTube embed recovery | Passed locally (before and after P2): real YouTube iframe returned error `150` for `_dPO-MG5hDA`; Doomscroller skipped it, played `1ESey6A7Ax8` to the end, and recorded `_dPO-MG5hDA` as unavailable and `1ESey6A7Ax8` as seen. |
| Runner port & bridge timeout guards | Verified locally: `run_live_agent.py` defaults to `--port 0` (OS-assigned loopback port) and `LocalPlayerBridge` discards timed-out agent commands before a late browser claims them. |
| GitHub Actions with P2 changes | Passed all 120 tests on `d3b3a2a` ([GitHub Actions run #18](https://github.com/VivekA28/ai-doomscroller/actions/runs/47822122654)). |

The patch uses `SessionState.is_item_excluded()` in both planners, for candidate filtering and for explicit `OPEN` validation. This covers viewed and unavailable items. `has_seen_item()` still answers whether a video was successfully opened.

## Architecture audit completed

The [full architecture audit](https://chatgpt.com/library?file_id=libfile_007c18351de08191bbbeda905aeb41b7&account_id=personal) records the current and target diagrams, module map, session and playback recovery sequences, and reference repository snapshots.

- **Keep the existing agent loop and flat backend.** The CLI starts the session with a topic. The planner selects a structured action, the executor validates it, and the agent dispatches it to the adapter and updates observations and session memory. The YouTube adapter advances Doomscroller's own candidate queue. Keep the visible player and existing provider fallback.
- **Make adapter capabilities and playback outcomes explicit before adding Instagram.** The planner currently advertises every action, while the agent distinguishes outcomes through adapter attributes and different meanings of `None`. Report the actual opened item and any newly unavailable IDs, including when a later player attempt fails. Preserve the current YouTube behavior through this change.
- **Move provider-specific error translation to the adapter boundary.** The executor currently imports YouTube error classes. Give it shared categories for unsupported actions, authentication, rate limits and infrastructure failures. Keep individual unavailable-item handling in queue navigation.
- **Keep discovery evidence and playback separate.** YouTube uses API metadata and heuristics. A public Reel search hit gives a URL and possibly a title or snippet. Embed eligibility is determined during display, and visual/audio understanding remains outside this first integration. Use platform-qualified IDs when a session or store holds both platforms.
- **Apply reference patterns where they fit.** Adapt injected clocks and serialized session controls from `Gurugokul05/doomscroller` when interactive controls can overlap. Adapt typed HTTP errors and mocked transport tests from `DOOMSCROLLR/npm` for new clients. Defer MCP, external workflow integrations and packaging from the DOOMSCROLLR creator-tool projects. Defer persistence, dashboard expansion and remote streaming until the local session flow is verified.

## 21. Immediate Next Steps — Work in This Order

### P0 — Restore a green backend suite

Completed locally and in baseline CI (`f7a88c5`, [GitHub Actions run #17](https://github.com/VivekA28/ai-doomscroller/actions/runs/47817989690), all 113 tests passed). After P2 local contract changes, the local suite passes all 120 tests (`python -m unittest discover -s . -p 'test_*.py' -v`).

### P1 — Re-test real YouTube playback recovery

**Local YouTube verification checkpoint complete.** Verified locally:

1. Live playback and auto-advance passed in a single-tab `jdm` run (`56xsJFPC9GM` started automatically after `uKT6mEECzAE` finished).
2. Live embed recovery passed with the real YouTube iframe: error `150` on `_dPO-MG5hDA` was skipped, `1ESey6A7Ax8` played to completion, and session memory recorded `_dPO-MG5hDA` as unavailable and `1ESey6A7Ax8` as seen.
3. `run_live_agent.py` defaults to `--port 0` (OS-assigned loopback port while preserving explicit `--port` values and printing the bound URL), and `LocalPlayerBridge` discards agent commands that time out before a browser claims them.
4. Baseline CI (`f7a88c5`, run #17, 113 tests) is green.

### P2 — Stabilize the shared content contract

**Capabilities, typed playback outcomes, and adapter error translation completed locally (120 tests passing).**

- `AdapterCapabilities` explicitly declares supported actions and live-playback semantics (`YouTubeAdapter` omits `scroll`/`back`; `LiveYouTubeAdapter` supports all actions with live playback) and constrains `Planner` and `LocalPlanner` via `Observation.available_actions`.
- `PlaybackOutcome` (`OPENED`, `QUEUE_EXHAUSTED`, `PLATFORM_FAILURE`) distinguishes the item actually opened, an exhausted queue, and an infrastructure failure, preserving newly unavailable IDs in `SessionState` even when a later attempt raises an infrastructure error.
- `YouTubeAdapter` and `LiveYouTubeAdapter` translate YouTube/quota/bridge errors at the adapter boundary into `UnsupportedOperationError`, `AdapterAuthenticationError`, `AdapterRateLimitError`, and `AdapterInfrastructureError`, leaving `ActionExecutor` free of YouTube-specific imports (`UnsupportedActionError`, `AuthenticationRequiredError`, `RateLimitedError`, `InfrastructureError`).
- Post-P2 live browser checks passed locally: single-tab `jdm` run auto-advanced from `ot5gHABfzyM` through skipped `_dPO-MG5hDA`/`4qiBaOp68mM` to `1ESey6A7Ax8`, and real embed recovery on `_dPO-MG5hDA` -> `1ESey6A7Ax8` captured error `150` and recorded `_dPO-MG5hDA` as unavailable and `1ESey6A7Ax8` as seen.
- P2 CI passed all 120 tests on `d3b3a2a` ([GitHub Actions run #18](https://github.com/VivekA28/ai-doomscroller/actions/runs/47822122654)). P3 uses `VideoCandidate.video_id` for the shortcode and stores platform, canonical URL, and search provenance in the existing metadata dictionary.

Generalize candidate data where the second adapter needs it. A future normalized object should carry at least:

- `platform` (for example `youtube` or `instagram`)
- `content_id` (platform-scoped stable ID; shortcode for Instagram)
- `canonical_url`
- `title`/display label and creator name when available
- `description`/caption or search snippet when available
- `media_type` (for example `short_video` or `reel`, where known)
- `duration_seconds` when known
- `thumbnail_url` only when legitimately supplied and permitted
- `discovery_query`/provenance and source metadata

Keep a compatibility path for existing YouTube `VideoCandidate.video_id` callers. Do not rename every existing module in a single refactor.

### P3 — Implement Instagram public discovery

For the selected account type (**personal**) and goal (**explorer**):

- Do not connect to the user's personal Instagram account.
- Do not ask for an Instagram password, scrape a logged-in session, or automate the native Reels feed.
- Use Brave Web Search API to search indexed public web results with focused queries such as `site:instagram.com/reel/ "JDM cars"`.
- Validate that results are canonical Instagram Reel URLs, normalize shortcodes, deduplicate, and retain the search query/source as provenance.
- Treat result titles and snippets as imperfect discovery metadata, not as verified captions or proof of visual contents.
- Add bounded pagination/request budgets, timeout handling, and clear "no indexed results"/"search provider unavailable" states.

**Local P3 verification**

- One Brave Web Search request per nonempty topic, with up to 20 requested results, a 10-second HTTP timeout, and redirects disabled. `BRAVE_SEARCH_API_KEY` is sent in the authorization header used by Brave (`X-Subscription-Token`).
- Ten offline tests passed. They cover exact HTTPS Reel URLs, tracking removal, case-sensitive shortcode deduplication, search metadata, empty results, missing credentials, the request bound, and typed HTTP, transport, and response failures.
- All 130 backend tests passed locally using `python -m unittest discover -s . -p 'test_*.py' -v` from `backend/`.
- The smoke CLI `python backend/check_instagram_discovery.py "JDM cars"` exercised the missing-key path. No key was configured, so no live search ran and no live count is available. Embed eligibility is a P4 check.

### P4 — Implement official Instagram display

- Use Meta's current tokenless oEmbed API for eligible public Instagram posts/Reels.
- Request an embed only when the user/agent selects an item, rather than for every search result.
- Render Meta's returned embed as the viewing surface and provide an "Open on Instagram" link.
- Handle private, deleted, unavailable, or non-embeddable posts without crashing the agent.
- Respect the currently documented tokenless limit of 1,000 requests per endpoint per hour; add local caching only after checking the applicable Meta terms and caching rules.
- Never parse the embed HTML to extract the video, bypass the embed, or infer that the iframe's internal video is readable by our page's JavaScript.

**Local P4 verification**

- Baseline `a7e687f` passed all 130 backend tests in [GitHub Actions run #19](https://github.com/VivekA28/ai-doomscroller/actions/runs/47835023170).
- Start the loopback preview with `python backend/preview_instagram_reel.py` and open `http://127.0.0.1:8766/`. Submitting a validated Reel URL sends one tokenless request to the [Meta Instagram oEmbed endpoint](https://developers.facebook.com/docs/graph-api/reference/instagram-oembed/). The preview renders the returned markup in an isolated iframe and provides a canonical Open on Instagram link.
- The smoke test used [Reel `C9Mk1snMKCg`](https://www.instagram.com/reel/C9Mk1snMKCg/), cited in a [published study](https://jcom.sissa.it/article/pubid/JCOM_2506_2026_A08/).
- **API response.** Meta returned HTTP 200 with JSON, oEmbed version `1.0`, provider `Instagram`, type `rich`, width `658`, and nonempty embed HTML.
- **Visible browser render.** Headless Chrome visibly rendered the Reel cover, creator header, and Instagram’s Play / Watch on Instagram control. The preview’s canonical Open on Instagram link was also visible. The Instagram script initially left its nested frame at zero content height. The final preview gives it a minimum height inside the sandbox. Playback was outside this smoke test.
- Eight focused offline tests cover URL validation, selection-only requests, canonicalization, error classification, timeout and malformed responses, and iframe isolation. The full backend suite passed all 138 tests locally.

### P5 — Build the Instagram Explorer adapter and UI

- Reuse the agent/planner/executor/session architecture.
- `SEARCH` discovers public indexed Reel links.
- `OPEN` displays a selected eligible Reel embed.
- `SCROLL` advances through Doomscroller's own discovered candidate queue, not Instagram's own personalized feed.
- `BACK` restores the previous selected candidate where possible.
- `EXPLORE` searches a related topic.
- Show concise agent activity events, current topic, current Reel, discovered topics and session history.
- Add an explicit platform mode selector; keep the YouTube path independent.

**Local P5 verification**

- P4 baseline `8100fc8` passed all 138 backend tests in [GitHub Actions run #20](https://github.com/VivekA28/ai-doomscroller/actions/runs/47837263717).
- Start the single-session loopback explorer with `python backend/run_instagram_explorer.py` and open `http://127.0.0.1:8767/`. Search populates the queue, Open requests the selected embed, and Next issues SCROLL. Unavailable IDs persist in session memory. A provider failure preserves the current Reel and the failed queue position for retry.
- No Brave key was configured. Headless Chrome displayed the fixture discovery label and three candidates for `spaceflight`, with an empty preview until Open. The embeds came from the live Meta endpoint.
- Open visibly rendered the cover and controls for `C9Mk1snMKCg`. Next skipped the unavailable fixture `C9Mk1snMKCz`, displayed its ID in session memory, and visibly rendered `DChQfcys67c` with its canonical Open on Instagram link. The final Next showed queue exhaustion and preserved the last selection.
- Six focused offline tests covered queue order, selection gating, unavailable-item skips across searches, discovery and embed-provider failures, retry, and exhaustion. The full local backend suite passed all 144 tests.

### P6 — Resolve the observation boundary honestly

The official Instagram embed is a display surface, not a documented API for reading the Reel's underlying video/audio. Browser same-origin protections also mean the host page should not assume it can inspect the embed's internal player DOM or frames.

The first Instagram Explorer should therefore describe its decisions as **metadata/search-result relevance**, not visual understanding. A future multimodal observer needs a separately approved, technically accessible media source and its own compliance review. Do not silently download/extract Instagram videos to fill this gap.

### P7 — Product UI, persistence and evaluation

#### YouTube browser session

- Launch with `python backend/run_live_agent.py --browser-session --planner local`.
- The loopback page accepts a topic and shows session activity and counts.
  The existing player advances on a completed clip. Pause and Play control
  the player, Skip advances, and Stop cancels the active session.
- The browser control contract and loopback session flow passed local tests
  with simulated player events. Live verification of this new browser entry
  point is pending. The terminal runner remains available.

Once both platform paths are stable:

- Add a dashboard for topic, platform, session limits, Start/Pause/Resume/Stop and Change Topic.
- Persist sessions and action history in a small database before adding a vector store.
- Build an exploration graph with parent topic, related topic, reason label and discovery provenance.
- Add user feedback (relevant/not relevant/skip) and measure relevance, novelty, duplicate rate, latency, API requests, failure rate and cost.
- Add health checks, secure configuration, retention controls and setup documentation.

------------------------------------------------------------------------

# 22. Instagram Platform Decision — Personal Account / Explorer Mode

**Selected configuration:** Personal Instagram account; Explorer goal.

The implementation is an **Instagram Public Reel Topic Explorer**, not a personal-account integration and not a clone of the Instagram app.

## Feasible first-version capabilities

1. User enters a topic (for example `JDM cars`).
2. Search provider finds publicly indexed Instagram Reel pages.
3. Doomscroller validates, normalizes, deduplicates and ranks candidate links using available metadata.
4. Planner chooses a candidate or proposes a related topic.
5. Meta oEmbed displays an eligible public Reel when selected.
6. User can open the original Reel on Instagram.
7. Session memory prevents repeated candidates and records the exploration path.

## Explicit non-goals for this mode

- Accessing the user's personal/private Instagram data.
- Retrieving the user's personalized Reels recommendation feed.
- Automating scrolling or interaction inside the logged-in Instagram app/site.
- Extracting video/audio from an embedded Reel or bypassing embed restrictions.
- Claiming visual/audio understanding when only a search snippet and title are available.

## API and discovery references checked on 2026-12-03

- Meta oEmbed Post reference: https://developers.facebook.com/docs/graph-api/reference/oembed-post — Meta documents that the access-token requirement was lifted from Meta oEmbed APIs on June 15, 2026, including Instagram oEmbed, with tokenless access limited to 1,000 requests per endpoint per hour.
- Meta Instagram API account reference: https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/ — the documented Instagram User/API account is a professional Business or Creator account; it is not the personal-account feed API needed for this project.
- Meta Content Library overview: https://developers.facebook.com/documentation/meta-content-library/content-library-api/overview — includes a limited subset of public personal Instagram content in a controlled research environment; data downloading is not permitted. This is not the planned consumer-app dependency.
- Brave Search API: https://api-dashboard.search.brave.com/documentation/services/web-search — documents web search, API-key authentication, and the `site:` search operator. This is the proposed public discovery source, subject to plan limits and live testing.

------------------------------------------------------------------------

# 23. What the Complete Project Should Look Like

The finished product should feel like **a user gives Doomscroller a topic, and the agent independently explores a permitted collection of short-form content while the user can watch and control the session**.

## 23.1 User-facing experience

A finished dashboard should contain:

- **Session setup:** topic/keyword, platform (YouTube or Instagram Explorer), exploration intensity, maximum duration, and candidate/request budget.
- **Live content surface:** the selected YouTube player or eligible Instagram Reel embed, with a clear link to the original content.
- **Agent activity timeline:** search, candidate found, candidate skipped, item opened, related topic discovered, rate limit, error and recovery events. Show concise status/reason labels, never private chain-of-thought.
- **Exploration map:** topic graph showing the original query, discovered branches, which content introduced each branch, and which topics were explored.
- **Candidate queue:** title/creator/source, relevance confidence, seen/unavailable status and why it was selected or skipped.
- **Controls:** Start, Pause, Resume, Stop, Skip, Back, Change Topic and user override of the next candidate.
- **Session summary:** duration, candidates discovered/opened/skipped, related topics, duplicates avoided, provider usage and errors.

## 23.2 Internal architecture

```text
                         Web Dashboard
                               |
                         Session API/UI
                               |
                         Agent Manager
                               |
              +----------------+----------------+
              |                |                |
           Planner          Observer          Memory
              |                |                |
              +----------------+----------------+
                               |
                        Action Executor
                               |
                   Platform-neutral content model
                               |
                  +------------+------------+
                  |                         |
            YouTube path              Instagram Explorer
                  |                         |
          YouTube Data API             Brave Web Search
                  |                         |
          Candidate pipeline          Reel candidate pipeline
                  |                         |
          YouTube IFrame player       Meta oEmbed display
                  |                         |
                  +------------+------------+
                               |
                       Event / Audit Log
                               |
                      Session Database
```

Discovery, viewing and observation are separate responsibilities. A search API finding a Reel does not mean the Reel can be embedded; an embed being visible does not mean its internal media can be inspected by the agent.

## 23.3 What autonomy means in the finished product

The agent should autonomously:

1. Turn a broad topic into useful search queries.
2. Collect and normalize candidate content from enabled discovery sources.
3. Rank candidates using available evidence and the user's session goal.
4. Choose whether to open, skip, search again, explore a related topic, wait or stop.
5. Remember viewed and unavailable items across the session.
6. Avoid repetitive loops and respect time/request budgets.
7. Explain its action at a high level and recover from item-level errors.
8. Produce a useful session summary and exploration graph.

The agent should **not** autonomously bypass a platform's intended interface or access restrictions. The scope of autonomy is limited to capabilities exposed by each adapter.

## 23.4 Release milestones

### Milestone A — Reliable YouTube MVP

- All offline tests green on the latest commit.
- YouTube search, candidate validation, live player opening and next-item navigation work.
- Unavailable embed candidates are skipped safely; infrastructure failures remain visible.
- Session memory and clear live status are correct.

### Milestone B — Instagram Topic Explorer

- Public indexed Reel discovery works through the search provider.
- Canonical URLs and shortcodes are validated and deduplicated.
- Eligible public Reels display through Meta oEmbed.
- Related-topic exploration, session memory and user-directed original links work.
- The UI clearly says that it is not the native Instagram Reels feed and does not claim visual analysis from metadata alone.

### Milestone C — Unified Doomscroller

- One agent/control plane supports both adapters.
- Platform-specific discovery/viewer limitations are explicit.
- User can switch platforms and compare session results.
- The shared candidate schema, planner and memory work consistently across platforms.

### Milestone D — Production-quality application

- Persistent sessions and user-controlled data retention.
- Full dashboard and reliable pause/resume/stop.
- Observability, budgets, error recovery and secure secrets.
- Automated tests plus documented manual smoke tests for each supported platform.
- Privacy, security, platform terms and deployment checks completed.

A complete project does **not** require a vector database, custom ranking model or multi-agent framework on day one. Those are later optimizations. The core definition is a reliable, visible, controllable agent that makes meaningful next-step decisions over real, legally accessible content and remembers what it has done.

------------------------------------------------------------------------

# 24. Working Rules for the Next Checkpoint

1. The latest verified GitHub baseline is `8100fc8` ([GitHub Actions run #20](https://github.com/VivekA28/ai-doomscroller/actions/runs/47837263717), all 138 tests passed).
2. P3 discovery passed local offline verification. Run the live Brave smoke check when a key is configured.
3. Preserve YouTube behavior and the existing flat `backend/src` architecture.
4. Keep GitHub read-only unless the user explicitly asks to change that rule. Apply and test changes locally in VS Code.
5. Do not describe CI as passing until a fresh run is green.
6. Keep Instagram account type personal and mode explorer; no personal-account OAuth or login scraping is planned.
7. Build public discovery and official embed display as separate components.
8. Treat Instagram search snippets as weak metadata evidence; do not infer video contents the agent cannot access.
9. Keep each milestone small, with targeted tests followed by the entire offline suite.

**Next checkpoint:** Verify the P5 explorer with live Brave discovery once a key is configured.

