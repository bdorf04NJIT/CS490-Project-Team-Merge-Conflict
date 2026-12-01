"""Rating and review-volume trends for the currently persisted, owned review dataset.

This service intentionally uses source review dates, *not* ingestion timestamps.
Only ISO-8601 dates are eligible; strings such as '2 months ago' are excluded rather
than guessed. This is sampled-review analysis, not a place's historical Google rating.
"""

import re
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import NotFound
from ..models import AnalysisTarget, Review

# ISO calendar date, optionally followed by a valid ISO time and UTC offset.
# Avoid treating provider-relative strings as review dates.
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[Tt ].+)?$")
MAX_EXAMPLES_PER_MONTH = 5
MAX_FILLED_MONTHS = 120


def _month_from_date(value):
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not ISO_DATE.fullmatch(text):
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
        # ISO timestamp with timezone is grouped by calendar month in UTC.
        # For a date-only/naive value the source has not supplied timezone details:
        # take its calendar date as written, without inventing a timezone.
        if when.tzinfo is not None:
            when = when.astimezone(UTC)
        return when.strftime("%Y-%m")
    except (ValueError, OverflowError):
        return None


def _month_range(first, last):
    year, month = map(int, first.split("-"))
    end_year, end_month = map(int, last.split("-"))
    while (year, month) <= (end_year, end_month):
        yield f"{year:04d}-{month:02d}"
        month += 1
        if month == 13:
            month = 1
            year += 1


def _category(rating):
    # Rating-based groups, not AI-predicted sentiment.
    if rating >= 4:
        return "positive"
    if rating >= 3:
        return "neutral"
    return "negative"


def calculate_review_trends(engine, *, owner_id, target_id):
    """Return a complete month series for one owned target, without external API calls.

    At most five REAL persisted review excerpts are included per month, newest first.
    The output never returns another target's reviews and retains all eligible months
    even when intermediate months have zero reviews.
    """
    with Session(engine) as session:
        target = session.scalar(
            select(AnalysisTarget).where(
                AnalysisTarget.id == target_id, AnalysisTarget.owner_id == owner_id
            )
        )
        if target is None:
            raise NotFound("We couldn't find that analysis target.")
        rows = session.scalars(
            select(Review).where(Review.target_id == target_id).order_by(Review.id)
        ).all()

        buckets = defaultdict(list)
        undated = 0
        for row in rows:
            month = _month_from_date(row.review_date)
            if month is None:
                undated += 1
            else:
                buckets[month].append(row)

        periods = []
        if buckets:
            first, last = min(buckets), max(buckets)
            fy, fm = map(int, first.split("-"))
            ly, lm = map(int, last.split("-"))
            span = (ly - fy) * 12 + (lm - fm) + 1
            # Prevent a malformed centuries-wide CSV date range from producing a
            # huge series of empty months. Real months remain present.
            months = _month_range(first, last) if span <= MAX_FILLED_MONTHS else sorted(buckets)
            for month in months:
                group = buckets.get(month, [])
                count = len(group)
                rating_sum = sum(row.rating for row in group)
                positive = sum(_category(row.rating) == "positive" for row in group)
                neutral = sum(_category(row.rating) == "neutral" for row in group)
                negative = count - positive - neutral
                # Date sort is based on validated source dates, not ingestion time.
                examples = sorted(group, key=lambda r: (r.review_date or "", r.id), reverse=True)[
                    :MAX_EXAMPLES_PER_MONTH
                ]
                periods.append(
                    {
                        "period": month,
                        "review_count": count,
                        "rating_sum": round(rating_sum, 3),
                        "average_rating": round(rating_sum / count, 2) if count else None,
                        "positive_count": positive,
                        "neutral_count": neutral,
                        "negative_count": negative,
                        "positive_percent": round(100 * positive / count, 1) if count else None,
                        "examples": [
                            {
                                "id": row.id,
                                "rating": row.rating,
                                "review_date": row.review_date,
                                "reviewer_name": row.reviewer_name,
                                "text": row.text[:300],
                            }
                            for row in examples
                        ],
                    }
                )

        return {
            "target_id": target.id,
            "total_review_count": len(rows),
            "dated_review_count": len(rows) - undated,
            "undated_review_count": undated,
            "granularity": "month",
            "periods": periods,
        }
