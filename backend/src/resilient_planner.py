"""Provider failover: Gemini -> Groq -> OpenRouter free -> local rules."""
from __future__ import annotations

import os
from typing import Any, Callable, Iterable

from src.local_planner import LocalPlanner
from src.planner import Planner, PlannerError
from src.provider_clients import (
    GeminiClient,
    GroqClient,
    OpenRouterFreeClient,
    ProviderCallError,
)


class ResilientPlanner:
    """Try configured remote planners in priority order, then local rules.

    Providers that report quota exhaustion, authentication/config errors, or
    a missing model are skipped for the remainder of this process run. A
    transient network/server error is skipped for the current decision only.
    """

    def __init__(
        self,
        providers: Iterable[tuple[str, Any]] = (),
        *,
        local_planner: Any | None = None,
        on_event: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        self.providers = list(providers)
        self.local_planner = local_planner or LocalPlanner()
        self.on_event = on_event
        self._disabled: dict[str, str] = {}
        self._session = None
        self.last_provider: str | None = None

    def set_session(self, session: Any) -> None:
        self._session = session
        if hasattr(self.local_planner, "set_session"):
            self.local_planner.set_session(session)
        for _, planner in self.providers:
            if hasattr(planner, "set_session"):
                planner.set_session(session)

    def decide(self, observation: Any):
        for name, planner in self.providers:
            if name in self._disabled:
                continue
            try:
                action = planner.decide(observation)
                if self.last_provider != name:
                    self._emit({
                        "event": "provider_selected",
                        "provider": name,
                        "disabled": "false",
                        "message": f"Using {name} for planner decisions.",
                    })
                self.last_provider = name
                return action
            except ProviderCallError as exc:
                reason = str(exc)
                if exc.disable_provider:
                    self._disabled[name] = reason
                self._emit({
                    "event": "provider_fallback",
                    "provider": name,
                    "disabled": str(exc.disable_provider).lower(),
                    "message": reason,
                })
            except PlannerError as exc:
                # The API returned something the existing Planner rejected.
                # Try another provider for this decision but don't permanently
                # disable a provider on a single malformed model response.
                self._emit({
                    "event": "provider_fallback",
                    "provider": name,
                    "disabled": "false",
                    "message": f"Planner output rejected: {exc}",
                })

        previous_provider = self.last_provider
        self.last_provider = "local"
        if previous_provider != "local":
            message = (
                "All configured LLM providers failed or reached their limits."
                if self.providers
                else "No remote providers are configured; using local rules."
            )
            self._emit({
                "event": "local_fallback",
                "provider": "local",
                "disabled": "false",
                "message": message,
            })
        return self.local_planner.decide(observation)

    def _emit(self, event: dict[str, str]) -> None:
        if self.on_event is not None:
            self.on_event(event)


def build_resilient_planner(
    mode: str = "auto",
    *,
    on_event: Callable[[dict[str, str]], None] | None = None,
    environ: dict[str, str] | None = None,
) -> ResilientPlanner:
    """Build the free-tier failover chain using only configured API keys.

    Modes: auto, gemini, groq, openrouter, local. In auto mode all configured
    providers are enabled in this order: Gemini, Groq, OpenRouter free router.
    OpenAI is intentionally excluded to avoid unexpected paid API usage.
    """
    env = os.environ if environ is None else environ
    if mode not in {"auto", "gemini", "groq", "openrouter", "local"}:
        raise ValueError(f"Unsupported planner mode: {mode}")

    factories = [
        ("Gemini", "GEMINI_API_KEY", GeminiClient),
        ("Groq", "GROQ_API_KEY", GroqClient),
        ("OpenRouter free", "OPENROUTER_API_KEY", OpenRouterFreeClient),
    ]

    selected = factories if mode == "auto" else [
        item for item in factories if item[0].casefold().startswith(mode.casefold())
    ]
    providers: list[tuple[str, Planner]] = []

    if mode != "local":
        for name, env_key, client_class in selected:
            if not env.get(env_key):
                if mode != "auto":
                    raise ValueError(
                        f"{env_key} is required for --planner {mode}. "
                        "Use --planner auto to skip unconfigured providers, "
                        "or --planner local for offline mode."
                    )
                continue
            providers.append((name, Planner(llm=client_class(api_key=env[env_key]))))

    if mode == "auto" and not providers:
        if on_event:
            on_event({
                "event": "local_fallback",
                "provider": "local",
                "disabled": "false",
                "message": (
                    "No free-tier LLM keys are configured; using the local planner."
                ),
            })

    return ResilientPlanner(
        providers,
        local_planner=LocalPlanner(),
        on_event=on_event,
    )
