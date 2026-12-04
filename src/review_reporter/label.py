"""Terminal helper for hand-labeling a gold set.

Blind by design: it never shows the model's label. Resumable: already-labeled
reviews are skipped. Sampling uses a fixed seed and is spread across apps.
"""

from __future__ import annotations

import csv
import random
import textwrap
from pathlib import Path

from review_reporter.config import Taxonomy
from review_reporter.evaluate import GOLD_PATH, load_gold

FIELDS = ["review_id", "app", "category", "severity", "note"]
SEVERITIES = {"l": "low", "m": "medium", "h": "high"}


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


def category_menu(cats: list[str]) -> str:
    """Compact numbered list, shown with every review so it never scrolls out of view."""
    items = [f"{i:>2} {c}" for i, c in enumerate(cats, 1)]
    return "\n".join("   ".join(f"{x:<20}" for x in items[k : k + 4]).rstrip()
                     for k in range(0, len(items), 4))


def run_labeling(con, tax: Taxonomy, n: int, gold_path: Path = GOLD_PATH,
                 ask=input) -> int:
    """Returns how many reviews were labeled in this session."""
    done = load_gold(gold_path)
    cats = list(tax.categories)
    gold_path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not gold_path.exists()
    todo = [rid for rid in sample_ids(con, n) if rid not in done]
    print(f"{len(done)} already labeled, {len(todo)} to go.")
    print("Type q (or press Ctrl+C) to stop. Every answer is saved immediately.\n")
    for i, c in enumerate(cats, 1):
        print(f"  {i:>2}. {c}: {tax.categories[c]}")
    print("\nSeverity: l = low, m = medium, h = high\n  "
          + "\n  ".join(f"{k}: {v}" for k, v in tax.severity.items()))

    labeled = 0
    with gold_path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        try:
            for rid in todo:
                app, rating, title, text = con.execute(
                    "SELECT app, rating, title, text FROM reviews WHERE review_id = ?", [rid]
                ).fetchone()
                body = "\n".join(textwrap.fill(p, 100) for p in text.splitlines() if p.strip())
                print("\n" + "─" * 100)
                print(f"[{len(done) + labeled + 1}/{len(done) + len(todo)}] {app} | "
                      f"{rating}★ | {title or ''}\n\n{body}\n")
                print(category_menu(cats))
                while True:
                    c = ask(f"category 1-{len(cats)}: ").strip().lower()
                    if c == "q" or (c.isdigit() and 1 <= int(c) <= len(cats)):
                        break
                    print("  please type a number from the list, or q")
                if c == "q":
                    break
                while True:
                    s = ask("severity l/m/h: ").strip().lower()
                    if s == "q" or s in SEVERITIES:
                        break
                    print("  please type l, m or h, or q")
                if s == "q":
                    break
                note = ask("note (optional, Enter to skip): ").strip()
                w.writerow({"review_id": rid, "app": app, "category": cats[int(c) - 1],
                            "severity": SEVERITIES[s], "note": note})
                f.flush()
                labeled += 1
        except (KeyboardInterrupt, EOFError):
            print()
    total = len(done) + labeled
    print(f"\nSaved. {labeled} labeled this session, {total} in total. "
          "Run the same command again to continue.")
    return labeled
