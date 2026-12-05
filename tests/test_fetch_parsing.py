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


class _Resp:
    def __init__(self, entries):
        self.status_code = 200
        self._entries = entries

    def json(self):
        return {"feed": {"entry": self._entries} if self._entries else {}}


def _apple_target():
    from review_reporter.config import StoreTarget

    return StoreTarget(app="demo", store="apple", app_id="1", country="us", lang="en",
                       max_reviews=300)


def test_fetch_apple_retries_an_empty_first_page(monkeypatch):
    """Apple's feed sometimes answers 200 with no entries for an app that has reviews."""
    from review_reporter import fetch

    entries = json.loads((FIX / "apple_feed.json").read_text())["feed"]["entry"]
    pages = iter([[], [], entries, []])  # page 1 empty twice, then reviews; page 2 empty
    monkeypatch.setattr(fetch.requests, "get", lambda url, timeout: _Resp(next(pages)))
    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)
    assert len(fetch.fetch_apple(_apple_target())) == 2


def test_fetch_apple_gives_up_quietly_when_feed_stays_empty(monkeypatch, caplog):
    from review_reporter import fetch

    calls = []
    monkeypatch.setattr(fetch.requests, "get",
                        lambda url, timeout: calls.append(url) or _Resp([]))
    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)
    assert fetch.fetch_apple(_apple_target()) == []
    assert len(calls) == 1 + fetch.APPLE_EMPTY_RETRIES
    assert "empty after" in caplog.text


def test_fetch_survives_a_store_that_returns_no_reviews(tmp_path, monkeypatch, capsys,
                                                         sample_reviews):
    """An empty store used to crash the weekly run (DuckDB rejects executemany([]))."""
    from review_reporter import cli, fetch, store
    from review_reporter.config import StoreTarget

    targets = [StoreTarget(app="demo-game", store=s, app_id="x", country="us", lang="en",
                           max_reviews=300) for s in ("apple", "play")]
    monkeypatch.setattr(cli, "load_targets", lambda: targets)
    monkeypatch.setattr(fetch, "fetch_target",
                        lambda t: [] if t.store == "apple" else sample_reviews)
    con = store.connect(tmp_path / "r.duckdb")
    cli.cmd_fetch(con, None)
    out = capsys.readouterr().out
    assert "apple  fetched    0, new    0" in out and "new    5" in out
    assert store.insert_reviews(con, []) == 0
    store.insert_labels(con, [], "fake", "v1")  # no rows: no error
