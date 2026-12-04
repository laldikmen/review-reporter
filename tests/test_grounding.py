from review_reporter.grounding import quote_in_text, verify_claim
from review_reporter.schemas import ReportClaim

TEXT = "Since the update, the app  CRASHES every time I open the “shop”."


def test_quote_matching_is_verbatim_but_normalised():
    assert quote_in_text("the app crashes every time", TEXT)
    assert quote_in_text('open the "shop".', TEXT)
    assert not quote_in_text("the app keeps crashing", TEXT)  # paraphrase fails
    assert not quote_in_text("   ", TEXT)


def test_verify_claim_rejects_unknown_ids_and_unfound_quotes():
    texts = {"r1": TEXT}
    ok, _ = verify_claim(ReportClaim(statement="s", review_ids=["r1"],
                                     quotes=["crashes every time"]), texts)
    assert ok
    ok, why = verify_claim(ReportClaim(statement="s", review_ids=["r9"],
                                       quotes=["crashes"]), texts)
    assert not ok and "unknown" in why
    ok, why = verify_claim(ReportClaim(statement="s", review_ids=["r1"],
                                       quotes=["refund please"]), texts)
    assert not ok and "not found" in why


def test_verify_claim_rejects_numbers_not_from_sql_or_cited_reviews():
    texts = {"r1": "Crashes since 7.150.0, lost 1,300 trophies"}

    def check(statement):
        return verify_claim(ReportClaim(statement=statement, review_ids=["r1"],
                                        quotes=["Crashes since"]), texts, {"37", "8"})

    assert check("37 high-severity crash reports, 8% of reviews")[0]       # from tables
    assert check("Crashes in 7.150.0; one user lost 1,300 trophies")[0]    # from the review
    ok, why = check("Crash reports rose 45% this week")                     # invented
    assert not ok and "45" in why
    # Without allowed_numbers (old callers) numbers aren't checked.
    assert verify_claim(ReportClaim(statement="45%", review_ids=["r1"],
                                    quotes=["Crashes since"]), texts)[0]


def test_model_sees_the_rounded_table_numbers_and_claims_are_checked_against_them():
    """Regression: the model got raw fractions (0.036), wrote "3.6%" while the table shows
    "4%", and a real finding was dropped. Now it gets the same whole numbers as the table."""
    from review_reporter.report import _allowed_numbers, _model_tables

    week = [{"app": "duolingo", "category": "bug_crash", "this_week": 46, "last_week": 25,
             "high_this_week": 37, "this_share": 0.068, "last_share": 0.036}]
    versions = [{"app": "duolingo", "store": "apple", "app_version": "7.150.0", "rank": 1,
                 "category": "bug_crash", "n": 40, "share": 0.112}]
    tables = _model_tables(week, versions)
    values = [v for row in tables["week_table"] + tables["version_table"] for v in row.values()]
    assert not any(isinstance(v, float) for v in values)  # no raw fractions to rework
    w = tables["week_table"][0]
    assert (w["this_share_pct"], w["last_share_pct"], w["change_pts"]) == (7, 4, 3)
    allowed = _allowed_numbers(tables)
    texts = {"r1": "crashes on launch"}

    def ok(statement):
        return verify_claim(ReportClaim(statement=statement, review_ids=["r1"],
                                        quotes=["crashes on launch"]), texts, allowed)[0]

    assert ok("Duolingo 7.150.0 crash share rose from 4% to 7% (+3 pts, 37 high severity)")
    assert ok("40 crash reports on 7.150 alone, 11% of that version's reviews")
    assert not ok("Duolingo crash share rose from 3.6% to 6.8%")
