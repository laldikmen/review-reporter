"""MCP server: lets Claude (Desktop, Code, or any MCP client) query the review database.

Run with `review-reporter mcp` (stdio). Everything is read-only: each call opens the DuckDB
file read-only with external access disabled and the configuration locked, so even the
free-form SQL tool can't write, read other files, attach databases or load extensions.

Answers use the same SQL as the weekly report, so numbers in a chat match the report.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb

from review_reporter.alerts import find_alerts
from review_reporter.config import db_path, env, load_taxonomy
from review_reporter.report import _pct, _version_table, _week_table

MAX_ROWS = 200
MAX_TEXT = 800

INSTRUCTIONS = """Read-only access to app store reviews (App Store + Google Play) that an LLM
classified into categories with severity. Start with `overview`. Use `category_trends` and
`release_comparison` for numbers, `search_reviews` / `get_review` for evidence, and `query_sql`
for anything else. When you state a finding, cite review_ids and quote review text exactly;
take numbers from tool results, never estimate them."""


def database_path() -> Path:
    """REVIEWS_DB if set (e.g. a copy pulled from the cloud bucket), else DB_PATH."""
    p = env("REVIEWS_DB")
    return Path(p).expanduser() if p else db_path()


@contextmanager
def _read_only():
    con = duckdb.connect(str(database_path()), read_only=True,
                         config={"enable_external_access": False})
    try:
        con.execute("SET lock_configuration = true")
        yield con
    finally:
        con.close()


def _label_set(con) -> tuple[str, str]:
    """The (model, prompt_version) with the most labels: the set the reports use once a
    prompt version has been rolled out to every review."""
    row = con.execute("SELECT model, prompt_version FROM labels GROUP BY ALL "
                      "ORDER BY count(*) DESC, prompt_version DESC LIMIT 1").fetchone()
    if not row:
        raise RuntimeError("The database has no labels yet. Run `review-reporter classify`.")
    return row[0], row[1]


def _as_of(con) -> datetime:
    """Newest review time: trends are relative to the data, so a local copy that hasn't
    been fetched for a while still gives a meaningful 'last 7 days'."""
    ts = con.execute("SELECT max(created_at) FROM reviews").fetchone()[0]
    return ts.astimezone(timezone.utc) if ts else datetime.now(timezone.utc)


def _rows(cur) -> list[dict]:
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchmany(MAX_ROWS)]


def _jsonable(rows: list[dict]) -> list[dict]:
    return [{k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in r.items()}
            for r in rows]


def overview() -> dict:
    """Apps and stores in the database, review counts and dates, the label set in use, and
    the category definitions. Call this first."""
    with _read_only() as con:
        model, pv = _label_set(con)
        apps = _rows(con.execute(
            "SELECT app, store, count(*) AS reviews, min(created_at)::DATE AS first_review, "
            "max(created_at)::DATE AS last_review FROM reviews GROUP BY ALL ORDER BY ALL"))
        labeled = con.execute("SELECT count(*) FROM labels WHERE model = ? AND prompt_version = ?",
                              [model, pv]).fetchone()[0]
        as_of = _as_of(con)
    return {"label_model": model, "prompt_version": pv, "labeled_reviews": labeled,
            "as_of": as_of.isoformat(),
            "apps": [{**a, "first_review": str(a["first_review"]),
                      "last_review": str(a["last_review"])} for a in apps],
            "categories": load_taxonomy().categories}


def category_trends(app: str | None = None, days: int = 7) -> dict:
    """Each category's share of an app's reviews in the last `days` days vs the `days`
    before (shares in whole percent, counts, high-severity count). Relative to the newest
    review in the database."""
    days = max(1, min(int(days), 90))
    with _read_only() as con:
        model, pv = _label_set(con)
        as_of = _as_of(con)
        rows = _week_table(con, model, pv, as_of, days)
    out = []
    for r in rows:
        if app and r["app"] != app:
            continue
        t, la = _pct(r["this_share"]), _pct(r["last_share"])
        out.append({"app": r["app"], "category": r["category"], "this_period": r["this_week"],
                    "previous_period": r["last_week"], "this_share_pct": t,
                    "previous_share_pct": la,
                    "change_pts": None if t is None or la is None else t - la,
                    "high_severity_this_period": r["high_this_week"]})
    return {"as_of": as_of.isoformat(), "period_days": days, "rows": out}


def release_comparison(app: str | None = None) -> dict:
    """Newest app version vs the previous one, per app and store: category counts and
    shares, plus statistically tested release alerts (Fisher exact, Holm-corrected)."""
    with _read_only() as con:
        model, pv = _label_set(con)
        versions = _version_table(con, model, pv, min_n=20)
    alerts, n_tests = find_alerts(versions)
    return {
        "versions": [{"app": r["app"], "store": r["store"], "version": r["app_version"],
                      "newest": r["rank"] == 1, "category": r["category"], "reviews": r["n"],
                      "share_pct": _pct(r["share"])}
                     for r in versions if not app or r["app"] == app],
        "alerts": [a.line() for a in alerts if not app or a.app == app],
        "comparisons_tested": n_tests,
    }


def search_reviews(text: str | None = None, app: str | None = None,
                   category: str | None = None, severity: str | None = None,
                   version: str | None = None, days: int | None = None,
                   limit: int = 20) -> dict:
    """Find reviews by words in the text (case-insensitive) and/or app, category, severity
    (high|medium|low), app version, and recency in days. Most severe and newest first."""
    limit = max(1, min(int(limit), 50))
    with _read_only() as con:
        model, pv = _label_set(con)
        sql = ["SELECT r.review_id, r.app, r.store, r.app_version, r.rating, r.created_at, "
               "l.category, l.severity, left(r.text, ?) AS text "
               "FROM reviews r JOIN labels l USING (review_id) "
               "WHERE l.model = ? AND l.prompt_version = ?"]
        params: list = [MAX_TEXT, model, pv]
        for cond, val in [("r.text ILIKE ?", f"%{text}%" if text else None),
                          ("r.app = ?", app), ("l.category = ?", category),
                          ("l.severity = ?", severity), ("r.app_version = ?", version)]:
            if val:
                sql.append(f"AND {cond}")
                params.append(val)
        if days:
            sql.append("AND r.created_at >= ?")
            params.append(_as_of(con) - timedelta(days=int(days)))
        sql.append("ORDER BY CASE l.severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, "
                   "r.created_at DESC LIMIT ?")
        params.append(limit)
        rows = _rows(con.execute(" ".join(sql), params))
    return {"count": len(rows), "reviews": _jsonable(rows)}


def get_review(review_id: str) -> dict:
    """One review in full, with every label any model or prompt version gave it."""
    with _read_only() as con:
        review = _rows(con.execute("SELECT * EXCLUDE (fetched_at) FROM reviews "
                                   "WHERE review_id = ?", [review_id]))
        if not review:
            return {"error": f"no review with id {review_id!r}"}
        labels = _rows(con.execute(
            "SELECT model, prompt_version, category, severity, sentiment, feature, "
            "evidence_quote, quote_verified FROM labels WHERE review_id = ? ORDER BY ALL",
            [review_id]))
    return {"review": _jsonable(review)[0], "labels": labels}


def query_sql(sql: str) -> dict:
    """Run one read-only DuckDB SQL query and get up to 200 rows. Tables: reviews(review_id,
    app, store, rating, title, text, app_version, created_at), labels(review_id, model,
    prompt_version, category, severity, sentiment, feature, evidence_quote, quote_verified).
    Filter labels by the model and prompt_version from `overview`."""
    try:
        with _read_only() as con:
            cur = con.execute(sql)
            if cur.description is None:
                return {"error": "the statement returned no rows"}
            rows = _jsonable(_rows(cur))
    except duckdb.Error as e:
        return {"error": f"{type(e).__name__}: {e}"}
    return {"row_count": len(rows), "truncated_at": MAX_ROWS if len(rows) == MAX_ROWS else None,
            "rows": rows}


TOOLS = [overview, category_trends, release_comparison, search_reviews, get_review, query_sql]


def build_server():
    from mcp.server import MCPServer
    from mcp.types import ToolAnnotations

    server = MCPServer("review-reporter", instructions=INSTRUCTIONS)
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                                open_world_hint=False)
    for fn in TOOLS:
        server.tool(annotations=read_only)(fn)
    return server


def main() -> None:
    build_server().run()
