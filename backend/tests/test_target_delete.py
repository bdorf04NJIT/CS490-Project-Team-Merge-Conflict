"""S3-005: an owner can permanently delete an analysis; nobody else can.

DELETE /api/targets/<id> hard-deletes the target and everything saved under it:
reviews, ingestion runs, their skip reasons, and saved Q&A history (S3-BR-008).
Another user's id and a missing id get the same 404, and nothing is deleted
(S3-BR-007). Save As copies are independent, so deleting one never touches the other.
"""

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.errors import NotFound
from app.models import AnalysisTarget, IngestionRun, IngestionRunSkipReason, QaEntry, Review
from app.services.review_storage import persist_reviews
from app.services.targets import delete_target

SOURCE_URL = "https://www.google.com/maps/place/Coffee+Shop"
NOT_FOUND = {"error": {"code": "NOT_FOUND", "message": "We couldn't find that analysis target."}}
REVIEWS = [
    {"text": "Great coffee", "rating": 5.0, "source_review_id": "r1"},
    {"text": "Too slow", "rating": 2.0, "source_review_id": "r2"},
]


def engine_of(client):
    return client.application.extensions["database"]


def make_analysis(client, auth_header, user="user-a", name="Target A"):
    """Create a target with reviews, an ingestion run with skip reasons, and a Q&A entry."""
    response = client.post(
        "/api/targets",
        json={"name": name, "platform": "google_maps", "source_url": SOURCE_URL},
        headers=auth_header(user),
    )
    assert response.status_code == 201
    target_id = response.get_json()["id"]
    persist_reviews(
        engine_of(client),
        owner_id=user,
        target_id=target_id,
        reviews=REVIEWS,
        skipped_count=1,
        source_kind="google_maps",
        skip_reasons={"missing_text": 1},
    )
    with Session(engine_of(client)) as session, session.begin():
        session.add(
            QaEntry(
                target_id=target_id,
                question="How is the coffee?",
                status="answered",
                answer="Great.",
                review_ids=[],
                reviews_considered=2,
            )
        )
    return target_id


def row_counts(client, target_id):
    """Count every row saved under one target, by table."""
    with Session(engine_of(client)) as session:
        run_ids = select(IngestionRun.id).where(IngestionRun.target_id == target_id)
        return {
            "targets": session.scalar(select(func.count()).where(AnalysisTarget.id == target_id)),
            "reviews": session.scalar(select(func.count()).where(Review.target_id == target_id)),
            "runs": session.scalar(select(func.count()).where(IngestionRun.target_id == target_id)),
            "skip_reasons": session.scalar(
                select(func.count()).where(IngestionRunSkipReason.ingestion_run_id.in_(run_ids))
            ),
            "qa_entries": session.scalar(
                select(func.count()).where(QaEntry.target_id == target_id)
            ),
        }


def total_rows(client):
    with Session(engine_of(client)) as session:
        return {
            model.__tablename__: session.scalar(select(func.count()).select_from(model))
            for model in (AnalysisTarget, Review, IngestionRun, IngestionRunSkipReason, QaEntry)
        }


ALL_PRESENT = {"targets": 1, "reviews": 2, "runs": 1, "skip_reasons": 1, "qa_entries": 1}
ALL_GONE = {"targets": 0, "reviews": 0, "runs": 0, "skip_reasons": 0, "qa_entries": 0}


def delete(client, auth_header, target_id, user="user-a"):
    return client.delete(f"/api/targets/{target_id}", headers=auth_header(user))


def test_sqlite_test_database_enforces_foreign_keys(client):
    # Tests run on SQLite; with this on, they behave like Postgres for FKs and cascades.
    with engine_of(client).connect() as connection:
        assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_owner_can_delete_own_analysis(client, auth_header):
    target_id = make_analysis(client, auth_header)
    response = delete(client, auth_header, target_id)
    assert response.status_code == 204
    assert response.data == b""


def test_deleted_analysis_is_no_longer_listed_or_openable(client, auth_header):
    target_id = make_analysis(client, auth_header)
    assert delete(client, auth_header, target_id).status_code == 204

    listed = client.get("/api/targets", headers=auth_header("user-a")).get_json()["targets"]
    assert target_id not in [target["id"] for target in listed]

    response = client.get(f"/api/targets/{target_id}", headers=auth_header("user-a"))
    assert response.status_code == 404
    assert response.get_json() == NOT_FOUND


@pytest.mark.parametrize(
    "path", ["reviews", "summary", "questions", "exports/csv", "exports/markdown"]
)
def test_deleted_analysis_data_is_no_longer_retrievable(client, auth_header, path):
    target_id = make_analysis(client, auth_header)
    assert delete(client, auth_header, target_id).status_code == 204

    response = client.get(f"/api/targets/{target_id}/{path}", headers=auth_header("user-a"))
    assert response.status_code == 404
    assert response.get_json() == NOT_FOUND


def test_delete_removes_reviews_runs_skip_reasons_and_qa_history(client, auth_header):
    target_id = make_analysis(client, auth_header)
    assert row_counts(client, target_id) == ALL_PRESENT

    assert delete(client, auth_header, target_id).status_code == 204

    assert row_counts(client, target_id) == ALL_GONE
    assert set(total_rows(client).values()) == {0}


def test_other_user_cannot_delete_and_nothing_is_removed(client, auth_header):
    target_id = make_analysis(client, auth_header)
    response = delete(client, auth_header, target_id, user="user-b")

    assert response.status_code == 404
    assert response.get_json() == NOT_FOUND
    assert row_counts(client, target_id) == ALL_PRESENT
    opened = client.get(f"/api/targets/{target_id}", headers=auth_header("user-a"))
    assert opened.status_code == 200
    assert opened.get_json()["review_count"] == 2


def test_denied_and_missing_targets_look_the_same(client, auth_header):
    target_id = make_analysis(client, auth_header)
    denied = delete(client, auth_header, target_id, user="user-b")
    missing = delete(client, auth_header, "no-such-target", user="user-b")
    assert denied.status_code == missing.status_code == 404
    assert denied.get_json() == missing.get_json() == NOT_FOUND


def test_delete_requires_authentication(client, auth_header):
    target_id = make_analysis(client, auth_header)
    response = client.delete(f"/api/targets/{target_id}")
    assert response.status_code == 401
    assert row_counts(client, target_id) == ALL_PRESENT


def test_deleting_twice_returns_not_found(client, auth_header):
    target_id = make_analysis(client, auth_header)
    assert delete(client, auth_header, target_id).status_code == 204
    second = delete(client, auth_header, target_id)
    assert second.status_code == 404
    assert second.get_json() == NOT_FOUND


def test_deleting_one_analysis_leaves_the_others_intact(client, auth_header):
    doomed = make_analysis(client, auth_header, name="Doomed")
    kept = make_analysis(client, auth_header, name="Kept")
    other_users = make_analysis(client, auth_header, user="user-b", name="B's")

    assert delete(client, auth_header, doomed).status_code == 204

    assert row_counts(client, kept) == ALL_PRESENT
    assert row_counts(client, other_users) == ALL_PRESENT
    listed = client.get("/api/targets", headers=auth_header("user-a")).get_json()["targets"]
    assert [target["id"] for target in listed] == [kept]
    questions = client.get(f"/api/targets/{kept}/questions", headers=auth_header("user-a"))
    assert [entry["question"] for entry in questions.get_json()["questions"]] == [
        "How is the coffee?"
    ]


def save_as(client, auth_header, source_id, name="Backup"):
    response = client.post(
        f"/api/targets/{source_id}/copies", json={"name": name}, headers=auth_header("user-a")
    )
    assert response.status_code == 201
    return response.get_json()["id"]


def review_texts(client, auth_header, target_id):
    response = client.get(f"/api/targets/{target_id}/reviews", headers=auth_header("user-a"))
    assert response.status_code == 200
    return sorted(review["text"] for review in response.get_json()["reviews"])


def test_deleting_a_save_as_copy_keeps_the_original(client, auth_header):
    source_id = make_analysis(client, auth_header)
    copy_id = save_as(client, auth_header, source_id)

    assert delete(client, auth_header, copy_id).status_code == 204

    assert row_counts(client, copy_id) == ALL_GONE
    assert row_counts(client, source_id) == ALL_PRESENT
    assert review_texts(client, auth_header, source_id) == ["Great coffee", "Too slow"]


def test_deleting_the_original_keeps_its_save_as_copy(client, auth_header):
    source_id = make_analysis(client, auth_header)
    copy_id = save_as(client, auth_header, source_id)

    assert delete(client, auth_header, source_id).status_code == 204

    assert row_counts(client, source_id) == ALL_GONE
    assert client.get(f"/api/targets/{copy_id}", headers=auth_header("user-a")).status_code == 200
    assert review_texts(client, auth_header, copy_id) == ["Great coffee", "Too slow"]


def test_service_deletes_children_itself_without_relying_on_cascade(client, auth_header):
    # A plain SQLite engine does not enforce foreign keys, so ON DELETE CASCADE never
    # fires: any child row left behind here would be an orphan the service missed.
    target_id = make_analysis(client, auth_header)
    raw_engine = create_engine(client.application.config["DATABASE_URL"])
    try:
        with raw_engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 0
        delete_target(raw_engine, owner_id="user-a", target_id=target_id)
    finally:
        raw_engine.dispose()

    assert row_counts(client, target_id) == ALL_GONE
    assert set(total_rows(client).values()) == {0}


def test_service_raises_not_found_for_a_foreign_target(client, auth_header):
    target_id = make_analysis(client, auth_header)
    with pytest.raises(NotFound):
        delete_target(engine_of(client), owner_id="user-b", target_id=target_id)
    assert row_counts(client, target_id) == ALL_PRESENT
