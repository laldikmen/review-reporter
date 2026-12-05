"""Command line entry point: `review-reporter <command>`."""

from __future__ import annotations

import argparse
import logging
import time
import uuid
from datetime import datetime, timezone

from review_reporter import store
from review_reporter.config import ROOT, env, load_targets, load_taxonomy
from review_reporter.llm import get_client

log = logging.getLogger("review_reporter")


def cmd_fetch(con, args) -> None:
    from review_reporter.fetch import fetch_target

    for t in load_targets():
        try:
            reviews = fetch_target(t)
        except Exception as e:
            log.error("fetch failed for %s/%s: %s", t.app, t.store, e)
            continue
        added = store.insert_reviews(con, reviews)
        print(f"{t.app:<16} {t.store:<6} fetched {len(reviews):>4}, new {added:>4}")


def cmd_classify(con, args) -> None:
    from review_reporter.classify import classify_pending

    client, tax = get_client(), load_taxonomy()
    only_ids = None
    if getattr(args, "gold", False):
        from review_reporter.evaluate import load_gold

        only_ids = list(load_gold())
        if not only_ids:
            raise SystemExit("No gold labels yet. Run `review-reporter label` first.")
    s = classify_pending(con, client, tax, args.run_id, limit=args.limit, only_ids=only_ids)
    print(f"model={client.model} reviews={s.reviews} labeled={s.labeled} invalid={s.invalid} "
          f"missing={s.missing} quotes_verified={s.quotes_verified}/{s.labeled}")


def cmd_label(con, args) -> None:
    from review_reporter.label import run_labeling

    run_labeling(con, load_taxonomy(), args.n)


def cmd_evaluate(con, args) -> None:
    from review_reporter.evaluate import evaluate, to_markdown

    model = args.model or get_client().model
    pv = args.prompt_version or load_taxonomy().prompt_version
    md = to_markdown(evaluate(con, model, pv))
    # One file per model AND prompt version, so a new prompt doesn't overwrite the baseline.
    out = ROOT / "reports" / f"eval_{model.replace('/', '_')}_{pv}.md"
    out.write_text(md)
    print(md + f"\nSaved to {out.relative_to(ROOT)}")


def cmd_compare(con, args) -> None:
    from review_reporter.evaluate import compare, compare_markdown

    def run(spec: str) -> tuple[str, str]:
        model, _, pv = spec.rpartition("@")
        if not model:
            raise SystemExit(f"Use MODEL@PROMPT_VERSION, e.g. claude-haiku-5-5@v1 (got {spec!r})")
        return model, pv

    md = compare_markdown(compare(con, run(args.a), run(args.b)))
    out = ROOT / "reports" / f"compare_{args.a}_vs_{args.b}.md".replace("/", "_")
    out.write_text(md)
    print(md + f"\nSaved to {out.relative_to(ROOT)}")


def cmd_report(con, args) -> str:
    from review_reporter.report import build_report

    label_client = get_client()
    summary_client = get_client(env("SUMMARY_MODEL") or None)
    rep = build_report(con, summary_client, label_client.model,
                       load_taxonomy().prompt_version, args.run_id)
    out = ROOT / "reports" / f"report_{datetime.now(timezone.utc):%Y%m%d_%H%M}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text(rep.markdown)
    print(f"Saved {out.relative_to(ROOT)} (claims kept {rep.claims_kept}, "
          f"dropped {len(rep.claims_dropped)})")
    for d in rep.claims_dropped:
        log.info("dropped claim: %s", d)
    try:
        url = store.gcs_upload_report(out)
    except Exception as e:  # still deliver the findings if the upload fails
        log.warning("report upload failed: %s", e)
        url = None
    if args.slack:
        from review_reporter.notify import post_to_slack

        where = f"<{url}|{out.name}>" if url else f"`{out.relative_to(ROOT)}`"
        posted = post_to_slack(rep.slack, footer=f"_Full report with tables: {where}_")
        print("Posted to Slack." if posted else "No SLACK_WEBHOOK_URL set.")
    return rep.markdown


COSTS_SQL = """
SELECT c.run_id, any_value(r.command), c.step, c.model, count(*),
       sum(c.input_tokens), sum(c.output_tokens),
       -- NULL cost = model missing from config/pricing.yaml; don't hide it as $0
       CASE WHEN count(c.cost_usd) = count(*) THEN sum(c.cost_usd) END,
       any_value(r.duration_s), sum(CASE WHEN c.ok THEN 0 ELSE 1 END)
FROM llm_calls c LEFT JOIN runs r USING (run_id)
GROUP BY c.run_id, c.step, c.model
ORDER BY min(c.called_at) DESC
LIMIT 20
"""


def cmd_costs(con, args) -> None:
    rows = con.execute(COSTS_SQL).fetchall()
    print("run_id   command     step      model                    calls  in_tok  out_tok"
          "    cost$  run_s  fails")
    for r in rows:
        cost = f"{r[7]:.4f}" if r[7] is not None else "n/a"
        run_s = f"{r[8]:.1f}" if r[8] is not None else "-"
        print(f"{r[0][:8]} {(r[1] or '-'):<11} {r[2]:<9} {r[3][:24]:<24} {r[4]:>5} {r[5]:>7} "
              f"{r[6]:>8} {cost:>8} {run_s:>6} {r[9]:>6}")


def cmd_run_weekly(con, args) -> None:
    """Full pipeline, used by the Cloud Run job."""
    cmd_fetch(con, args)
    cmd_classify(con, args)
    args.slack = True
    cmd_report(con, args)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="review-reporter")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch", help="pull new reviews for apps in config/apps.yaml")
    c = sub.add_parser("classify", help="label unlabeled reviews with the configured LLM")
    c.add_argument("--limit", type=int, default=None)
    c.add_argument("--gold", action="store_true",
                   help="only classify reviews in the gold set (to evaluate on a tight quota)")
    lb = sub.add_parser("label", help="hand-label a gold set (blind to model labels)")
    lb.add_argument("-n", type=int, default=150)
    ev = sub.add_parser("evaluate", help="score model labels against your gold labels")
    ev.add_argument("--model", default=None, help="defaults to the configured model")
    ev.add_argument("--prompt-version", default=None,
                    help="defaults to prompt_version in config/taxonomy.yaml")
    cp = sub.add_parser("compare", help="paired comparison of two runs on the gold set")
    cp.add_argument("a", help="baseline, as MODEL@PROMPT_VERSION")
    cp.add_argument("b", help="candidate, as MODEL@PROMPT_VERSION")
    r = sub.add_parser("report", help="build the weekly report")
    r.add_argument("--slack", action="store_true", help="also post to Slack")
    sub.add_parser("costs", help="token usage and cost per run")
    sub.add_parser("mcp", help="serve the review database to Claude over MCP (stdio, read-only)")
    w = sub.add_parser("run-weekly", help="fetch + classify + report + Slack")
    w.add_argument("--limit", type=int, default=None)

    args = p.parse_args(argv)
    if args.cmd == "mcp":  # stdout belongs to the MCP protocol: no DB writes, no prints
        from review_reporter.mcp_server import main as serve

        return serve()
    args.run_id = uuid.uuid4().hex
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")

    if args.cmd == "run-weekly":
        store.gcs_download()
    con = store.connect()
    tracked = args.cmd in ("fetch", "classify", "report", "run-weekly")
    t0, ok = time.perf_counter(), False
    if tracked:
        store.start_run(con, args.run_id, args.cmd)
    try:
        {"fetch": cmd_fetch, "classify": cmd_classify, "label": cmd_label,
         "evaluate": cmd_evaluate, "compare": cmd_compare, "report": cmd_report, "costs": cmd_costs,
         "run-weekly": cmd_run_weekly}[args.cmd](con, args)
        ok = True
    finally:
        if tracked:
            store.finish_run(con, args.run_id, time.perf_counter() - t0, ok)
        con.close()
        if args.cmd == "run-weekly":
            store.gcs_upload()


if __name__ == "__main__":
    main()
