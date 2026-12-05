"""SQL trend tables: per-store version ranking and share-based weekly comparison."""

from datetime import datetime, timedelta, timezone

from review_reporter import store
from review_reporter.report import _version_table, _week_table
from review_reporter.schemas import Review, ReviewLabel

NOW = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)


def _add(con, rows):
    """rows: (review_id, store, version, days_ago, category)"""
    store.insert_reviews(con, [
        Review(review_id=rid, app="demo", store=st, rating=3, text="t", app_version=ver,
               created_at=NOW - timedelta(days=d))
        for rid, st, ver, d, _ in rows
    ])
    store.insert_labels(con, [
        (ReviewLabel(review_id=rid, category=cat, severity="low", sentiment="neutral",
                     evidence_quote="t"), True)
        for rid, *_, cat in rows
    ], "m", "v1")


def test_versions_ranked_per_store_by_version_number_not_first_seen(con):
    rows = []
    # Play: current build 160635013, plus a stale old build whose reviews arrive LATER.
    rows += [(f"p_new{i}", "play", "160635013", 5, "bug_crash") for i in range(3)]
    rows += [(f"p_old{i}", "play", "150535022", 1, "ads") for i in range(3)]
    # Apple uses a different scheme; 16.10 must sort above 16.9 (numeric, not string).
    rows += [(f"a_new{i}", "apple", "16.10", 6, "performance") for i in range(3)]
    rows += [(f"a_old{i}", "apple", "16.9", 2, "praise") for i in range(3)]
    rows += [("a_tiny", "apple", "17.0", 0, "other")]  # below min_n: ignored
    _add(con, rows)

    t = _version_table(con, "m", "v1", min_n=2)
    newest = {(r["store"]): r["app_version"] for r in t if r["rank"] == 1}
    assert newest == {"play": "160635013", "apple": "16.10"}
    prev = {(r["store"]): r["app_version"] for r in t if r["rank"] == 2}
    assert prev == {"play": "150535022", "apple": "16.9"}
    assert all(r["share"] == 1.0 for r in t)  # one category per version here


def test_week_table_uses_shares_so_fetch_cap_does_not_fake_a_spike(con):
    # Last week: 10 reviews, 2 crashes (20%). This week: 40 reviews, 8 crashes (20%).
    rows = [(f"l{i}", "play", "1.0", 10, "bug_crash" if i < 2 else "praise") for i in range(10)]
    rows += [(f"t{i}", "play", "1.0", 1, "bug_crash" if i < 8 else "praise") for i in range(40)]
    _add(con, rows)

    crash = next(r for r in _week_table(con, "m", "v1", NOW) if r["category"] == "bug_crash")
    assert (crash["this_week"], crash["last_week"]) == (8, 2)  # raw count "quadrupled"...
    assert crash["this_share"] == crash["last_share"] == 0.2   # ...but the share is flat


def test_week_table_share_is_none_when_a_week_has_no_reviews(con):
    _add(con, [("t0", "play", "1.0", 1, "ads")])
    (row,) = _week_table(con, "m", "v1", NOW)
    assert row["this_share"] == 1.0 and row["last_share"] is None


def test_bare_build_numbers_are_not_ranked_against_dotted_versions(con):
    """Clash Royale on Play reports both 17.456.261206 and 160635013. Sorted as numbers the
    old build code looks newest, which would compare the release backwards."""
    rows = [(f"new{i}", "play", "17.456.261206", 1, "account_access") for i in range(3)]
    rows += [(f"code{i}", "play", "160635013", 5, "praise") for i in range(3)]
    rows += [(f"prev{i}", "play", "17.400.1", 9, "praise") for i in range(3)]
    # A store that only ever reports build numbers still gets ranked.
    rows += [(f"a{i}", "apple", "500", 1, "praise") for i in range(3)]
    rows += [(f"b{i}", "apple", "499", 5, "praise") for i in range(3)]
    _add(con, rows)
    ranked = {(r["store"], r["app_version"]): r["rank"]
              for r in _version_table(con, "m", "v1", min_n=1)}
    assert ranked == {("play", "17.456.261206"): 1, ("play", "17.400.1"): 2,
                      ("apple", "500"): 1, ("apple", "499"): 2}
