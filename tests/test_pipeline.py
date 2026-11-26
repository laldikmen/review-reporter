"""End-to-end with the offline FakeClient: store -> classify -> evaluate -> report."""

from review_reporter import store
from review_reporter.classify import classify_pending
from review_reporter.config import load_taxonomy
from review_reporter.evaluate import evaluate
from review_reporter.llm import FakeClient
from review_reporter.report import build_report


def test_full_pipeline_offline(con, sample_reviews):
    assert store.insert_reviews(con, sample_reviews) == 5
    assert store.insert_reviews(con, sample_reviews) == 0  # idempotent

    tax, client = load_taxonomy(), FakeClient()
    stats = classify_pending(con, client, tax, run_id="t")
    assert stats.labeled == 5 and stats.invalid == 0 and stats.quotes_verified == 5
    assert classify_pending(con, client, tax, run_id="t").reviews == 0  # nothing left

    gold = {"play:r0": {"category": "bug_crash", "severity": "high"},
            "play:r1": {"category": "ads", "severity": "medium"}}
    res = evaluate(con, "fake", tax.prompt_version, gold=gold)
    assert res["n"] == 2 and res["category_accuracy"] == 0.5

    rep = build_report(con, client, "fake", tax.prompt_version, run_id="t", min_version_reviews=1)
    assert rep.claims_kept == 1 and len(rep.claims_dropped) == 1  # invented claim removed
    assert "Weekly review report" in rep.markdown and "4.2.0 (newest)" in rep.markdown
    # Slack version: findings + verification, no tables
    assert "Key findings" in rep.slack and "Verification" in rep.slack
    assert "Newest version" not in rep.slack and "|" not in rep.slack

    calls = con.execute("SELECT count(*), bool_and(ok) FROM llm_calls").fetchone()
    assert calls == (2, True)
