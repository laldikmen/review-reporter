"""Gemini rate limits: wait the server's retry hint on 429/503, never retry a 400,
and space requests so the free tier's requests-per-minute limit isn't hit."""

from types import SimpleNamespace

import pytest
from google.genai import errors

from review_reporter.llm import GeminiClient, RateLimiter, retry_delay

QUOTA_429 = errors.APIError(429, {"error": {
    "code": 429, "status": "RESOURCE_EXHAUSTED",
    "message": "Quota exceeded for metric ... per minute. Please retry in 32.25s."}})
OVERLOADED_503 = errors.APIError(503, {"error": {
    "code": 503, "status": "UNAVAILABLE", "message": "high demand"}})
DAILY_429 = errors.APIError(429, {"error": {
    "code": 429, "status": "RESOURCE_EXHAUSTED", "message": "You exceeded your current quota",
    "details": [{"violations": [
        {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}})
BAD_400 = errors.APIError(400, {"error": {
    "code": 400, "status": "INVALID_ARGUMENT", "message": "bad request"}})

OK = SimpleNamespace(text="{}", usage_metadata=SimpleNamespace(
    prompt_token_count=1, candidates_token_count=1, thoughts_token_count=0))


def _client(monkeypatch, outcomes):
    """GeminiClient whose API returns/raises `outcomes` in order; records sleeps."""
    it = iter(outcomes)

    def generate_content(**kw):
        o = next(it)
        if isinstance(o, Exception):
            raise o
        return o

    monkeypatch.setattr("google.genai.Client", lambda **kw: SimpleNamespace(
        models=SimpleNamespace(generate_content=generate_content)))
    c = GeminiClient("gemini-test")
    c.sleeps = []
    c._sleep = c.sleeps.append
    return c


def test_retry_delay_uses_server_hint_and_skips_client_errors():
    assert retry_delay(QUOTA_429, 0) == pytest.approx(33.25)
    assert retry_delay(OVERLOADED_503, 0) == 5.0 and retry_delay(OVERLOADED_503, 2) == 20.0
    assert retry_delay(BAD_400, 0) is None
    assert retry_delay(DAILY_429, 0) is None  # daily quota: don't wait, fail fast
    assert retry_delay(ValueError("x"), 0) is None


def test_gemini_retries_429_and_503_then_succeeds(monkeypatch):
    c = _client(monkeypatch, [QUOTA_429, OVERLOADED_503, OK])
    assert c.complete_json("s", "u").text == "{}"
    assert c.sleeps == [pytest.approx(33.25), 10.0]


def test_gemini_does_not_retry_bad_request(monkeypatch):
    c = _client(monkeypatch, [BAD_400, OK])
    with pytest.raises(errors.APIError):
        c.complete_json("s", "u")
    assert c.sleeps == []


def test_gemini_gives_up_after_max_attempts(monkeypatch):
    c = _client(monkeypatch, [OVERLOADED_503] * 6)
    with pytest.raises(errors.APIError):
        c.complete_json("s", "u")
    assert len(c.sleeps) == 5


def test_rate_limiter_spaces_calls():
    t, sleeps = [100.0], []

    def sleep(s):
        sleeps.append(s)
        t[0] += s

    rl = RateLimiter(rpm=5, clock=lambda: t[0], sleep=sleep)
    for _ in range(3):
        rl.wait()
    assert sleeps == [12.0, 12.0]  # 5 per minute = one every 12 s
    RateLimiter(rpm=0, clock=lambda: t[0], sleep=sleep).wait()  # 0 = unlimited
    assert len(sleeps) == 2
