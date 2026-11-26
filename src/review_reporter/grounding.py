"""Verification: is every quote really in the source review?

This is the core "fast, but verified" check. A model-written quote only counts if,
after light normalisation (case, whitespace, curly quotes), it appears verbatim in the
review text it claims to come from.
"""

from __future__ import annotations

import re
import unicodedata

from review_reporter.schemas import ReportClaim

_QUOTE_MAP = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).translate(_QUOTE_MAP).casefold()
    s = re.sub(r"\s+", " ", s).strip()
    return s.strip(" .,!?;:\"'")


def quote_in_text(quote: str, text: str) -> bool:
    q = normalize(quote)
    return bool(q) and q in normalize(text)


def verify_claim(claim: ReportClaim, reviews_by_id: dict[str, str]) -> tuple[bool, str]:
    """A claim passes only if all cited reviews exist and every quote is found
    verbatim in at least one of the cited reviews."""
    missing = [rid for rid in claim.review_ids if rid not in reviews_by_id]
    if missing:
        return False, f"unknown review ids: {missing}"
    cited_texts = [reviews_by_id[rid] for rid in claim.review_ids]
    for q in claim.quotes:
        if not any(quote_in_text(q, t) for t in cited_texts):
            return False, f"quote not found in cited reviews: {q!r}"
    return True, "ok"
