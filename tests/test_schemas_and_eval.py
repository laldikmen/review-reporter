import pytest
from pydantic import ValidationError

from review_reporter.evaluate import per_class_metrics
from review_reporter.schemas import ReviewLabel

GOOD = {"review_id": "r1", "category": "ads", "severity": "low", "sentiment": "negative",
        "feature": None, "evidence_quote": "too many ads"}


def test_label_category_must_be_in_taxonomy():
    ReviewLabel.model_validate(GOOD, context={"categories": {"ads"}})
    with pytest.raises(ValidationError):
        ReviewLabel.model_validate({**GOOD, "category": "made_up"},
                                   context={"categories": {"ads"}})
    with pytest.raises(ValidationError):
        ReviewLabel.model_validate({**GOOD, "severity": "critical"})


def test_per_class_metrics():
    m = per_class_metrics(["a", "a", "b", "b"], ["a", "b", "b", "b"])
    assert m["a"]["precision"] == 1.0 and m["a"]["recall"] == 0.5
    assert m["b"]["precision"] == pytest.approx(2 / 3) and m["b"]["recall"] == 1.0


def test_compare_is_paired_and_gives_a_bootstrap_interval(con):
    from review_reporter.evaluate import compare, compare_markdown

    gold = {f"r{i}": {"category": "bug_crash" if i % 2 else "praise"} for i in range(40)}
    gold["only_in_gold"] = {"category": "praise"}

    def put(pv, wrong):
        for i in range(40):
            right = gold[f"r{i}"]["category"]
            cat = "other" if i in wrong else right
            con.execute("INSERT INTO labels VALUES (?, 'm', ?, ?, 'low', 'neutral', NULL, 'q', "
                        "true, now())", [f"r{i}", pv, cat])

    put("v1", wrong=set(range(10)))       # 75% right
    put("v2", wrong={0, 1, 30})           # fixes 8, breaks 1 -> 92.5% right
    con.execute("INSERT INTO labels VALUES ('only_in_v2', 'm', 'v2', 'praise', 'low', "
                "'neutral', NULL, 'q', true, now())")

    r = compare(con, ("m", "v1"), ("m", "v2"), gold=gold, n_boot=500)
    assert r["n"] == 40  # only reviews labeled by both runs AND in gold
    assert (r["fixed"], r["broken"]) == (8, 1)
    assert abs(r["accuracy_diff"] - 0.175) < 1e-9
    lo, hi = r["accuracy_diff_ci"]
    assert 0 < lo <= r["accuracy_diff"] <= hi
    assert compare(con, ("m", "v1"), ("m", "v2"), gold=gold, n_boot=500) == r  # seeded
    assert "unlikely to be noise" in compare_markdown(r)
