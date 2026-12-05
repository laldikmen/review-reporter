"""Release alerts: did a problem category rise in an app's newest version?

For each app and store, every problem category's share in the newest version is compared
with the previous version using a one-sided Fisher exact test (exact for small counts,
no extra dependency). About 50 comparisons run each week, so p-values are Holm-corrected:
without it, a few would look "significant" by chance every week. An alert also needs a
change big enough to matter (MIN_INCREASE_PTS) and enough reviews (MIN_COUNT).

All numbers here come from SQL counts and this code, never from the model.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import comb

# Categories where a rise is good news or not actionable.
NOT_ALERTED = {"praise", "other", "feature_request"}
ALPHA = 0.05            # after Holm correction
MIN_INCREASE_PTS = 3    # share must rise by at least this many percentage points
MIN_COUNT = 5           # reviews in that category on the new version


def fisher_greater(k_new: int, n_new: int, k_old: int, n_old: int) -> float:
    """One-sided Fisher exact p-value that the category's share is higher in the new
    version: the chance of at least k_new such reviews among the new version's n_new,
    if the k_new + k_old reviews were spread at random over both versions."""
    total, k = n_new + n_old, k_new + k_old
    hits = sum(comb(k, x) * comb(total - k, n_new - x) for x in range(k_new, min(k, n_new) + 1))
    return hits / comb(total, n_new)


def holm(pvalues: list[float]) -> list[float]:
    """Holm-Bonferroni adjusted p-values, in the input order."""
    order = sorted(range(len(pvalues)), key=lambda i: pvalues[i])
    adjusted, running = [0.0] * len(pvalues), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(pvalues) - rank) * pvalues[i]))
        adjusted[i] = running
    return adjusted


@dataclass
class Alert:
    app: str
    store: str
    category: str
    new_version: str
    old_version: str
    k_new: int
    n_new: int
    k_old: int
    n_old: int
    p_adjusted: float

    @property
    def new_pct(self) -> int:
        return round((self.k_new / self.n_new) * 100)

    @property
    def old_pct(self) -> int:
        return round((self.k_old / self.n_old) * 100)

    @property
    def pts(self) -> int:
        return self.new_pct - self.old_pct

    def line(self) -> str:
        p = "p < 0.001" if self.p_adjusted < 0.001 else f"p = {self.p_adjusted:.3f}"
        return (f"{self.app} ({self.store}) {self.category}: {self.new_pct}% of "
                f"{self.new_version} reviews ({self.k_new} of {self.n_new}) vs {self.old_pct}% "
                f"of {self.old_version} ({self.k_old} of {self.n_old}), +{self.pts} pts ({p})")


def find_alerts(versions: list[dict]) -> tuple[list[Alert], int]:
    """versions: rows of the report's version table (newest = rank 1, previous = rank 2).
    Returns the alerts, most significant first, and how many comparisons were tested."""
    counts: dict[tuple, dict[int, dict]] = defaultdict(dict)
    for r in versions:
        v = counts[(r["app"], r["store"])].setdefault(
            r["rank"], {"version": r["app_version"], "cats": {}})
        v["cats"][r["category"]] = r["n"]

    tests = []
    for (app, st), by_rank in sorted(counts.items()):
        if 1 not in by_rank or 2 not in by_rank:
            continue
        new, old = by_rank[1], by_rank[2]
        n_new, n_old = sum(new["cats"].values()), sum(old["cats"].values())
        for cat in sorted((set(new["cats"]) | set(old["cats"])) - NOT_ALERTED):
            k_new, k_old = new["cats"].get(cat, 0), old["cats"].get(cat, 0)
            tests.append([app, st, cat, new["version"], old["version"], k_new, n_new, k_old,
                          n_old, fisher_greater(k_new, n_new, k_old, n_old)])

    adjusted = holm([t[-1] for t in tests])
    alerts = [Alert(*t[:-1], p_adjusted=p) for t, p in zip(tests, adjusted)]
    alerts = [a for a in alerts
              if a.p_adjusted < ALPHA and a.pts >= MIN_INCREASE_PTS and a.k_new >= MIN_COUNT]
    return sorted(alerts, key=lambda a: (a.p_adjusted, -a.pts)), len(tests)


def format_alerts(alerts: list[Alert], n_tests: int) -> list[str]:
    """Markdown lines for the report and Slack."""
    out = ["## Release alerts", ""]
    if alerts:
        out += [f"- {a.line()}" for a in alerts]
    elif n_tests:
        out.append("No problem category rose significantly in any app's newest version.")
    else:
        out.append("No app has two versions with enough reviews to compare yet.")
    out.append("")
    return out
