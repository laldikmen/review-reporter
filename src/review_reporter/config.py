"""Loads settings from .env and the YAML files in config/."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv

# Project root: APP_ROOT if set (Docker), else the source checkout.
ROOT = Path(os.getenv("APP_ROOT") or Path(__file__).resolve().parents[2])
CONFIG_DIR = ROOT / "config"
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class StoreTarget:
    app: str
    store: str  # "play" | "apple"
    app_id: str
    country: str
    lang: str
    max_reviews: int


@dataclass(frozen=True)
class Taxonomy:
    prompt_version: str
    categories: dict[str, str]  # name -> description
    severity: dict[str, str]

    @property
    def names(self) -> set[str]:
        return set(self.categories)


def load_targets(path: Path = CONFIG_DIR / "apps.yaml") -> list[StoreTarget]:
    raw = yaml.safe_load(path.read_text())
    d = raw.get("defaults", {})
    targets = []
    for app in raw["apps"]:
        for s in app["stores"]:
            targets.append(
                StoreTarget(
                    app=app["name"],
                    store=s["store"],
                    app_id=str(s["app_id"]),
                    country=s.get("country", d.get("country", "us")),
                    lang=s.get("lang", d.get("lang", "en")),
                    max_reviews=int(s.get("max_reviews", d.get("max_reviews", 300))),
                )
            )
    return targets


def load_taxonomy(path: Path = CONFIG_DIR / "taxonomy.yaml") -> Taxonomy:
    raw = yaml.safe_load(path.read_text())
    return Taxonomy(
        prompt_version=str(raw["prompt_version"]),
        categories={c["name"]: c["description"] for c in raw["categories"]},
        severity=dict(raw["severity"]),
    )


def load_prices(path: Path = CONFIG_DIR / "pricing.yaml") -> dict[str, dict[str, float]]:
    """Model ID -> {"input": usd_per_1m, "output": usd_per_1m}."""
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text()) or {}
    return {str(m): {"input": float(p["input"]), "output": float(p["output"])}
            for m, p in (raw.get("models") or {}).items()}


def env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def db_path() -> Path:
    p = Path(env("DB_PATH", "data/reviews.duckdb"))
    return p if p.is_absolute() else ROOT / p
