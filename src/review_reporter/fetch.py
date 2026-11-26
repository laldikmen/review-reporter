"""Fetch reviews from Google Play and the App Store.

Parsing is split from fetching so it can be unit-tested with saved fixtures.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import requests

from review_reporter.config import StoreTarget
from review_reporter.schemas import Review

log = logging.getLogger(__name__)

APPLE_RSS = (
    "https://itunes.apple.com/{country}/rss/customerreviews/"
    "page={page}/id={app_id}/sortby=mostrecent/json"
)


# ---------- Google Play ----------

def parse_play(raw: dict, app: str) -> Review | None:
    text = (raw.get("content") or "").strip()
    if not text or raw.get("score") is None:
        return None
    created = raw.get("at")
    if isinstance(created, datetime) and created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return Review(
        review_id=f"play:{raw['reviewId']}",
        app=app,
        store="play",
        rating=int(raw["score"]),
        title=None,
        text=text,
        app_version=raw.get("reviewCreatedVersion") or raw.get("appVersion"),
        created_at=created,
    )


def fetch_play(t: StoreTarget) -> list[Review]:
    from google_play_scraper import Sort, reviews

    out: list[Review] = []
    token = None
    while len(out) < t.max_reviews:
        # Note: when a continuation_token is passed, google-play-scraper reuses the count
        # stored in the token and ignores `count`, so pages can overshoot. Truncate below.
        batch, token = reviews(
            t.app_id,
            lang=t.lang,
            country=t.country,
            sort=Sort.NEWEST,
            count=min(200, t.max_reviews - len(out)),
            continuation_token=token,
        )
        out.extend(r for r in (parse_play(b, t.app) for b in batch) if r)
        if not batch or token is None:
            break
    return out[: t.max_reviews]


# ---------- App Store ----------

def _label(entry: dict, key: str) -> str | None:
    v = entry.get(key)
    return v.get("label") if isinstance(v, dict) else None


def parse_apple(entry: dict, app: str) -> Review | None:
    rating = _label(entry, "im:rating")
    text = (_label(entry, "content") or "").strip()
    if rating is None or not text:  # skips the app-metadata entry some feeds include
        return None
    return Review(
        review_id=f"apple:{_label(entry, 'id')}",
        app=app,
        store="apple",
        rating=int(rating),
        title=_label(entry, "title"),
        text=text,
        app_version=_label(entry, "im:version"),
        created_at=datetime.fromisoformat(_label(entry, "updated")),
    )


def fetch_apple(t: StoreTarget, max_pages: int = 10) -> list[Review]:
    out: list[Review] = []
    for page in range(1, max_pages + 1):
        url = APPLE_RSS.format(country=t.country, page=page, app_id=t.app_id)
        resp = requests.get(url, timeout=30)
        if resp.status_code != 200:
            log.warning("apple feed %s page %s -> HTTP %s", t.app_id, page, resp.status_code)
            break
        entries = resp.json().get("feed", {}).get("entry", [])
        if isinstance(entries, dict):  # single-entry feeds are not wrapped in a list
            entries = [entries]
        if not entries:
            break
        out.extend(r for r in (parse_apple(e, t.app) for e in entries) if r)
        if len(out) >= t.max_reviews:
            break
    return out[: t.max_reviews]


def fetch_target(t: StoreTarget) -> list[Review]:
    if t.store == "play":
        return fetch_play(t)
    if t.store == "apple":
        return fetch_apple(t)
    raise ValueError(f"unknown store {t.store!r}")
