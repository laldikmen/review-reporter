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
