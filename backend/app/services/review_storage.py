"""Atomic persistence and tenant-isolated reads for imported customer reviews."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..errors import NotFound
from ..models import AnalysisTarget, IngestionRun, IngestionRunSkipReason, Review
from .review_normalization import review_fingerprint


def _owned_target(session, *, target_id, owner_id, lock=False):
    query = select(AnalysisTarget).where(
        AnalysisTarget.id == target_id, AnalysisTarget.owner_id == owner_id
    )
    if lock:
        # Postgres: SELECT ... FOR UPDATE. SQLite (tests) has no row locks and ignores it.
        query = query.with_for_update()
    target = session.scalar(query)
    if target is None:
        raise NotFound("We couldn't find that analysis target.")
    return target


class _ReviewIdentities:
    """The source reviews a target already holds, for duplicate detection (S3-011).

    A review with a stable `source_review_id` is identified by that id. A review without
    one is identified by `review_fingerprint`. The fingerprint also links the two
    strategies, so a review first saved without an id (e.g. a CSV row) still matches the
    same review later returned with one, and vice versa. Two reviews that both carry ids
    are only ever compared by id, so distinct provider reviews are never merged.
    """

    def __init__(self, stored):
        self.ids = set()
        self.all_fingerprints = set()
        self.idless_fingerprints = set()
        for review in stored:
            self._remember(review)

    def _remember(self, review):
        review_id = review.get("source_review_id")
        fingerprint = review_fingerprint(review)
        self.all_fingerprints.add(fingerprint)
        if review_id is None:
            self.idless_fingerprints.add(fingerprint)
        else:
            self.ids.add(review_id)

    def add_if_new(self, review):
        """Return True and remember `review` unless it matches one already held."""
        review_id = review.get("source_review_id")
        fingerprint = review_fingerprint(review)
        if review_id is None:
            duplicate = fingerprint in self.all_fingerprints
        else:
            duplicate = review_id in self.ids or fingerprint in self.idless_fingerprints
        if not duplicate:
            self._remember(review)
        return not duplicate


def _run_output(run):
    return {
        "id": run.id,
        "target_id": run.target_id,
        "source_kind": run.source_kind,
        "status": run.status,
        "total_count": run.total_count,
        "imported_count": run.imported_count,
        "skipped_count": run.skipped_count,
        # S3-009: usable reviews the run received that the dataset already had. Derived
        # from the stored counts (total = new + already saved + skipped), so older runs
        # report it too and no schema change is needed.
        "already_saved_count": max(run.total_count - run.imported_count - run.skipped_count, 0),
        "skip_reasons": {item.reason: item.count for item in run.skip_reasons},
        "message": run.message,
        "started_at": run.started_at.isoformat(),
        "completed_at": run.completed_at.isoformat(),
    }


def _reason_rows(skip_reasons):
    return [
        IngestionRunSkipReason(reason=reason, count=count)
        for reason, count in sorted((skip_reasons or {}).items())
        if count > 0
    ]


def persist_reviews(
    engine, *, owner_id, target_id, reviews, skipped_count, source_kind, skip_reasons=None
):
    """Commit run and normalized reviews as one transaction; never replace old reviews."""
    if not reviews:
        raise ValueError("No valid reviews to persist")
    with Session(engine) as session, session.begin():
        # Lock the target row so concurrent refreshes of one target run one at a time;
        # otherwise both could read the same stored identities and insert the same review.
        _owned_target(session, target_id=target_id, owner_id=owner_id, lock=True)
        identities = _ReviewIdentities(
            session.execute(
                select(
                    Review.source_review_id,
                    Review.source_name,
                    Review.reviewer_name,
                    Review.review_date,
                    Review.rating,
                    Review.text,
                ).where(Review.target_id == target_id)
            ).mappings()
        )
        # Re-ingesting a target must not save the same source review twice (S3-011).
        new_reviews = [review for review in reviews if identities.add_if_new(review)]
        already_saved = len(reviews) - len(new_reviews)
        if skipped_count:
            message = "Import completed with skipped reviews."
        elif already_saved:
            message = f"Import succeeded. {already_saved} reviews were already saved."
        else:
            message = "Import succeeded."
        run = IngestionRun(
            target_id=target_id,
            source_kind=source_kind,
            status="partial" if skipped_count else "succeeded",
            total_count=len(reviews) + skipped_count,
            imported_count=len(new_reviews),
            skipped_count=skipped_count,
            message=message,
            skip_reasons=_reason_rows(skip_reasons),
        )
        session.add(run)
        session.flush()
        for review in new_reviews:
            session.add(Review(target_id=target_id, ingestion_run_id=run.id, **review))
        session.flush()
        return _run_output(run)


def record_failed_run(
    engine,
    *,
    owner_id,
    target_id,
    source_kind,
    message,
    total_count=0,
    skipped_count=0,
    skip_reasons=None,
):
    """Record a run that added no reviews; rejected records still keep their counts."""
    with Session(engine) as session, session.begin():
        _owned_target(session, target_id=target_id, owner_id=owner_id)
        run = IngestionRun(
            target_id=target_id,
            source_kind=source_kind,
            status="failed",
            total_count=total_count,
            imported_count=0,
            skipped_count=skipped_count,
            message=message[:500],
            skip_reasons=_reason_rows(skip_reasons),
        )
        session.add(run)
        session.flush()
        return _run_output(run)


def latest_run(engine, *, owner_id, target_id):
    with Session(engine) as session:
        _owned_target(session, target_id=target_id, owner_id=owner_id)
        run = session.scalar(
            select(IngestionRun)
            .where(IngestionRun.target_id == target_id)
            .order_by(IngestionRun.started_at.desc(), IngestionRun.id.desc())
            .limit(1)
        )
        return _run_output(run) if run else None


def count_reviews(engine, *, owner_id, target_id):
    """Size of the target's current review dataset: every review saved by any run.

    S3-009: a refresh adds to this dataset rather than replacing it, so this is the
    number a user sees as "current dataset" before and after re-ingesting.
    """
    with Session(engine) as session:
        _owned_target(session, target_id=target_id, owner_id=owner_id)
        return session.scalar(select(func.count(Review.id)).where(Review.target_id == target_id))


def list_reviews(engine, *, owner_id, target_id, offset=0):
    """Return at most 100 reviews; an unfamiliar target returns only NotFound."""
    with Session(engine) as session:
        _owned_target(session, target_id=target_id, owner_id=owner_id)
        rows = session.scalars(
            select(Review)
            .where(Review.target_id == target_id)
            .order_by(Review.created_at.desc(), Review.id.desc())
            .offset(offset)
            .limit(100)
        ).all()
        return [
            {
                "id": row.id,
                "text": row.text,
                "rating": row.rating,
                "source_review_id": row.source_review_id,
                "reviewer_name": row.reviewer_name,
                "review_date": row.review_date,
                "review_url": row.review_url,
                "source_name": row.source_name,
            }
            for row in rows
        ]
