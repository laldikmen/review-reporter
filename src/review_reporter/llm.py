"""One small interface over Gemini, Anthropic and an offline fake.

Switch providers with LLM_PROVIDER in .env. Every call is logged with tokens,
cost and latency so the README can report real cost-per-report numbers.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Protocol

from review_reporter.config import env, load_prices

log = logging.getLogger(__name__)

RETRYABLE_CODES = {429, 500, 503}  # rate limited, server error, overloaded
MAX_ATTEMPTS = 6


class RateLimiter:
    """Spaces calls so at most `rpm` start per minute, across all threads.
    rpm = 0 means no limit."""

    def __init__(self, rpm: float, clock=time.monotonic, sleep=time.sleep):
        self.interval = 60.0 / rpm if rpm else 0.0
        self._next = 0.0
        self._lock = threading.Lock()
        self._clock, self._sleep = clock, sleep

    def wait(self) -> None:
        if not self.interval:
            return
        with self._lock:
            now = self._clock()
            start = max(now, self._next)
            self._next = start + self.interval
        if start > now:
            self._sleep(start - now)


def retry_delay(err: Exception, attempt: int) -> float | None:
    """Seconds to wait before retrying, or None if the error isn't worth retrying.
    Uses the server's own "retry in Xs" hint when it gives one."""
    if getattr(err, "code", None) not in RETRYABLE_CODES:
        return None
    if "PerDay" in str(err):  # daily quota: waiting a minute won't help, fail fast
        return None
    m = re.search(r"retry in ([\d.]+)s", str(err))
    return float(m.group(1)) + 1.0 if m else min(60.0, 5.0 * 2**attempt)


@dataclass
class LLMResult:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_s: float

    @property
    def cost_usd(self) -> float | None:
        """Cost from config/pricing.yaml for THIS result's model; None if unpriced."""
        price = load_prices().get(self.model)
        if price is None:
            return None
        return (self.input_tokens * price["input"] + self.output_tokens * price["output"]) / 1e6


class LLMClient(Protocol):
    model: str

    def complete_json(self, system: str, user: str) -> LLMResult: ...


def extract_json(text: str):
    """Parse JSON even if the model wrapped it in ``` fences."""
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    return json.loads(m.group(1) if m else text)


class GeminiClient:
    def __init__(self, model: str | None = None):
        from google import genai

        # Accept both "gemini-x" and "models/gemini-x"; store the bare ID so labels and
        # pricing always use one name per model.
        self.model = (model or env("GEMINI_MODEL")).removeprefix("models/")
        if not self.model:
            raise RuntimeError("Set GEMINI_MODEL in .env (copy the exact ID from AI Studio).")
        self._client = genai.Client(api_key=env("GEMINI_API_KEY") or None)
        # Free tier allows only a few requests per minute per model: set GEMINI_RPM to match.
        self._limiter = RateLimiter(float(env("GEMINI_RPM", "0") or 0))
        self._sleep = time.sleep

    def complete_json(self, system: str, user: str) -> LLMResult:
        for attempt in range(MAX_ATTEMPTS):
            self._limiter.wait()
            try:
                return self._call(system, user)
            except Exception as e:
                delay = retry_delay(e, attempt)
                if delay is None or attempt == MAX_ATTEMPTS - 1:
                    raise
                quota = re.search(r"quotaId'?: '?([A-Za-z-]+)", str(e))
                log.info("gemini %s%s, retrying in %.0fs (attempt %d/%d)",
                         getattr(e, "code", "?"), f" ({quota.group(1)})" if quota else "",
                         delay, attempt + 1, MAX_ATTEMPTS)
                self._sleep(delay)
        raise AssertionError("unreachable")

    def _call(self, system: str, user: str) -> LLMResult:
        from google.genai import types

        t0 = time.perf_counter()
        resp = self._client.models.generate_content(
            model=self.model,
            contents=user,
            config=types.GenerateContentConfig(
                system_instruction=system,
                response_mime_type="application/json",
                temperature=0,
                # We pass no tools, so turn off automatic function calling.
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            ),
        )
        usage = resp.usage_metadata
        return LLMResult(
            text=resp.text or "",
            model=self.model,
            input_tokens=getattr(usage, "prompt_token_count", 0) or 0,
            # Thinking tokens are billed as output but reported separately; count both.
            output_tokens=(getattr(usage, "candidates_token_count", 0) or 0)
            + (getattr(usage, "thoughts_token_count", 0) or 0),
            latency_s=time.perf_counter() - t0,
        )


class AnthropicClient:
    def __init__(self, model: str | None = None):
        import anthropic

        self.model = model or env("ANTHROPIC_MODEL", "claude-haiku-5-5")
        # Fail once at startup with a clear message, not once per batch with an SDK error.
        if not env("ANTHROPIC_API_KEY"):
            raise RuntimeError("Set ANTHROPIC_API_KEY in .env "
                               "(key from https://platform.claude.com/settings/keys).")
        self._client = anthropic.Anthropic()

    def complete_json(self, system: str, user: str) -> LLMResult:
        t0 = time.perf_counter()
        msg = self._client.messages.create(
            model=self.model,
            max_tokens=8000,
            # No temperature: current Claude models reject sampling parameters (HTTP 400).
            system=system + "\nRespond with JSON only, no prose.",
            messages=[{"role": "user", "content": user}],
        )
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        return LLMResult(
            text=text,
            model=self.model,
            input_tokens=msg.usage.input_tokens,
            output_tokens=msg.usage.output_tokens,
            latency_s=time.perf_counter() - t0,
        )


class FakeClient:
    """Deterministic offline stand-in used by tests and CI. Not a real model."""

    model = "fake"

    def complete_json(self, system: str, user: str) -> LLMResult:
        payload = json.loads(user[user.index("<data>") + 6 : user.index("</data>")])
        if "reviews" in payload:  # classification call
            out = {
                "labels": [
                    {
                        "review_id": r["review_id"],
                        "category": "bug_crash" if "crash" in r["text"].lower() else "other",
                        "severity": "low",
                        "sentiment": "negative" if r["rating"] <= 2 else "positive",
                        "feature": None,
                        "evidence_quote": " ".join(r["text"].split()[:5]),
                    }
                    for r in payload["reviews"]
                ]
            }
        else:  # summary call
            ex = payload["examples"][0]
            out = {
                "headline": "Fake summary",
                "claims": [
                    {
                        "statement": f"Users mention issues in {ex['category']}.",
                        "review_ids": [ex["review_id"]],
                        "quotes": [" ".join(ex["text"].split()[:4])],
                    },
                    {  # deliberately ungrounded, to prove the verifier drops it
                        "statement": "Invented claim.",
                        "review_ids": [ex["review_id"]],
                        "quotes": ["this text does not exist anywhere"],
                    },
                ],
            }
        text = json.dumps(out)
        return LLMResult(text, self.model, len(user) // 4, len(text) // 4, 0.0)


def provider_for(model: str | None) -> str:
    """Provider for an explicit model ID (e.g. SUMMARY_MODEL), else LLM_PROVIDER.
    Lets classification and summary use different providers."""
    if model and model.startswith("claude"):
        return "anthropic"
    if model and model.startswith("gemini"):
        return "gemini"
    return env("LLM_PROVIDER", "gemini").lower()


def get_client(model: str | None = None) -> LLMClient:
    provider = provider_for(model)
    if provider == "gemini":
        return GeminiClient(model)
    if provider == "anthropic":
        return AnthropicClient(model)
    if provider == "fake":
        return FakeClient()
    raise ValueError(f"unknown LLM_PROVIDER {provider!r}")


def log_call(con, run_id: str, step: str, res: LLMResult | None, model: str, ok: bool) -> None:
    con.execute(
        "INSERT INTO llm_calls (run_id, step, model, input_tokens, output_tokens, cost_usd, "
        "latency_s, ok) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [run_id, step, model,
         res.input_tokens if res else 0, res.output_tokens if res else 0,
         # A call that got no response used no tokens, so it cost nothing.
         res.cost_usd if res else 0.0, res.latency_s if res else 0.0, ok],
    )
