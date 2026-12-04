"""Parallel classification: calls overlap, results match a serial run, failures retry."""

import threading
import time
from datetime import datetime, timedelta, timezone

from review_reporter import store
from review_reporter.classify import classify_pending
from review_reporter.config import load_taxonomy
from review_reporter.llm import FakeClient
from review_reporter.schemas import Review


class SlowFake(FakeClient):
    """FakeClient that takes a moment per call, tracks peak concurrency, and can fail once."""

    def __init__(self, fail_first: bool = False):
        self.active = self.peak = self.calls = 0
        self.fail_first = fail_first
        self.lock = threading.Lock()

    def complete_json(self, system, user):
        with self.lock:
            self.calls += 1
            first = self.calls == 1
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(0.05)
            if first and self.fail_first:
                raise RuntimeError("429 rate limited")
            return super().complete_json(system, user)
        finally:
            with self.lock:
                self.active -= 1


def _reviews(n):
    now = datetime.now(timezone.utc)
    return [Review(review_id=f"play:x{i}", app="demo", store="play", rating=1 + i % 5,
                   text=f"review {i} crash" if i % 3 == 0 else f"review number {i} is fine",
                   created_at=now - timedelta(minutes=i)) for i in range(n)]


def _labels(con):
    return con.execute("SELECT review_id, category, evidence_quote FROM labels "
                       "ORDER BY review_id").fetchall()


def test_parallel_matches_serial_and_overlaps(tmp_path):
    tax = load_taxonomy()
    results = {}
    for workers in (1, 4):
        con = store.connect(tmp_path / f"w{workers}.duckdb")
        store.insert_reviews(con, _reviews(100))  # 5 batches of 20
        client = SlowFake()
        s = classify_pending(con, client, tax, run_id="t", workers=workers)
        assert s.labeled == 100 and s.missing == 0
        results[workers] = (_labels(con), client.peak)
        con.close()
    assert results[1][0] == results[4][0]
    assert results[1][1] == 1 and results[4][1] > 1


def test_failed_batch_is_missing_then_picked_up_next_run(con):
    tax = load_taxonomy()
    store.insert_reviews(con, _reviews(40))  # 2 batches
    s = classify_pending(con, SlowFake(fail_first=True), tax, run_id="t", workers=2)
    assert (s.labeled, s.missing) == (20, 20)
    fails = con.execute("SELECT count(*) FROM llm_calls WHERE NOT ok").fetchone()[0]
    assert fails == 1
    s2 = classify_pending(con, SlowFake(), tax, run_id="t2", workers=2)
    assert (s2.reviews, s2.labeled) == (20, 20)


def test_only_ids_restricts_classification_to_the_gold_set(con):
    tax = load_taxonomy()
    store.insert_reviews(con, _reviews(30))
    s = classify_pending(con, SlowFake(), tax, run_id="t", only_ids=["play:x3", "play:x7"])
    assert (s.reviews, s.labeled) == (2, 2)
    assert {r for (r, *_) in _labels(con)} == {"play:x3", "play:x7"}
