import os
from datetime import datetime, timedelta, timezone

import pytest

os.environ["LLM_PROVIDER"] = "fake"  # tests never call a real model


@pytest.fixture
def con(tmp_path):
    from review_reporter import store

    c = store.connect(tmp_path / "test.duckdb")
    yield c
    c.close()


@pytest.fixture
def sample_reviews():
    from review_reporter.schemas import Review

    now = datetime.now(timezone.utc)
    texts = [
        ("The game crashes every time I open the shop after the update", 1, "4.2.0"),
        ("Too many ads between every single match", 2, "4.2.0"),
        ("Love the new season, great content", 5, "4.2.0"),
        ("App crashes on login, lost my progress", 1, "4.1.0"),
        ("Please add a dark mode option", 4, "4.1.0"),
    ]
    return [
        Review(review_id=f"play:r{i}", app="demo-game", store="play", rating=rating,
               text=text, app_version=ver, created_at=now - timedelta(days=i))
        for i, (text, rating, ver) in enumerate(texts)
    ]
