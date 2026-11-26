import json
from datetime import datetime
from pathlib import Path

from review_reporter.fetch import parse_apple, parse_play

FIX = Path(__file__).parent / "fixtures"


def test_parse_apple_skips_metadata_and_keeps_reviews():
    entries = json.loads((FIX / "apple_feed.json").read_text())["feed"]["entry"]
    parsed = [r for r in (parse_apple(e, "demo") for e in entries) if r]
    assert [r.review_id for r in parsed] == ["apple:11111111111", "apple:22222222222"]
    assert parsed[0].rating == 1 and parsed[0].app_version == "4.2.0"
    assert parsed[0].created_at.tzinfo is not None


def test_parse_play_handles_naive_datetime_and_empty_text():
    raw = {"reviewId": "abc", "content": "Laggy since update", "score": 2,
           "at": datetime(2026, 11, 20, 12, 0), "reviewCreatedVersion": "1.0.3",
           "userName": "should not be stored"}
    r = parse_play(raw, "demo")
    assert r.review_id == "play:abc" and r.app_version == "1.0.3"
    assert r.created_at.tzinfo is not None
    assert "userName" not in r.model_dump()
    assert parse_play({**raw, "content": "  "}, "demo") is None


def test_fetch_play_never_exceeds_max_reviews(monkeypatch):
    """google-play-scraper ignores `count` once a continuation token is passed,
    so a page can return more than asked for. fetch_play must still cap the total."""
    import google_play_scraper

    from review_reporter.config import StoreTarget
    from review_reporter.fetch import fetch_play

    calls = []

    def fake_reviews(app_id, count, continuation_token=None, **kw):
        calls.append(count)
        start = len(calls) * 1000
        batch = [{"reviewId": str(start + i), "content": "ok", "score": 5,
                  "at": datetime(2026, 11, 20)} for i in range(200)]  # always 200
        return batch, object()

    monkeypatch.setattr(google_play_scraper, "reviews", fake_reviews)
    t = StoreTarget(app="demo", store="play", app_id="x", country="us", lang="en",
                    max_reviews=300)
    out = fetch_play(t)
    assert len(out) == 300
    assert len({r.review_id for r in out}) == 300
