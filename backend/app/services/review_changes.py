"""Deterministic, evidence-backed change detection for saved review samples.

S3-023 builds on S3-022; periods use original review dates rather than ingestion
history. Values describe collected samples, not a place's historical Google rating.
No LLM, external service call, schema modification, or write is performed.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import NotFound, ValidationError
from ..models import AnalysisTarget, Review
from .review_trends import _month_from_date

ALLOWED_WINDOWS = (1, 3, 6)
MIN_REVIEWS = 5
MIN_RATING_DELTA = 0.5
MIN_NEGATIVE_SHARE_POINTS = 15.0
MIN_VOLUME_CHANGE_PERCENT = 50.0
MIN_VOLUME_CHANGE_ABSOLUTE = 5
EVIDENCE_LIMIT = 3


def _index(month):
    year, number = (int(part) for part in month.split("-"))
    return year * 12 + number - 1


def _label(index):
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _metrics(rows, first, last):
    count = len(rows)
    negative_count = sum(row.rating < 3 for row in rows)
    return {
        "start_month": _label(first),
        "end_month": _label(last),
        "review_count": count,
        "average_rating": round(sum(row.rating for row in rows) / count, 2) if count else None,
        "negative_count": negative_count,
        "negative_share_percent": round(100 * negative_count / count, 1) if count else None,
    }


def _evidence(previous, current, *, kind, direction):
    """Up to three original reviews, prioritizing examples relevant to the signal.

    The evidence illustrates the rating groups in the two windows; it never claims
    to prove the cause of a numeric change.
    """

    def newest(items):
        return sorted(items, key=lambda item: (item.review_date or "", item.id), reverse=True)

    def relevant(items, window):
        if kind == "volume":
            return newest(items)
        if kind == "negative_share":
            want_negative = (direction == "up") if window == "current" else (direction == "down")
        else:
            want_negative = (direction == "down") if window == "current" else (direction == "up")
        preferred = [item for item in items if (item.rating < 3) == want_negative]
        others = [item for item in items if (item.rating < 3) != want_negative]
        return newest(preferred) + newest(others)

    # A signal normally shows two current examples and one prior example. For a
    # tiny sample both windows still require MIN_REVIEWS, so this is always safe.
    chosen = [(item, "current") for item in relevant(current, "current")[:2]]
    chosen += [(item, "previous") for item in relevant(previous, "previous")[:1]]
    return [
        {
            "id": row.id,
            "window": window,
            "rating": row.rating,
            "review_date": row.review_date,
            "reviewer_name": row.reviewer_name,
            "text": row.text[:300],
        }
        for row, window in chosen[:EVIDENCE_LIMIT]
    ]


def _finding(kind, old, new, delta, unit, previous, current):
    direction = "up" if delta > 0 else "down"
    titles = {
        "rating": "Average rating increased" if direction == "up" else "Average rating decreased",
        "negative_share": (
            "Low-star review share increased"
            if direction == "up"
            else "Low-star review share decreased"
        ),
        "volume": "Review volume increased" if direction == "up" else "Review volume decreased",
    }
    return {
        "kind": kind,
        "direction": direction,
        "title": titles[kind],
        "previous_value": round(old, 2),
        "current_value": round(new, 2),
        "delta": round(delta, 2),
        "unit": unit,
        "evidence": _evidence(previous, current, kind=kind, direction=direction),
    }


def detect_review_changes(rows, *, target_id, window_months, undated_count=0):
    """Pure comparison core; accepts persisted Review instances or test doubles."""
    dated = []
    for row in rows:
        month = _month_from_date(row.review_date)
        if month is None:
            undated_count += 1
        else:
            dated.append((_index(month), row))

    thresholds = {
        "minimum_reviews_per_window": MIN_REVIEWS,
        "rating_delta_stars": MIN_RATING_DELTA,
        "negative_share_delta_percentage_points": MIN_NEGATIVE_SHARE_POINTS,
        "volume_delta_percent": MIN_VOLUME_CHANGE_PERCENT,
        "volume_delta_reviews": MIN_VOLUME_CHANGE_ABSOLUTE,
    }
    base = {
        "target_id": target_id,
        "window_months": window_months,
        "anchor_month": _label(max(m for m, _ in dated)) if dated else None,
        "dated_review_count": len(dated),
        "undated_review_count": undated_count,
        "thresholds": thresholds,
        "findings": [],
    }
    if not dated:
        return {**base, "status": "no_dated_reviews", "previous": None, "current": None}

    last = max(month for month, _ in dated)
    previous_start = last - 2 * window_months + 1
    previous_end = last - window_months
    current_start = previous_end + 1
    current_end = last
    previous = [row for month, row in dated if previous_start <= month <= previous_end]
    current = [row for month, row in dated if current_start <= month <= current_end]
    previous_stats = _metrics(previous, previous_start, previous_end)
    current_stats = _metrics(current, current_start, current_end)
    result = {**base, "previous": previous_stats, "current": current_stats}

    # We deliberately avoid declaring a change from sparse / empty windows.
    if len(previous) < MIN_REVIEWS or len(current) < MIN_REVIEWS:
        return {**result, "status": "insufficient_data"}

    previous_average = sum(row.rating for row in previous) / len(previous)
    current_average = sum(row.rating for row in current) / len(current)
    rating_delta = current_average - previous_average
    previous_negative_share = 100 * sum(row.rating < 3 for row in previous) / len(previous)
    current_negative_share = 100 * sum(row.rating < 3 for row in current) / len(current)
    negative_delta = current_negative_share - previous_negative_share
    volume_delta = 100 * (len(current) - len(previous)) / len(previous)

    findings = []
    if abs(rating_delta) >= MIN_RATING_DELTA - 1e-9:
        findings.append(
            _finding(
                "rating",
                previous_average,
                current_average,
                rating_delta,
                "stars",
                previous,
                current,
            )
        )
    if abs(negative_delta) >= MIN_NEGATIVE_SHARE_POINTS - 1e-9:
        findings.append(
            _finding(
                "negative_share",
                previous_negative_share,
                current_negative_share,
                negative_delta,
                "percentage_points",
                previous,
                current,
            )
        )
    if (
        abs(volume_delta) >= MIN_VOLUME_CHANGE_PERCENT - 1e-9
        and abs(len(current) - len(previous)) >= MIN_VOLUME_CHANGE_ABSOLUTE
    ):
        findings.append(
            _finding(
                "volume", len(previous), len(current), volume_delta, "percent", previous, current
            )
        )
    return {**result, "status": "ready", "findings": findings}


def calculate_review_changes(engine, *, owner_id, target_id, window_months=3):
    if type(window_months) is not int or window_months not in ALLOWED_WINDOWS:
        raise ValidationError("Choose a comparison window of 1, 3, or 6 months.")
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
        return detect_review_changes(rows, target_id=target.id, window_months=window_months)
