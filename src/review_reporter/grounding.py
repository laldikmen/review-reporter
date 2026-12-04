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


_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def numbers_in(text: str) -> set[str]:
    """Numbers as written ("37", "7.150.0", "1,300" -> "1300")."""
    return {m.replace(",", "") for m in _NUMBER.findall(text)}


def verify_claim(claim: ReportClaim, reviews_by_id: dict[str, str],
                 allowed_numbers: set[str] | None = None) -> tuple[bool, str]:
    """A claim passes only if all cited reviews exist and every quote is found
    verbatim in at least one of the cited reviews. With allowed_numbers (numbers from
    the SQL tables), every number in the statement must also come from those tables
    or from the cited reviews: numbers in reports come from SQL, never from the model."""
    missing = [rid for rid in claim.review_ids if rid not in reviews_by_id]
    if missing:
        return False, f"unknown review ids: {missing}"
    cited_texts = [reviews_by_id[rid] for rid in claim.review_ids]
    for q in claim.quotes:
        if not any(quote_in_text(q, t) for t in cited_texts):
            return False, f"quote not found in cited reviews: {q!r}"
    if allowed_numbers is not None:
        allowed = allowed_numbers.union(*(numbers_in(t) for t in cited_texts))
        unknown = numbers_in(claim.statement) - allowed
        if unknown:
            return False, f"numbers not in the SQL tables or cited reviews: {sorted(unknown)}"
    return True, "ok"
