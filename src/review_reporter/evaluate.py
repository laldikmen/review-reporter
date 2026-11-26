"""Compare model labels with YOUR hand-made gold labels.

Gold labels live in data/gold/gold_labels.csv and must be written by a human
(see `review-reporter label`). Never generate them with an LLM, or the evaluation
just measures the model against itself.
"""

from __future__ import annotations

import csv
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


def evaluate(con, model: str, prompt_version: str, gold: dict[str, dict] | None = None) -> dict:
    gold = gold if gold is not None else load_gold()
    if not gold:
        raise RuntimeError("No gold labels yet. Run `review-reporter label` first.")
    rows = con.execute(
        "SELECT review_id, category, severity, quote_verified FROM labels "
        "WHERE model = ? AND prompt_version = ?",
        [model, prompt_version],
    ).fetchall()
    pred = {r[0]: {"category": r[1], "severity": r[2], "quote_verified": r[3]} for r in rows}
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
