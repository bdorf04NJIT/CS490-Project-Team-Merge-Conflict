"""Canonical Review representation shared by the ingestion and persistence layers."""

import hashlib
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

MAX_REVIEW_LENGTH = 20000

# User-facing reason categories for records that were not added to the dataset.
# Raw parser diagnostics are deliberately not exposed; each skipped record gets
# exactly one category, so the per-reason counts always add up to skipped_count.
MISSING_TEXT = "missing_text"
TEXT_TOO_LONG = "text_too_long"
INVALID_RATING = "invalid_rating"
MALFORMED_RECORD = "malformed_record"
SKIP_REASONS = (MISSING_TEXT, TEXT_TOO_LONG, INVALID_RATING, MALFORMED_RECORD)

# Canonical review fields and the flat column aliases a supplied CSV may use for each.
# Shared by classify_review (reading a row) and the CSV adapter's column detection and
# mapping (S4-001), so the two never drift. Aliases are matched after a header is
# normalized to a lowercase key (see the CSV adapter's _column_name). Nested-object
# fallbacks (user.name, extracted_snippet.original) are handled directly in
# classify_review because they never appear as flat CSV columns.
CANONICAL_FIELD_ALIASES = {
    "review_text": ("review_text", "text", "review", "snippet", "content"),
    "rating": ("rating", "stars", "review_rating"),
    "source_review_id": ("review_id", "source_review_id", "id"),
    "reviewer_name": ("reviewer_name", "reviewer", "author"),
    "review_date": ("iso_date", "review_date", "date"),
    "review_url": ("review_url", "link", "url"),
    "source_name": ("source", "source_name"),
}
REQUIRED_FIELDS = ("review_text", "rating")


@dataclass(frozen=True)
class NormalizedReview:
    text: str
    rating: float
    source_review_id: str | None = None
    reviewer_name: str | None = None
    review_date: str | None = None
    review_url: str | None = None
    source_name: str | None = None


@dataclass(frozen=True)
class NormalizationResult:
    reviews: list[NormalizedReview]
    total_count: int
    skipped_count: int
    skip_reasons: dict[str, int] = field(default_factory=dict)


def _first(row, names):
    for name in names:
        value = row.get(name)
        if value is not None and value != "":
            return value
    return None


def _optional(value, limit):
    if isinstance(value, str):
        value = value.strip()
        return value[:limit] or None
    return None


def _rating(value):
    if isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        if number.is_finite() and 1 <= number <= 5:
            return float(number)
    except (InvalidOperation, TypeError, ValueError):
        pass
    return None


def classify_review(row):
    """Return (review, None) for a usable record, or (None, reason) when it is skipped."""
    if not isinstance(row, dict):
        return None, MALFORMED_RECORD
    text = _first(row, CANONICAL_FIELD_ALIASES["review_text"])
    if not text and isinstance(row.get("extracted_snippet"), dict):
        text = row["extracted_snippet"].get("original")
    if not isinstance(text, str) or not text.strip():
        return None, MISSING_TEXT
    if len(text.strip()) > MAX_REVIEW_LENGTH:
        return None, TEXT_TOO_LONG
    rating = _rating(_first(row, CANONICAL_FIELD_ALIASES["rating"]))
    if rating is None:
        return None, INVALID_RATING
    user = row.get("user") if isinstance(row.get("user"), dict) else {}
    review = NormalizedReview(
        text=text.strip(),
        rating=rating,
        source_review_id=_optional(_first(row, CANONICAL_FIELD_ALIASES["source_review_id"]), 255),
        reviewer_name=_optional(
            _first(row, CANONICAL_FIELD_ALIASES["reviewer_name"]) or user.get("name"), 255
        ),
        review_date=_optional(_first(row, CANONICAL_FIELD_ALIASES["review_date"]), 100),
        review_url=_optional(_first(row, CANONICAL_FIELD_ALIASES["review_url"]), 2048),
        source_name=_optional(_first(row, CANONICAL_FIELD_ALIASES["source_name"]), 100),
    )
    return review, None


def _fingerprint_part(value):
    """Case-fold and collapse whitespace so cosmetic differences don't change identity."""
    if value is None:
        return ""
    return " ".join(str(value).split()).casefold()


def review_fingerprint(review):
    """Deterministic identity for a review that has no stable source identifier (S3-011).

    Built only from attributes a source repeats unchanged on every fetch: reviewer,
    review date, rating, text, and source name. `review` may be a NormalizedReview,
    a mapping of its fields, or a Review row. See docs/review-ingestion-source.md.
    """
    get = review.get if isinstance(review, Mapping) else lambda name: getattr(review, name, None)
    rating = get("rating")
    parts = [
        _fingerprint_part(get("source_name")),
        _fingerprint_part(get("reviewer_name")),
        _fingerprint_part(get("review_date")),
        "" if rating is None else f"{float(rating):g}",
        _fingerprint_part(get("text")),
    ]
    # A unit separator cannot appear in the normalized parts, so fields can't run together.
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def normalize_review(row):
    return classify_review(row)[0]


def normalize_reviews(rows):
    """Skip malformed individual records, without losing good neighbors."""
    if not isinstance(rows, list):
        raise ValueError("Review source returned an invalid review collection")
    normalized = []
    reasons = Counter()
    for row in rows:
        candidate, reason = classify_review(row)
        if candidate is not None:
            normalized.append(candidate)
        else:
            reasons[reason] += 1
    return NormalizationResult(
        reviews=normalized,
        total_count=len(rows),
        skipped_count=len(rows) - len(normalized),
        skip_reasons=dict(reasons),
    )
