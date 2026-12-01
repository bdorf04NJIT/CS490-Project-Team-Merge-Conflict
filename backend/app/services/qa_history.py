"""Saved Q&A history for an analysis (S3-006).

Each successful ReviewLens reply (answered, insufficient_evidence, or out_of_scope) is
stored as a ``QaEntry`` on the target it was asked about: the validated question text,
the status and answer, the cited review ids, how many reviews were considered, and when
it was saved. Validation errors, missing targets, and model failures never reach here.

Evidence is kept as stable references (review id strings), not copied review text. On
read, the ids are resolved in one query scoped to the same target's reviews, so a
citation can only ever show a review from that analysis. Ids that no longer resolve are
dropped, and resolved reviews show their current persisted text.

Ownership comes from the target (there is no owner column): both functions start with
``find_owned_target``, so a missing or foreign target is the usual 404.
"""

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import QaEntry, Review
from .review_summary import active_reviews
from .targets import find_owned_target


def review_record(review):
    """The persisted fields the UI needs to show one matching review (S3-014)."""
    return {
        "id": str(review.id),
        "text": review.text,
        "rating": review.rating,
        "reviewer_name": review.reviewer_name,
        "review_date": review.review_date,
    }


def record_answer(engine, *, owner_id, target_id, question, result):
    """Save one answered question on an owned target and return its id and timestamp.

    Runs in its own short transaction, after the model call. Ownership is checked again
    here, so a target deleted (or never owned) while the model was answering raises
    NotFound instead of a foreign-key error.
    """
    with Session(engine) as session, session.begin():
        find_owned_target(session, owner_id=owner_id, target_id=target_id)
        entry = QaEntry(
            target_id=target_id,
            question=question,
            status=result["status"],
            answer=result["answer"],
            review_ids=[str(review_id) for review_id in result["review_ids"]],
            reviews_considered=result["reviews_considered"],
        )
        session.add(entry)
        session.flush()
        return {"id": str(entry.id), "created_at": entry.created_at.isoformat()}


def list_history(engine, *, owner_id, target_id):
    """Return the saved Q&A entries of an owned target, oldest first."""
    with Session(engine) as session:
        find_owned_target(session, owner_id=owner_id, target_id=target_id)
        entries = session.scalars(
            select(QaEntry).where(QaEntry.target_id == target_id).order_by(QaEntry.id)
        ).all()

        cited = {review_id for entry in entries for review_id in entry.review_ids}
        reviews = {}
        if cited:
            rows = session.scalars(
                active_reviews(owner_id=owner_id, target_id=target_id).where(Review.id.in_(cited))
            ).all()
            reviews = {str(row.id): row for row in rows}

        history = []
        for entry in entries:
            review_ids = [rid for rid in entry.review_ids if rid in reviews]
            history.append(
                {
                    "id": str(entry.id),
                    "question": entry.question,
                    "status": entry.status,
                    "answer": entry.answer,
                    "review_ids": review_ids,
                    "reviews_considered": entry.reviews_considered,
                    "matching_reviews": [review_record(reviews[rid]) for rid in review_ids],
                    "created_at": entry.created_at.isoformat(),
                }
            )
        return history


def clear_history(engine, *, owner_id, target_id):
    """Delete every saved Q&A entry of an owned target; return how many were removed (S3-008).

    Only ``qa_entries`` rows of this target are deleted. The AnalysisTarget, its source
    URL, saved reviews, ingestion runs, and therefore the summary are not touched, and
    other analyses' history is never matched. A missing or foreign target is the usual
    404, raised before anything is deleted.
    """
    with Session(engine) as session, session.begin():
        find_owned_target(session, owner_id=owner_id, target_id=target_id)
        result = session.execute(delete(QaEntry).where(QaEntry.target_id == target_id))
        return result.rowcount
