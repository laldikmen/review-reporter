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
