"""MCP server: tools answer from the same SQL as the report, and nothing can write or
reach outside the database."""

import asyncio

import pytest

from review_reporter import mcp_server as srv
from review_reporter import store
from review_reporter.classify import classify_pending
from review_reporter.config import load_taxonomy
from review_reporter.llm import FakeClient


@pytest.fixture
def db(tmp_path, monkeypatch, sample_reviews):
    path = tmp_path / "reviews.duckdb"
    con = store.connect(path)
    store.insert_reviews(con, sample_reviews)
    classify_pending(con, FakeClient(), load_taxonomy(), run_id="t")
    con.close()  # the server opens its own read-only connections
    monkeypatch.setenv("REVIEWS_DB", str(path))
    return path


def test_overview_reports_label_set_and_apps(db):
    o = srv.overview()
    assert (o["label_model"], o["labeled_reviews"]) == ("fake", 5)
    assert o["apps"][0]["app"] == "demo-game" and o["apps"][0]["reviews"] == 5
    assert "bug_crash" in o["categories"]


def test_search_filters_and_orders(db):
    r = srv.search_reviews(text="CRASHES", app="demo-game")  # case-insensitive
    assert r["count"] == 2 and all("crash" in x["text"].lower() for x in r["reviews"])
    assert srv.search_reviews(category="bug_crash", version="4.1.0")["count"] == 1
    assert srv.search_reviews(limit=1000)["count"] == 5  # limit is capped, not an error


def test_get_review_and_unknown_id(db):
    r = srv.get_review("play:r0")
    assert r["review"]["text"].startswith("The game crashes") and r["labels"][0]["model"] == "fake"
    assert "error" in srv.get_review("nope")


def test_trends_and_release_comparison_reuse_report_sql(db):
    t = srv.category_trends(days=7)
    assert t["period_days"] == 7 and sum(r["this_period"] for r in t["rows"]) == 5
    rc = srv.release_comparison(app="demo-game")
    assert rc["comparisons_tested"] == 0 and rc["alerts"] == []  # versions under 20 reviews


@pytest.mark.parametrize("sql", [
    "DELETE FROM reviews",
    "DROP TABLE labels",
    "SELECT * FROM read_csv('/etc/passwd')",
    "COPY reviews TO '/tmp/leak.csv'",
    "ATTACH '/tmp/other.duckdb'",
    "SET enable_external_access = true",
    "INSTALL httpfs",
])
def test_query_sql_cannot_write_or_reach_outside(db, sql):
    assert "error" in srv.query_sql(sql)
    assert srv.query_sql("SELECT count(*) AS n FROM reviews")["rows"] == [{"n": 5}]


def test_query_sql_returns_rows(db):
    r = srv.query_sql("SELECT category, count(*) AS n FROM labels GROUP BY 1 ORDER BY 1")
    assert r["row_count"] >= 1 and set(r["rows"][0]) == {"category", "n"}


def test_tools_work_over_the_mcp_protocol(db):
    from mcp import Client

    async def run():
        async with Client(srv.build_server()) as client:
            tools = (await client.list_tools()).tools
            result = await client.call_tool("search_reviews", {"text": "dark mode"})
            return tools, result

    tools, result = asyncio.run(run())
    assert {t.name for t in tools} == {f.__name__ for f in srv.TOOLS}
    assert all(t.annotations.read_only_hint for t in tools)
    assert not result.is_error and "dark mode" in result.content[0].text
