"""Terminal helper for hand-labeling a gold set.

Blind by design: it never shows the model's label. Resumable: already-labeled
reviews are skipped. Sampling uses a fixed seed and is spread across apps.
"""

from __future__ import annotations

import csv
import random

from review_reporter.config import Taxonomy
from review_reporter.evaluate import GOLD_PATH, load_gold

FIELDS = ["review_id", "app", "category", "severity", "note"]


def sample_ids(con, n: int, seed: int = 42) -> list[str]:
    rows = con.execute("SELECT review_id, app FROM reviews ORDER BY review_id").fetchall()
    by_app: dict[str, list[str]] = {}
    for rid, app in rows:
        by_app.setdefault(app, []).append(rid)
    rng = random.Random(seed)
    for ids in by_app.values():
        rng.shuffle(ids)
    picked, apps = [], sorted(by_app)
    while len(picked) < n and any(by_app[a] for a in apps):  # round-robin across apps
        for a in apps:
            if by_app[a] and len(picked) < n:
                picked.append(by_app[a].pop())
    return picked


def run_labeling(con, tax: Taxonomy, n: int) -> None:
    done = load_gold()
    cats = list(tax.categories)
    sevs = ["low", "medium", "high"]
    GOLD_PATH.parent.mkdir(parents=True, exist_ok=True)
    new_file = not GOLD_PATH.exists()
    todo = [rid for rid in sample_ids(con, n) if rid not in done]
    print(f"{len(done)} already labeled, {len(todo)} to go. Type q to stop (progress is saved).\n")
    for i, c in enumerate(cats, 1):
        print(f"  {i:>2}. {c}: {tax.categories[c]}")

    with GOLD_PATH.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        for k, rid in enumerate(todo, 1):
            app, rating, title, text = con.execute(
                "SELECT app, rating, title, text FROM reviews WHERE review_id = ?", [rid]
            ).fetchone()
            print(f"\n[{k}/{len(todo)}] {app} | {rating}★ | {title or ''}\n{text}\n")
            c = input(f"category 1-{len(cats)}: ").strip()
            if c.lower() == "q":
                break
            s = input("severity l/m/h: ").strip().lower()
            if s == "q":
                break
            if not c.isdigit() or not 1 <= int(c) <= len(cats) or s not in ("l", "m", "h"):
                print("  invalid input, skipped (it will come back next time)")
                continue
            note = input("note (optional): ").strip()
            w.writerow({"review_id": rid, "app": app, "category": cats[int(c) - 1],
                        "severity": sevs["lmh".index(s)], "note": note})
            f.flush()
