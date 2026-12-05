"""Compare model labels with YOUR hand-made gold labels.

Gold labels live in data/gold/gold_labels.csv and must be written by a human
(see `review-reporter label`). Never generate them with an LLM, or the evaluation
just measures the model against itself.
"""

from __future__ import annotations

import csv
import random
from collections import Counter
from pathlib import Path

from review_reporter.config import ROOT

GOLD_PATH = ROOT / "data" / "gold" / "gold_labels.csv"


def load_gold(path: Path = GOLD_PATH) -> dict[str, dict]:
    if not path.exists():
        return {}
    with path.open(newline="") as f:
        return {row["review_id"]: row for row in csv.DictReader(f)}


def per_class_metrics(y_true: list[str], y_pred: list[str]) -> dict[str, dict[str, float]]:
    labels = sorted(set(y_true) | set(y_pred))
    out = {}
    for c in labels:
        tp = sum(t == c and p == c for t, p in zip(y_true, y_pred))
        fp = sum(t != c and p == c for t, p in zip(y_true, y_pred))
        fn = sum(t == c and p != c for t, p in zip(y_true, y_pred))
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        out[c] = {"precision": prec, "recall": rec, "f1": f1, "support": Counter(y_true)[c]}
    return out


def macro_f1(y_true: list[str], y_pred: list[str]) -> float:
    """Mean F1 over the categories that appear in the gold labels."""
    per_class = per_class_metrics(y_true, y_pred)
    present = [c for c in per_class if per_class[c]["support"] > 0]
    return sum(per_class[c]["f1"] for c in present) / len(present)


def _predictions(con, model: str, prompt_version: str) -> dict[str, dict]:
    rows = con.execute(
        "SELECT review_id, category, severity, quote_verified FROM labels "
        "WHERE model = ? AND prompt_version = ?",
        [model, prompt_version],
    ).fetchall()
    return {r[0]: {"category": r[1], "severity": r[2], "quote_verified": r[3]} for r in rows}


def evaluate(con, model: str, prompt_version: str, gold: dict[str, dict] | None = None) -> dict:
    gold = gold if gold is not None else load_gold()
    if not gold:
        raise RuntimeError("No gold labels yet. Run `review-reporter label` first.")
    pred = _predictions(con, model, prompt_version)
    ids = [rid for rid in gold if rid in pred]
    if not ids:
        raise RuntimeError(f"No overlap between gold labels and labels from model {model!r}.")

    y_true = [gold[i]["category"] for i in ids]
    y_pred = [pred[i]["category"] for i in ids]
    per_class = per_class_metrics(y_true, y_pred)
    present = [c for c in per_class if per_class[c]["support"] > 0]
    return {
        "model": model,
        "prompt_version": prompt_version,
        "n": len(ids),
        "gold_without_prediction": len(gold) - len(ids),
        "category_accuracy": sum(t == p for t, p in zip(y_true, y_pred)) / len(ids),
        "category_macro_f1": sum(per_class[c]["f1"] for c in present) / len(present),
        "severity_accuracy": sum(
            gold[i].get("severity") == pred[i]["severity"] for i in ids
        ) / len(ids),
        "evidence_quote_verified_rate": sum(bool(pred[i]["quote_verified"]) for i in ids)
        / len(ids),
        "per_class": per_class,
        "confusions": Counter((t, p) for t, p in zip(y_true, y_pred) if t != p).most_common(10),
    }


def to_markdown(r: dict) -> str:
    lines = [
        f"# Evaluation: {r['model']} (prompt {r['prompt_version']})",
        "",
        f"- Gold reviews evaluated: **{r['n']}**",
        f"- Category accuracy: **{r['category_accuracy']:.1%}**",
        f"- Category macro-F1: **{r['category_macro_f1']:.2f}**",
        f"- Severity accuracy: **{r['severity_accuracy']:.1%}**",
        f"- Evidence quotes found verbatim: **{r['evidence_quote_verified_rate']:.1%}**",
        "",
        "| Category | Precision | Recall | F1 | Support |",
        "|---|---|---|---|---|",
    ]
    for c, m in sorted(r["per_class"].items()):
        lines.append(
            f"| {c} | {m['precision']:.2f} | {m['recall']:.2f} | {m['f1']:.2f} | {m['support']} |"
        )
    if r["confusions"]:
        lines += ["", "Most common confusions (gold -> predicted):", ""]
        lines += [f"- {t} -> {p}: {n}" for (t, p), n in r["confusions"]]
    return "\n".join(lines) + "\n"


def compare(con, a: tuple[str, str], b: tuple[str, str], gold: dict[str, dict] | None = None,
            n_boot: int = 2000, seed: int = 0) -> dict:
    """Paired comparison of two (model, prompt_version) runs on the SAME gold reviews.

    Differences are B minus A, with 95% intervals from a paired bootstrap: resample the
    reviews with replacement and recompute both scores on each resample. With ~150 reviews
    a few points of difference can be noise; the interval says how much."""
    gold = gold if gold is not None else load_gold()
    pa, pb = _predictions(con, *a), _predictions(con, *b)
    ids = [i for i in gold if i in pa and i in pb]
    if not ids:
        raise RuntimeError("The two runs share no gold-labeled reviews.")
    t = [gold[i]["category"] for i in ids]
    ya, yb = [pa[i]["category"] for i in ids], [pb[i]["category"] for i in ids]

    def scores(idx):
        tt, aa, bb = [t[k] for k in idx], [ya[k] for k in idx], [yb[k] for k in idx]
        acc = (sum(x == y for x, y in zip(tt, bb)) - sum(x == y for x, y in zip(tt, aa))) / len(idx)
        return acc, macro_f1(tt, bb) - macro_f1(tt, aa)

    rng, n = random.Random(seed), len(ids)
    boot = [scores([rng.randrange(n) for _ in range(n)]) for _ in range(n_boot)]

    def ci(vals):
        vals = sorted(vals)
        return vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals)) - 1]

    acc_d, f1_d = scores(range(n))
    return {
        "a": a, "b": b, "n": n,
        "accuracy": tuple(sum(x == y for x, y in zip(t, ys)) / n for ys in (ya, yb)),
        "macro_f1": (macro_f1(t, ya), macro_f1(t, yb)),
        "accuracy_diff": acc_d, "accuracy_diff_ci": ci([d[0] for d in boot]),
        "macro_f1_diff": f1_d, "macro_f1_diff_ci": ci([d[1] for d in boot]),
        "fixed": sum(x != p and x == q for x, p, q in zip(t, ya, yb)),
        "broken": sum(x == p and x != q for x, p, q in zip(t, ya, yb)),
    }


def compare_markdown(r: dict) -> str:
    (ma, va), (mb, vb) = r["a"], r["b"]
    lo, hi = r["accuracy_diff_ci"]
    flo, fhi = r["macro_f1_diff_ci"]
    verdict = ("the interval excludes 0, so the change is unlikely to be noise"
               if lo > 0 or hi < 0 else "the interval includes 0, so this could be noise")
    return "\n".join([
        f"# Comparison: {ma} {va} -> {mb} {vb}",
        "",
        f"Same {r['n']} gold reviews for both runs. 95% intervals from a paired bootstrap.",
        "",
        "| | A | B | B - A | 95% interval |",
        "|---|---|---|---|---|",
        f"| Category accuracy | {r['accuracy'][0]:.1%} | {r['accuracy'][1]:.1%} | "
        f"{r['accuracy_diff']:+.1%} | {lo:+.1%} to {hi:+.1%} |",
        f"| Category macro-F1 | {r['macro_f1'][0]:.2f} | {r['macro_f1'][1]:.2f} | "
        f"{r['macro_f1_diff']:+.2f} | {flo:+.2f} to {fhi:+.2f} |",
        "",
        f"B fixed {r['fixed']} reviews A got wrong and broke {r['broken']} that A got right. "
        f"Accuracy: {verdict}.",
    ]) + "\n"
