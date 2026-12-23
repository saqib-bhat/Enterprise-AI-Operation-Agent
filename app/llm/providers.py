from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Dict, Optional
from abc import ABC, abstractmethod
from datetime import datetime, timezone
import time

from sqlalchemy.dialects.postgresql import insert

from app.auth.limits import consume
from app.config import settings
from app.database.connection import get_session
from app.database.models import ModelReply
from app.monitoring import current


logger = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    """Safe, categorized provider failure; never includes request secrets."""
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _saved_reply(key: str) -> str | None:
    """Return the reply to exactly the same request, if it was asked before."""
    with get_session() as session:
        reply = session.get(ModelReply, key)
        return reply.text if reply else None


def _save_reply(key: str, text: str) -> None:
    with get_session() as session, session.begin():
        session.execute(insert(ModelReply).values(
            key=key, text=text, created_at=datetime.now(timezone.utc)).on_conflict_do_nothing())


class LLMProvider(ABC):
    """Abstract LLM provider interface for Phase 6."""

    @abstractmethod
    def generate(self, prompt: str, **kwargs: Any) -> Dict[str, Any]:
        """Generate text from prompt. Returns a dict with at least a `text` key."""


class MockProvider(LLMProvider):
    """A lightweight mock provider for tests and local use.

    It returns deterministic outputs and tracks call counts.
    """

    def __init__(self) -> None:
        self.calls = 0

    def health(self) -> Dict[str, Any]:
        return {"provider": "mock", "configured": True, "remote_check": "not_applicable"}

    def generate(self, prompt: str, **kwargs: Any) -> Dict[str, Any]:
        self.calls += 1
        return {
            "text": f"mocked response to: {prompt}",
            "provider": "mock",
            "call_index": self.calls,
        }


class GroqProvider(LLMProvider):
    """Groq Chat Completions provider wrapper.

    Uses the current Groq Chat Completions API endpoint.
    Network calls are executed only when `generate` is called.
    Tests should use `MockProvider` to avoid external requests.
    """

    GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(
        self,
        api_key: Optional[str],
        model: str = "openai/gpt-oss-20b",
        timeout: float | None = None,
        max_retries: int | None = None,
        max_output_tokens: int | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout if timeout is not None else settings.request_timeout
        self.max_retries = max_retries if max_retries is not None else settings.max_retries
        self.max_output_tokens = max_output_tokens if max_output_tokens is not None else settings.max_output_tokens

    def health(self) -> Dict[str, Any]:
        return {"provider": "groq", "configured": bool(self.api_key), "remote_check": "not_performed"}

    @staticmethod
    def _classify_error(status_code: Optional[int]) -> Optional[str]:
        """Map an HTTP status code to a safe, category-level error message.

        Returns ``None`` for successful (2xx) responses. Otherwise returns a
        short message containing only the HTTP status code and a generic
        category. The response body and credentials are never included so the
        message is safe to surface to users and logs.
        """
        if status_code is None or (200 <= status_code < 300):
            return None
        if status_code in (401, 403):
            return f"Groq API request failed: authentication failure (status {status_code})"
        if status_code == 404:
            return f"Groq API request failed: endpoint/model failure (status {status_code})"
        if status_code == 429:
            return f"Groq API request failed: rate limit exceeded (status {status_code})"
        return f"Groq API request failed (status {status_code})"

    def generate(self, prompt: str, **kwargs: Any) -> Dict[str, Any]:
        if not self.api_key:
            raise ProviderError("not_configured", "Groq API key not configured")

        # Lazy import to avoid pulling heavy deps during tests that use MockProvider
        try:
            import requests
        except Exception:
            raise ProviderError("dependency_missing", "Groq provider dependency is unavailable") from None

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

        payload = {
            "model": self.model,
            "messages": [
                {"role": "user", "content": prompt}
            ],
            **{k: v for k, v in kwargs.items() if k not in {"stream"}},
        }
        payload.setdefault("max_completion_tokens", self.max_output_tokens)
        if self.model.startswith("openai/gpt-oss"):
            # Only these models accept an effort level. Reasoning tokens count towards the limit above.
            payload.setdefault("reasoning_effort", "low")

        key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        saved = _saved_reply(key)
        if saved is not None:
            return {"text": saved, "provider": "groq", "saved": True}

        # Execute the HTTP request. Transport-level failures (DNS, connection
        # errors, timeouts) are logged internally and surfaced as a safe,
        # generic category without exposing credentials or the response body.
        resp = None
        for attempt in range(self.max_retries + 1):
            # Retries count too, because Groq counts them.
            if not consume("model", settings.model_calls_per_day, 86_400):
                logger.warning("LLM provider request skipped (category=daily_limit)")
                raise ProviderError("daily_limit", "The daily limit for model calls is reached")
            current().model_calls += 1
            try:
                resp = requests.post(
                    self.GROQ_API_URL,
                    json=payload,
                    headers=headers,
                    timeout=self.timeout,
                )
            except Exception:
                logger.warning("LLM provider request failed (category=network)")
                if attempt >= self.max_retries:
                    raise ProviderError("network", "Groq API request failed: network error") from None
                continue
            status_code = getattr(resp, "status_code", None)
            if status_code not in (429, 500, 502, 503, 504) or attempt >= self.max_retries:
                break
            time.sleep(min(0.1 * (2 ** attempt), 0.5))

        if resp is None:
            raise ProviderError("network", "Groq API request failed: network error")

        status = getattr(resp, "status_code", None)
        safe_error = self._classify_error(status)
        if safe_error is not None:
            logger.debug("Groq API returned non-success status %s", status)
            raise ProviderError("http_error", safe_error) from None

        # Non-2xx already handled above. Parse the JSON body safely.
        try:
            data = resp.json()
        except Exception:
            logger.debug("Groq API returned an invalid (non-JSON) response")
            raise ProviderError("invalid_response", "Groq API returned an invalid response") from None

        usage = data.get("usage") if isinstance(data, dict) else None
        if isinstance(usage, dict):
            current().input_tokens += int(usage.get("prompt_tokens") or 0)
            current().output_tokens += int(usage.get("completion_tokens") or 0)

        # Normalize: extract text from choices[0].message.content
        text = ""
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            # Malformed response — do not expose raw data
            raise ProviderError("malformed_response", "Malformed response from Groq API") from None

        if text:
            _save_reply(key, text)
        return {"text": text, "provider": "groq"}
