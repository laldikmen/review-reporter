"""Labeling tool: re-asks on bad input, saves each answer, resumes, survives Ctrl+C.
Writes only to a temp file, never to data/gold/gold_labels.csv."""

import csv

from review_reporter import store
from review_reporter.config import load_taxonomy
from review_reporter.label import run_labeling


def _scripted(answers):
    it = iter(answers)

    def ask(prompt):
        a = next(it)
        if isinstance(a, BaseException):
            raise a
        return a
    return ask


def _rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def test_reasks_on_bad_input_and_resumes(con, sample_reviews, tmp_path, capsys):
    store.insert_reviews(con, sample_reviews)
    tax, gold = load_taxonomy(), tmp_path / "gold.csv"
    cats = list(tax.categories)

    # bad category "99" and bad severity "x" are re-asked, not skipped; then q stops.
    n = run_labeling(con, tax, 5, gold, ask=_scripted(["99", "1", "x", "h", "note!", "q"]))
    assert n == 1
    (row,) = _rows(gold)
    assert (row["category"], row["severity"], row["note"]) == (cats[0], "high", "note!")

    # second session resumes; Ctrl+C mid-review keeps what was saved
    n = run_labeling(con, tax, 5, gold,
                     ask=_scripted(["2", "l", "", "3", KeyboardInterrupt()]))
    assert n == 1
    rows = _rows(gold)
    assert len(rows) == 2 and len({r["review_id"] for r in rows}) == 2
    assert "2 in total" in capsys.readouterr().out
