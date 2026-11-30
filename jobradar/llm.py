"""One small interface over the AI provider: give it a system prompt, a user message and a Pydantic
schema, and get back a validated object (or None). Pick the provider in config.toml under [ai]."""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import TypeVar

from pydantic import BaseModel

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

ENV_KEY = {"gemini": "GEMINI_API_KEY", "claude": "ANTHROPIC_API_KEY"}


class _Throttle:
    """Spaces calls out so free-tier per-minute limits aren't hit."""

    def __init__(self, per_minute: int):
        self.gap = 60.0 / per_minute if per_minute else 0.0
        self.lock = threading.Lock()
        self.next_at = 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            delay = max(0.0, self.next_at - now)
            self.next_at = max(now, self.next_at) + self.gap
        if delay:
            time.sleep(delay)


class GeminiLLM:
    def __init__(self, model: str, per_minute: int):
        from google import genai
        self.genai = genai
        self.client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        self.model = model
        self.throttle = _Throttle(per_minute)

    def parse(self, system: str, user: str, schema: type[T]) -> T | None:
        from google.genai import errors, types
        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_schema=schema,
        )
        for attempt in range(5):
            self.throttle.wait()
            try:
                resp = self.client.models.generate_content(model=self.model, contents=user, config=config)
            except errors.APIError as e:
                if e.code in (429, 500, 503) and attempt < 4:
                    wait = 20 * (attempt + 1)
                    log.info("Gemini busy or rate-limited (%s); retrying in %ss", e.code, wait)
                    time.sleep(wait)
                    continue
                log.warning("Gemini error %s: %s", e.code, str(e)[:300])
                return None
            if isinstance(resp.parsed, schema):
                return resp.parsed
            try:
                return schema.model_validate_json(resp.text or "")
            except Exception:
                log.warning("Gemini returned no valid JSON (finish reason: %s)",
                            resp.candidates[0].finish_reason if resp.candidates else "none")
                return None
        return None


class ClaudeLLM:
    def __init__(self, model: str, effort: str):
        import anthropic
        self.anthropic = anthropic
        self.client = anthropic.Anthropic(max_retries=4)
        self.model = model
        self.effort = effort

    def parse(self, system: str, user: str, schema: type[T]) -> T | None:
        kwargs = dict(
            model=self.model,
            max_tokens=8000,
            # The system prompt is identical on every call, so mark it for prompt caching.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            output_config={"effort": self.effort},
            messages=[{"role": "user", "content": user}],
            output_format=schema,
        )
        try:
            if self.model.startswith(("claude-opus-5", "claude-sonnet-5-5", "claude-fable")):
                # If the model declines a request, the API retries it on a fallback model.
                resp = self.client.beta.messages.parse(
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
            else:
                resp = self.client.messages.parse(**kwargs)
        except self.anthropic.APIError as e:
            log.warning("Claude error: %s", e)
            return None
        if resp.stop_reason == "refusal":
            return None
        return resp.parsed_output


def make_llm(ai_cfg: dict):
    provider = ai_cfg.get("provider", "gemini")
    if provider == "gemini":
        return GeminiLLM(ai_cfg["gemini_model"], ai_cfg.get("requests_per_minute", 10))
    if provider == "claude":
        return ClaudeLLM(ai_cfg["claude_model"], ai_cfg.get("claude_effort", "low"))
    raise ValueError(f"Unknown [ai] provider: {provider!r} (use 'gemini' or 'claude')")
