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


def test_report_with_no_recent_reviews_says_so(con, sample_reviews):
    """Stale data (e.g. a broken fetch) must not be reported as 'no notable issues'."""
    from datetime import timedelta

    store.insert_reviews(con, sample_reviews)
    tax, client = load_taxonomy(), FakeClient()
    classify_pending(con, client, tax, run_id="t")
    newest = max(r.created_at for r in sample_reviews)
    rep = build_report(con, client, "fake", tax.prompt_version, run_id="t",
                       now=newest + timedelta(days=30))
    assert "No labeled reviews in the last 7 days" in rep.slack
    assert "No notable issues" not in rep.markdown


class _FlakyClient(FakeClient):
    """Returns broken JSON for the first `bad` summary calls, then behaves."""

    def __init__(self, bad):
        self.bad, self.summary_calls = bad, 0

    def complete_json(self, system, user):
        res = super().complete_json(system, user)
        if '"examples"' in user:
            self.summary_calls += 1
            if self.summary_calls <= self.bad:
                res.text = '{"headline": "cut off'
        return res


def _report_with(con, sample_reviews, client):
    store.insert_reviews(con, sample_reviews)
    tax = load_taxonomy()
    classify_pending(con, FakeClient(), tax, run_id="t")
    return build_report(con, client, "fake", tax.prompt_version, run_id="t")


def test_malformed_summary_is_retried_once(con, sample_reviews):
    client = _FlakyClient(bad=1)
    rep = _report_with(con, sample_reviews, client)
    assert client.summary_calls == 2 and rep.claims_kept == 1
    assert con.execute("SELECT count(*) FILTER (WHERE NOT ok) FROM llm_calls "
                       "WHERE step = 'summary'").fetchone()[0] == 1  # the failure is logged


def test_summary_gives_up_after_two_bad_replies(con, sample_reviews):
    client = _FlakyClient(bad=5)
    rep = _report_with(con, sample_reviews, client)
    assert client.summary_calls == 2 and "Summary unavailable" in rep.markdown


def test_release_alerts_are_in_slack_and_markdown(con, sample_reviews):
    rep = _report_with(con, sample_reviews, FakeClient())
    assert "Release alerts" in rep.slack and "Release alerts" in rep.markdown
    assert "Holm-corrected" in rep.markdown  # method note with the tables, not in Slack
    assert "Holm-corrected" not in rep.slack
