"""S3-014: a grounded answer returns the set of reviews it is based on.

The team's context strategy sends the target's persisted reviews directly (S2-010), so
the "matching" set is the reviews the model cites in its structured reply. These tests
prove that each matching review is a real persisted Review record that was sent to the
model, scoped to the owner and target, and that nothing the model invents can appear.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import create_app
from app.models import AnalysisTarget, Base, IngestionRun, Review
from app.services.review_qa import answer_question

# Must match the secret the auth_header fixture signs tokens with (tests/conftest.py).
SECRET = "test-secret-at-least-32-bytes-long!!"


class FakeGemini:
    def __init__(self, reply):
        self._reply = reply

    def answer(self, *, system_prompt, user_content):
        return self._reply


@pytest.fixture
def engine():
    eng = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


def make_target(engine, target_id, *, owner_id="user-a"):
    with Session(engine) as session, session.begin():
        session.add(
            AnalysisTarget(
                id=target_id,
                owner_id=owner_id,
                name=target_id.upper(),
                platform="google_maps",
                source_url="https://www.google.com/maps/place/Coffee+Shop",
            )
        )


def seed(engine, target_id, specs):
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        run = IngestionRun(
            target_id=target_id,
            source_kind="google_maps_csv",
            status="succeeded",
            total_count=len(specs),
        )
        session.add(run)
        session.flush()
        for index, spec in enumerate(specs):
            session.add(
                Review(
                    target_id=target_id,
                    ingestion_run_id=run.id,
                    created_at=now - timedelta(minutes=index),
                    **spec,
                )
            )


REVIEWS = [
    {
        "id": "slow-1",
        "rating": 2,
        "text": "We waited 40 minutes.",
        "reviewer_name": "Ana",
        "review_date": "2026-10-01",
    },
    {
        "id": "slow-2",
        "rating": 1,
        "text": "Service was so slow.",
        "reviewer_name": "Ben",
        "review_date": None,
    },
    {"id": "food-1", "rating": 5, "text": "Great chicken.", "reviewer_name": None},
]


def ask(engine, reply, **kwargs):
    return answer_question(
        engine,
        FakeGemini(reply),
        owner_id="user-a",
        target_id="a",
        payload={"question": "What do people complain about?"},
        **kwargs,
    )


@pytest.fixture
def dataset(engine):
    make_target(engine, "a")
    seed(engine, "a", REVIEWS)
    return engine


def test_matching_reviews_are_the_persisted_records_in_citation_order(dataset):
    result = ask(
        dataset,
        '{"status": "answered", "answer": "Service is slow.", "review_ids": ["slow-2", "slow-1"]}',
    )

    assert result["matching_reviews"] == [
        {
            "id": "slow-2",
            "text": "Service was so slow.",
            "rating": 1,
            "reviewer_name": "Ben",
            "review_date": None,
        },
        {
            "id": "slow-1",
            "text": "We waited 40 minutes.",
            "rating": 2,
            "reviewer_name": "Ana",
            "review_date": "2026-10-01",
        },
    ]
    # The matching set is a subset of what was considered, never the whole dataset.
    assert result["reviews_considered"] == 3


def test_invented_and_duplicate_citations_never_become_matching_reviews(dataset):
    result = ask(
        dataset,
        '{"status": "answered", "answer": "Slow.", "review_ids": ["slow-1", "fake", "slow-1"]}',
    )

    assert [review["id"] for review in result["matching_reviews"]] == ["slow-1"]


@pytest.mark.parametrize("status", ["insufficient_evidence", "out_of_scope"])
def test_answers_that_are_not_grounded_have_no_matching_reviews(dataset, status):
    result = ask(
        dataset, f'{{"status": "{status}", "answer": "Not covered.", "review_ids": ["slow-1"]}}'
    )

    assert result["matching_reviews"] == []


def test_answered_reply_without_valid_citations_has_no_matching_reviews(dataset):
    result = ask(dataset, '{"status": "answered", "answer": "Slow.", "review_ids": []}')

    assert result["matching_reviews"] == []


def test_reviews_from_another_target_or_user_cannot_be_matched(dataset):
    make_target(dataset, "b")
    seed(dataset, "b", [{"id": "other-target", "rating": 1, "text": "Slow."}])
    make_target(dataset, "c", owner_id="user-b")
    seed(dataset, "c", [{"id": "other-user", "rating": 1, "text": "Slow."}])

    result = ask(
        dataset,
        '{"status": "answered", "answer": "Slow.",'
        ' "review_ids": ["other-target", "other-user", "slow-1"]}',
    )

    assert [review["id"] for review in result["matching_reviews"]] == ["slow-1"]


def test_review_left_out_of_the_context_cannot_be_matched(dataset):
    # Only the newest review fits the character budget, so the others were never sent.
    result = ask(
        dataset,
        '{"status": "answered", "answer": "Slow.", "review_ids": ["slow-1", "slow-2"]}',
        max_context_chars=25,
    )

    assert [review["id"] for review in result["matching_reviews"]] == ["slow-1"]
    assert result["reviews_considered"] == 1


def test_matching_reviews_are_returned_over_the_api(tmp_path, auth_header):
    app = create_app(
        {
            "TESTING": True,
            "JWT_SECRET": SECRET,
            "SUPABASE_URL": "https://test.supabase.co",
            "DATABASE_URL": f"sqlite:///{tmp_path / 'qa.db'}",
        }
    )
    app.extensions["gemini"] = FakeGemini(
        '{"status": "answered", "answer": "Great chicken.", "review_ids": ["food-1"]}'
    )
    engine = app.extensions["database"]
    Base.metadata.create_all(engine)
    make_target(engine, "a")
    seed(engine, "a", REVIEWS)

    response = app.test_client().post(
        "/api/targets/a/questions", json={"question": "Food?"}, headers=auth_header("user-a")
    )

    assert response.status_code == 200
    assert response.get_json()["matching_reviews"] == [
        {
            "id": "food-1",
            "text": "Great chicken.",
            "rating": 5,
            "reviewer_name": None,
            "review_date": None,
        }
    ]
    engine.dispose()
