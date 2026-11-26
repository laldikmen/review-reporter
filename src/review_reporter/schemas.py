"""Pydantic models for reviews, model outputs and reports.

LLM output is never trusted as-is: every label and report claim is validated here,
and categories are checked against the taxonomy passed in as validation context.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator

Severity = Literal["low", "medium", "high"]
Sentiment = Literal["negative", "neutral", "positive"]


class Review(BaseModel):
    review_id: str
    app: str
    store: Literal["play", "apple"]
    rating: int = Field(ge=1, le=5)
    title: str | None = None
    text: str
    app_version: str | None = None
    created_at: datetime
    # Note: reviewer names are deliberately NOT stored (data minimisation).


class ReviewLabel(BaseModel):
    review_id: str
    category: str
    severity: Severity
    sentiment: Sentiment
    feature: str | None = Field(default=None, max_length=60)
    evidence_quote: str = Field(min_length=1, max_length=300)

    @field_validator("category")
    @classmethod
    def category_in_taxonomy(cls, v: str, info: ValidationInfo) -> str:
        allowed = (info.context or {}).get("categories")
        if allowed is not None and v not in allowed:
            raise ValueError(f"category {v!r} not in taxonomy")
        return v


class LabelBatch(BaseModel):
    labels: list[dict]  # validated one by one so one bad item doesn't sink the batch


class ReportClaim(BaseModel):
    statement: str = Field(min_length=1, max_length=400)
    review_ids: list[str] = Field(min_length=1)
    quotes: list[str] = Field(min_length=1)


class ReportDraft(BaseModel):
    headline: str = Field(max_length=200)
    claims: list[ReportClaim]
