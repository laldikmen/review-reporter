"""DuckDB storage, plus optional sync to a GCS bucket for Cloud Run
(Cloud Run's disk is wiped between runs, so the DB file is downloaded at start
and uploaded at the end when GCS_BUCKET is set)."""

from __future__ import annotations

import logging
from pathlib import Path

import duckdb

from review_reporter.config import db_path, env
from review_reporter.schemas import Review, ReviewLabel

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    review_id   VARCHAR PRIMARY KEY,
    app         VARCHAR NOT NULL,
    store       VARCHAR NOT NULL,
    rating      INTEGER NOT NULL,
    title       VARCHAR,
    text        VARCHAR NOT NULL,
    app_version VARCHAR,
    created_at  TIMESTAMPTZ NOT NULL,
    fetched_at  TIMESTAMPTZ DEFAULT current_timestamp
);
CREATE TABLE IF NOT EXISTS labels (
    review_id      VARCHAR NOT NULL,
    model          VARCHAR NOT NULL,
    prompt_version VARCHAR NOT NULL,
    category       VARCHAR NOT NULL,
    severity       VARCHAR NOT NULL,
    sentiment      VARCHAR NOT NULL,
    feature        VARCHAR,
    evidence_quote VARCHAR NOT NULL,
    quote_verified BOOLEAN NOT NULL,
    labeled_at     TIMESTAMPTZ DEFAULT current_timestamp,
    PRIMARY KEY (review_id, model, prompt_version)
);
CREATE TABLE IF NOT EXISTS llm_calls (
    run_id        VARCHAR,
    step          VARCHAR,
    model         VARCHAR,
    input_tokens  INTEGER,
    output_tokens INTEGER,
    cost_usd      DOUBLE,
    latency_s     DOUBLE,
    ok            BOOLEAN,
    called_at     TIMESTAMPTZ DEFAULT current_timestamp
);
CREATE TABLE IF NOT EXISTS runs (
    run_id      VARCHAR PRIMARY KEY,
    command     VARCHAR NOT NULL,
    started_at  TIMESTAMPTZ NOT NULL,
    duration_s  DOUBLE,
    ok          BOOLEAN
);
"""


def start_run(con, run_id: str, command: str) -> None:
    con.execute("INSERT INTO runs (run_id, command, started_at) VALUES (?, ?, now())",
                [run_id, command])


def finish_run(con, run_id: str, duration_s: float, ok: bool) -> None:
    con.execute("UPDATE runs SET duration_s = ?, ok = ? WHERE run_id = ?",
                [duration_s, ok, run_id])


def connect(path: Path | None = None) -> duckdb.DuckDBPyConnection:
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    con.execute(SCHEMA)
    return con


def insert_reviews(con: duckdb.DuckDBPyConnection, reviews: list[Review]) -> int:
    if not reviews:  # DuckDB rejects executemany with no rows
        return 0
    before = con.execute("SELECT count(*) FROM reviews").fetchone()[0]
    con.executemany(
        "INSERT OR IGNORE INTO reviews (review_id, app, store, rating, title, text, "
        "app_version, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (r.review_id, r.app, r.store, r.rating, r.title, r.text, r.app_version, r.created_at)
            for r in reviews
        ],
    )
    return con.execute("SELECT count(*) FROM reviews").fetchone()[0] - before


def insert_labels(
    con: duckdb.DuckDBPyConnection,
    labels: list[tuple[ReviewLabel, bool]],
    model: str,
    prompt_version: str,
) -> None:
    if not labels:
        return
    con.executemany(
        "INSERT OR REPLACE INTO labels (review_id, model, prompt_version, category, severity, "
        "sentiment, feature, evidence_quote, quote_verified) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (lb.review_id, model, prompt_version, lb.category, lb.severity, lb.sentiment,
             lb.feature, lb.evidence_quote, verified)
            for lb, verified in labels
        ],
    )


def unlabeled_reviews(con, model: str, prompt_version: str, limit: int | None = None,
                      only_ids: list[str] | None = None) -> list[dict]:
    """Reviews this model/prompt hasn't labeled yet, newest first.
    only_ids restricts to those reviews (e.g. the gold set, to evaluate on a tight quota)."""
    sql = """
        SELECT r.review_id, r.rating, r.title, r.text FROM reviews r
        LEFT JOIN labels l ON l.review_id = r.review_id
             AND l.model = ? AND l.prompt_version = ?
        WHERE l.review_id IS NULL
    """
    params: list = [model, prompt_version]
    if only_ids is not None:
        sql += " AND list_contains(?, r.review_id)"
        params.append(list(only_ids))
    sql += " ORDER BY r.created_at DESC"
    if limit:
        sql += f" LIMIT {int(limit)}"
    cols = ["review_id", "rating", "title", "text"]
    return [dict(zip(cols, row)) for row in con.execute(sql, params).fetchall()]


# ---------- optional GCS persistence ----------

def gcs_download() -> None:
    bucket = env("GCS_BUCKET")
    if not bucket:
        return
    from google.cloud import storage

    blob = storage.Client().bucket(bucket).blob(db_path().name)
    if blob.exists():
        db_path().parent.mkdir(parents=True, exist_ok=True)
        blob.download_to_filename(str(db_path()))
        log.info("downloaded DB from gs://%s", bucket)


def gcs_upload() -> None:
    bucket = env("GCS_BUCKET")
    if not bucket:
        return
    from google.cloud import storage

    storage.Client().bucket(bucket).blob(db_path().name).upload_from_filename(str(db_path()))
    log.info("uploaded DB to gs://%s", bucket)


def gcs_upload_report(path: Path) -> str | None:
    """Keep a report next to the DB (Cloud Run's disk is wiped after each run).
    Returns a Cloud Console link to it, or None when GCS_BUCKET isn't set."""
    bucket = env("GCS_BUCKET")
    if not bucket:
        return None
    from google.cloud import storage

    name = f"reports/{path.name}"
    storage.Client().bucket(bucket).blob(name).upload_from_filename(
        str(path), content_type="text/markdown")
    log.info("uploaded report to gs://%s/%s", bucket, name)
    return f"https://console.cloud.google.com/storage/browser/_details/{bucket}/{name}"
