"""Cost vs quality chart for the README: docs/cost_quality.svg.

Quality: category accuracy on the hand-labeled gold set (prompt v2), with a 95% Wilson
interval. Cost: what each model's gold-set classification run actually cost
(`review-reporter costs`), scaled to 1,000 reviews. No plotting library: the SVG is written
directly and carries its own light and dark colors, so it reads in GitHub's dark mode too.

    python scripts/cost_quality_chart.py
"""

from __future__ import annotations

import math

import duckdb

from review_reporter.config import ROOT, db_path
from review_reporter.evaluate import compare, evaluate, load_gold

PROMPT_VERSION = "v2"
# The measured gold-set runs (150 reviews, batches of 20), one per model.
RUNS = {
    "claude-haiku-5-5": ("Claude Haiku 5.5", "c746080b4b5a47d790a917bab6c0474a"),
    "claude-sonnet-5-5": ("Claude Sonnet 5.5", "6379a6fc51c94b71b0a51c778f0e87fb"),
    "gemini-4-hydrogen": ("Gemini (free tier)", "f64aa42bfde34651818b561dfd5987ec"),
}
PRODUCTION = "claude-haiku-5-5"
OUT = ROOT / "docs" / "cost_quality.svg"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a proportion; better than ±1.96·SE near 90%."""
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return centre - half, centre + half


def measure(con) -> list[dict]:
    gold = load_gold()
    rows = []
    for model, (label, run_id) in RUNS.items():
        e = evaluate(con, model, PROMPT_VERSION, gold=gold)
        cost, calls = con.execute("SELECT sum(cost_usd), count(*) FROM llm_calls "
                                  "WHERE run_id = ? AND ok", [run_id]).fetchone()
        k = round(e["category_accuracy"] * e["n"])
        rows.append({"model": model, "label": label, "acc": e["category_accuracy"],
                     "ci": wilson(k, e["n"]), "n": e["n"], "f1": e["category_macro_f1"],
                     "per_1k": (cost or 0.0) / e["n"] * 1000, "calls": calls})
    for r in rows:
        if r["model"] != PRODUCTION:
            c = compare(con, (PRODUCTION, PROMPT_VERSION), (r["model"], PROMPT_VERSION), gold=gold)
            r["vs_prod"] = (c["accuracy_diff"], *c["accuracy_diff_ci"])
    return rows


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def bar(x0: float, x1: float, y: float, h: float, r: float = 4) -> str:
    """Horizontal bar anchored at x0, with only the data end (x1) rounded."""
    if x1 - x0 < r:
        return f'<rect class="mark" x="{x0:.1f}" y="{y:.1f}" width="{x1 - x0:.1f}" height="{h}"/>'
    return (f'<path class="mark" d="M{x0:.1f},{y:.1f} H{x1 - r:.1f} Q{x1:.1f},{y:.1f} '
            f'{x1:.1f},{y + r:.1f} V{y + h - r:.1f} Q{x1:.1f},{y + h:.1f} {x1 - r:.1f},{y + h:.1f} '
            f'H{x0:.1f} Z"/>')


def svg(rows: list[dict]) -> str:
    W, row_h, top = 820, 46, 112
    H = top + row_h * len(rows) + 92
    # Panel A: accuracy 75-100%. Panel B: $ per 1,000 reviews from 0.
    ax0, ax1, a_lo, a_hi = 210, 470, 0.75, 1.0
    bx0, bx1 = 540, 760
    b_hi = max(0.4, math.ceil(max(r["per_1k"] for r in rows) / 0.4) * 0.4)
    ax = lambda v: ax0 + (v - a_lo) / (a_hi - a_lo) * (ax1 - ax0)  # noqa: E731
    bx = lambda v: bx0 + v / b_hi * (bx1 - bx0)  # noqa: E731
    y_end = top + row_h * len(rows) - 8

    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" '
         f'height="{H}" role="img" aria-labelledby="t d" font-family="-apple-system, '
         f'BlinkMacSystemFont, \'Segoe UI\', Helvetica, Arial, sans-serif">',
         '<title id="t">Cost vs quality of review classification models</title>',
         '<desc id="d">' + esc("; ".join(
             f"{r['label']}: {r['acc']:.1%} accuracy (95% interval {r['ci'][0]:.1%} to "
             f"{r['ci'][1]:.1%}), ${r['per_1k']:.2f} per 1,000 reviews" for r in rows)) + '</desc>',
         """<style>
  .bg { fill: #ffffff } .t1 { fill: #1f2328 } .t2 { fill: #59636e } .grid { stroke: #d1d9e0 }
  .mark { fill: #257de0 } .whisker { stroke: #257de0 } .ring, .halo { stroke: #ffffff }
  @media (prefers-color-scheme: dark) {
    .bg { fill: #0d1117 } .t1 { fill: #f0f6fc } .t2 { fill: #9198a1 } .grid { stroke: #3d444d }
    .mark { fill: #338ced } .whisker { stroke: #338ced } .ring, .halo { stroke: #0d1117 }
  }
  text { font-size: 13px } .title { font-size: 17px; font-weight: 600 } .b { font-weight: 600 }
  .small { font-size: 12px }
  .halo { stroke-width: 4px; stroke-linejoin: round; paint-order: stroke }
</style>""",
         f'<rect class="bg" width="{W}" height="{H}" rx="8"/>',
         '<text class="t1 title" x="20" y="34">Haiku is as accurate as Sonnet at a tenth '
         'of the cost</text>',
         f'<text class="t2" x="20" y="56">Prompt {PROMPT_VERSION}, {rows[0]["n"]} hand-labeled '
         'reviews. Same reviews and prompt for every model.</text>',
         f'<text class="t1 b" x="{ax0}" y="92">Category accuracy (95% interval)</text>',
         f'<text class="t1 b" x="{bx0}" y="92">Cost per 1,000 reviews</text>']

    for v in (0.75, 0.80, 0.85, 0.90, 0.95, 1.0):
        x = ax(v)
        o.append(f'<line class="grid" x1="{x:.1f}" x2="{x:.1f}" y1="{top - 8}" y2="{y_end}" '
                 'stroke-width="1"/>')
        o.append(f'<text class="t2 small" x="{x:.1f}" y="{y_end + 18}" '
                 f'text-anchor="middle">{v:.0%}</text>')
    steps = round(b_hi / 0.4)
    for i in range(steps + 1):
        v = i * 0.4
        x = bx(v)
        o.append(f'<line class="grid" x1="{x:.1f}" x2="{x:.1f}" y1="{top - 8}" y2="{y_end}" '
                 'stroke-width="1"/>')
        o.append(f'<text class="t2 small" x="{x:.1f}" y="{y_end + 18}" '
                 f'text-anchor="middle">${v:.2f}</text>')

    for i, r in enumerate(rows):
        yc = top + row_h * i + row_h / 2 - 4
        prod = r["model"] == PRODUCTION
        o.append(f'<text class="t1{" b" if prod else ""}" x="20" y="{yc - 2:.1f}">'
                 f'{esc(r["label"])}</text>')
        o.append(f'<text class="t2 small" x="20" y="{yc + 14:.1f}">'
                 f'{"in production" if prod else "macro-F1 %.2f" % r["f1"]}'
                 f'{" · macro-F1 %.2f" % r["f1"] if prod else ""}</text>')
        lo, hi = r["ci"]
        o.append(f'<line class="whisker" x1="{ax(lo):.1f}" x2="{ax(hi):.1f}" y1="{yc:.1f}" '
                 f'y2="{yc:.1f}" stroke-width="2" stroke-linecap="round"/>')
        o.append(f'<circle class="mark ring" cx="{ax(r["acc"]):.1f}" cy="{yc:.1f}" r="6" '
                 'stroke-width="2"/>')
        o.append(f'<text class="t1 halo" x="{ax(hi) + 8:.1f}" y="{yc + 4:.1f}">'
                 f'{r["acc"]:.1%}</text>')
        if r["per_1k"] > 0:
            o.append(bar(bx(0), bx(r["per_1k"]), yc - 7, 14))
            o.append(f'<text class="t1 halo" x="{bx(r["per_1k"]) + 8:.1f}" y="{yc + 4:.1f}">'
                     f'${r["per_1k"]:.2f}</text>')
        else:
            o.append(f'<text class="t1 halo" x="{bx(0) + 6:.1f}" y="{yc + 4:.1f}">$0 '
                     '<tspan class="t2 halo small">free tier, about 20 requests a day'
                     '</tspan></text>')

    def pts(v: float) -> str:
        return f"{v * 100:+.1f}".replace("-", "\u2212")  # typographic minus

    notes = [f'{r["label"].split(" (")[0].removeprefix("Claude ")} {pts(r["vs_prod"][0])} pts '
             f'({pts(r["vs_prod"][1])} to {pts(r["vs_prod"][2])})'
             for r in rows if "vs_prod" in r]
    o.append(f'<text class="t2 small" x="20" y="{H - 40}">Accuracy difference vs Haiku, '
             f'paired bootstrap 95% interval: {esc("; ".join(notes))}.</text>')
    o.append(f'<text class="t2 small" x="20" y="{H - 20}">Both intervals include 0: no model '
             'is measurably more accurate. Cost is the measured classification run, scaled '
             'to 1,000 reviews.</text>')
    o.append("</svg>")
    return "\n".join(o) + "\n"


def main() -> None:
    con = duckdb.connect(str(db_path()), read_only=True)
    rows = measure(con)
    OUT.write_text(svg(rows))
    for r in rows:
        print(f"{r['label']:<20} acc {r['acc']:.1%} [{r['ci'][0]:.1%}, {r['ci'][1]:.1%}]  "
              f"F1 {r['f1']:.2f}  ${r['per_1k']:.3f}/1k  ({r['calls']} calls)")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
