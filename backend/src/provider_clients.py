"""Free-tier LLM provider clients for Doomscroller.

This module deliberately uses only free-tier endpoints/models by default:
- Gemini API model: gemini-3.8-flash
- Groq free-account model: openai/gpt-oss-20b
- OpenRouter model: openrouter/free (never a paid model slug)

Quota/account limits still depend on each provider account. No provider is
queried unless its API key is configured in the environment.
"""
from __future__ import annotations

import json
import os
from typing import Any

import requests


class ProviderCallError(RuntimeError):
    """A provider request failed; may indicate this provider should be skipped.

    `disable_provider=True` means do not call this provider again during the
    current agent run. It is appropriate for quota exhaustion, auth/config
    problems, and unavailable model errors. Transient network and server errors
    remain eligible for a later retry.
    """

    def __init__(
        self,
        provider: str,
        message: str,
        *,
        disable_provider: bool,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.disable_provider = disable_provider
        self.status_code = status_code


def _json_error_message(response: Any) -> str:
    """Extract a short, non-secret error summary from an API response."""
    try:
        payload = response.json()
    except (ValueError, TypeError, AttributeError):
        return "provider returned an error response"

    if not isinstance(payload, dict):
        return "provider returned an error response"
    error = payload.get("error", payload)
    if isinstance(error, dict):
        reason = error.get("status") or error.get("code") or error.get("type")
        message = error.get("message")
        pieces = [str(value) for value in (reason, message) if value]
        return ": ".join(pieces) if pieces else "provider returned an error response"
    if isinstance(error, str):
        return error[:240]
    return "provider returned an error response"


def _raise_for_response(provider: str, response: Any) -> None:
    status = int(response.status_code)
    summary = _json_error_message(response)
    # Quota/rate limits and account/model configuration errors stay disabled
    # for this process run so we don't waste requests repeatedly.
    disable = status in {400, 401, 402, 403, 404, 413, 429}
    raise ProviderCallError(
        provider,
        f"{provider} API returned HTTP {status}: {summary}",
        disable_provider=disable,
        status_code=status,
    )


def _extract_openai_compatible_text(provider: str, response: Any) -> str:
    if not response.ok:
        _raise_for_response(provider, response)
    try:
        payload = response.json()
        content = payload["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ProviderCallError(
            provider,
            f"{provider} returned an unexpected response shape",
            disable_provider=False,
        ) from exc
    if not isinstance(content, str) or not content.strip():
        raise ProviderCallError(
            provider,
            f"{provider} returned an empty response",
            disable_provider=False,
        )
    return content


class GeminiClient:
    """Implement Planner's LLMClient contract using Gemini generateContent."""

    provider_name = "Gemini"
    endpoint_template = (
        "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    )

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        self.model = model or os.getenv(
            "DOOMSCROLLER_GEMINI_MODEL", "gemini-3.8-flash"
        )
        self.timeout = timeout
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is not set")

    def complete(self, instructions: str, input_data: dict[str, Any]) -> str:
        url = self.endpoint_template.format(model=self.model)
        payload = {
            "systemInstruction": {
                "parts": [{
                    "text": (
                        instructions
                        + "\nReturn only one JSON object with keys action and value. "
                        + "Do not include Markdown or additional text."
                    )
                }]
            },
            "contents": [{
                "role": "user",
                "parts": [{"text": json.dumps(input_data, ensure_ascii=False)}],
            }],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 256,
                "responseMimeType": "application/json",
            },
        }
        try:
            response = requests.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": self.api_key,
                },
                json=payload,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise ProviderCallError(
                self.provider_name,
                f"Gemini network request failed ({type(exc).__name__})",
                disable_provider=False,
            ) from exc

        if not response.ok:
            _raise_for_response(self.provider_name, response)
        try:
            body = response.json()
            parts = body["candidates"][0]["content"]["parts"]
            content = "".join(
                part["text"] for part in parts
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderCallError(
                self.provider_name,
                "Gemini returned an unexpected or blocked response",
                disable_provider=False,
            ) from exc
        if not content.strip():
            raise ProviderCallError(
                self.provider_name,
                "Gemini returned an empty response",
                disable_provider=False,
            )
        return content


class OpenAICompatibleFreeClient:
    """Shared REST implementation for compatible free-tier chat endpoints."""

    provider_name = "LLM provider"
    base_url = ""
    default_model = ""
    env_key = ""
    extra_headers: dict[str, str] = {}

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.api_key = api_key or os.getenv(self.env_key)
        model_env = self.model_env_name()
        self.model = model or (os.getenv(model_env) if model_env else None) or self.default_model
        self.timeout = timeout
        if not self.api_key:
            raise ValueError(f"{self.env_key} is not set")

    def model_env_name(self) -> str | None:
        return "DOOMSCROLLER_MODEL_UNUSED"

    def complete(self, instructions: str, input_data: dict[str, Any]) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        instructions
                        + "\nReturn only one JSON object with keys action and value. "
                        + "Do not include Markdown or additional text."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(input_data, ensure_ascii=False),
                },
            ],
            "temperature": 0.1,
            "max_tokens": 256,
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            **self.extra_headers,
        }
        try:
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=headers,
                json=payload,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise ProviderCallError(
                self.provider_name,
                f"{self.provider_name} network request failed ({type(exc).__name__})",
                disable_provider=False,
            ) from exc
        return _extract_openai_compatible_text(self.provider_name, response)


class GroqClient(OpenAICompatibleFreeClient):
    """Groq API client; use a free-plan account and its model limits."""

    provider_name = "Groq"
    base_url = "https://api.groq.com/openai/v1"
    default_model = "openai/gpt-oss-20b"
    env_key = "GROQ_API_KEY"

    def model_env_name(self) -> str:
        return "DOOMSCROLLER_GROQ_MODEL"


class OpenRouterFreeClient(OpenAICompatibleFreeClient):
    """OpenRouter free-model router; it never names a paid model directly."""

    provider_name = "OpenRouter free"
    base_url = "https://openrouter.ai/api/v1"
    default_model = "openrouter/free"
    env_key = "OPENROUTER_API_KEY"
    extra_headers = {
        "HTTP-Referer": "http://127.0.0.1:8765",
        "X-Title": "AI Doomscroller",
    }

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        # Ignore model overrides intentionally: free fallback must stay free.
        super().__init__(api_key=api_key, model="openrouter/free", timeout=timeout)

    def model_env_name(self) -> str | None:
        return None
