"""S3-006: questions and ReviewLens responses are saved as part of the analysis.

Service tests use an in-memory SQLite database and a fake Gemini, so no model is called.
They prove every successful reply (answered, insufficient_evidence, out_of_scope) is saved
with its question, answer, and timestamp on the target it was asked about; that evidence
is stored as review ids only and resolved within the same target on read; and that
failures (validation, missing/foreign target, empty dataset, model failure) save nothing.
"""

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from test_review_qa import FakeGemini, make_target, seed_reviews

from app import create_app
from app.errors import NotFound, QaUnavailable, ValidationError
from app.models import AnalysisTarget, Base, QaEntry, Review
from app.services.qa_history import list_history, record_answer
from app.services.review_qa import answer_question
from app.services.targets import save_as_target

# Must match the secret the auth_header fixture signs tokens with (tests/conftest.py).
SECRET = "test-secret-at-least-32-bytes-long!!"

NOT_FOUND = {"error": {"code": "NOT_FOUND", "message": "We couldn't find that analysis target."}}

ANSWERED = '{"status": "answered", "answer": "Good coffee.", "review_ids": ["r1"]}'
OUT_OF_SCOPE = (
    '{"status": "out_of_scope", "answer": "I only answer about reviews.", "review_ids": ["r1"]}'
)
INSUFFICIENT = '{"status": "insufficient_evidence", "answer": "Not covered.", "review_ids": ["r1"]}'


@pytest.fixture
def engine():
    eng = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


def setup_target(engine, target_id="a", *, owner_id="user-a", prefix="r"):
    make_target(engine, owner_id=owner_id, target_id=target_id)
    seed_reviews(
        engine,
        target_id,
        [
            {"id": f"{prefix}1", "text": "Good coffee", "rating": 5},
            {"id": f"{prefix}2", "text": "Slow service", "rating": 2},
        ],
        owner_id=owner_id,
    )


def ask(engine, reply, *, question="How is the coffee?", target_id="a", owner_id="user-a"):
    return answer_question(
        engine,
        FakeGemini(reply),
        owner_id=owner_id,
        target_id=target_id,
        payload={"question": question},
    )


def saved_entries(engine):
    with Session(engine) as session:
        return session.scalars(select(QaEntry).order_by(QaEntry.id)).all()


def entry_count(engine):
    with Session(engine) as session:
        return session.scalar(select(func.count(QaEntry.id)))


# --- saving successful replies --------------------------------------------------------------


def test_answered_reply_is_saved_with_question_answer_and_timestamp(engine):
    setup_target(engine)

    result = ask(engine, ANSWERED, question="  How is the coffee?  ")

    [entry] = saved_entries(engine)
    assert entry.target_id == "a"
    assert entry.question == "How is the coffee?"
    assert entry.status == "answered"
    assert entry.answer == "Good coffee."
    assert entry.review_ids == ["r1"]
    assert entry.reviews_considered == 2
    assert entry.created_at is not None
    # The reply carries the saved entry's identity and timestamp.
    assert result["id"] == str(entry.id)
    assert result["created_at"]


@pytest.mark.parametrize(
    ("reply", "status"),
    [(OUT_OF_SCOPE, "out_of_scope"), (INSUFFICIENT, "insufficient_evidence")],
)
def test_declined_replies_are_saved_without_evidence(engine, reply, status):
    setup_target(engine)

    ask(engine, reply)

    [entry] = saved_entries(engine)
    assert entry.status == status
    assert entry.review_ids == []
    [history] = list_history(engine, owner_id="user-a", target_id="a")
    assert history["status"] == status
    assert history["matching_reviews"] == []


def test_saved_evidence_is_review_ids_only_not_review_text(engine):
    setup_target(engine)
    ask(engine, '{"status": "answered", "answer": "Mixed.", "review_ids": ["r1", "r2"]}')

    with Session(engine) as session:
        stored = session.execute(select(QaEntry.review_ids)).scalar_one()
    assert stored == ["r1", "r2"]
    assert "Good coffee" not in str(stored)


# --- failures save nothing ------------------------------------------------------------------


@pytest.mark.parametrize("reply", [QaUnavailable(), "not json", '{"status": "nope"}'])
def test_model_failure_saves_nothing(engine, reply):
    setup_target(engine)

    with pytest.raises(QaUnavailable):
        ask(engine, reply)

    assert entry_count(engine) == 0


def test_blank_question_saves_nothing(engine):
    setup_target(engine)

    with pytest.raises(ValidationError):
        ask(engine, ANSWERED, question="   ")

    assert entry_count(engine) == 0


def test_empty_dataset_saves_nothing(engine):
    make_target(engine)

    with pytest.raises(ValidationError):
        ask(engine, ANSWERED)

    assert entry_count(engine) == 0


def test_non_owner_question_is_not_found_and_saves_nothing(engine):
    setup_target(engine)

    with pytest.raises(NotFound):
        ask(engine, ANSWERED, owner_id="user-b")

    assert entry_count(engine) == 0


# --- target association ---------------------------------------------------------------------


def test_entry_belongs_to_the_target_it_was_asked_about(engine):
    setup_target(engine, "a")
    setup_target(engine, "b", prefix="b")

    ask(engine, ANSWERED, question="Question for A", target_id="a")
    ask(
        engine,
        '{"status": "answered", "answer": "B answer.", "review_ids": ["b2"]}',
        question="Question for B",
        target_id="b",
    )

    history_a = list_history(engine, owner_id="user-a", target_id="a")
    history_b = list_history(engine, owner_id="user-a", target_id="b")
    assert [entry["question"] for entry in history_a] == ["Question for A"]
    assert [entry["question"] for entry in history_b] == ["Question for B"]
    assert history_b[0]["review_ids"] == ["b2"]


def test_history_of_another_users_target_is_not_found(engine):
    setup_target(engine)
    ask(engine, ANSWERED)

    with pytest.raises(NotFound):
        list_history(engine, owner_id="user-b", target_id="a")


def test_target_deleted_before_saving_raises_not_found(engine):
    setup_target(engine)
    with Session(engine) as session, session.begin():
        session.delete(session.get(AnalysisTarget, "a"))

    result = {"status": "answered", "answer": "x", "review_ids": [], "reviews_considered": 2}
    with pytest.raises(NotFound):
        record_answer(engine, owner_id="user-a", target_id="a", question="q", result=result)

    assert entry_count(engine) == 0


def test_target_deleted_while_the_model_answers_saves_nothing(engine):
    setup_target(engine)

    class DeletingGemini:
        def answer(self, *, system_prompt, user_content):
            with Session(engine) as session, session.begin():
                session.delete(session.get(AnalysisTarget, "a"))
            return ANSWERED

    with pytest.raises(NotFound):
        answer_question(
            engine, DeletingGemini(), owner_id="user-a", target_id="a", payload={"question": "q"}
        )

    assert entry_count(engine) == 0


# --- reading history ------------------------------------------------------------------------


def test_history_is_returned_in_the_order_it_was_asked(engine):
    setup_target(engine)
    for question in ["first", "second", "third"]:
        ask(engine, ANSWERED, question=question)

    history = list_history(engine, owner_id="user-a", target_id="a")

    assert [entry["question"] for entry in history] == ["first", "second", "third"]
    assert history[0]["matching_reviews"] == [
        {
            "id": "r1",
            "text": "Good coffee",
            "rating": 5,
            "reviewer_name": None,
            "review_date": None,
        }
    ]


def test_unresolvable_and_foreign_review_ids_are_dropped_on_read(engine):
    setup_target(engine, "a")
    setup_target(engine, "b", prefix="b")
    with Session(engine) as session, session.begin():
        session.add(
            QaEntry(
                target_id="a",
                question="q",
                status="answered",
                answer="x",
                review_ids=["gone", "r2", "b1"],
                reviews_considered=2,
            )
        )

    [entry] = list_history(engine, owner_id="user-a", target_id="a")

    # "gone" no longer exists and "b1" belongs to another analysis; neither is shown.
    assert entry["review_ids"] == ["r2"]
    assert [review["id"] for review in entry["matching_reviews"]] == ["r2"]


def test_evidence_shows_the_current_review_text(engine):
    setup_target(engine)
    ask(engine, ANSWERED)
    with Session(engine) as session, session.begin():
        session.get(Review, "r1").text = "Good coffee, updated on refresh"

    [entry] = list_history(engine, owner_id="user-a", target_id="a")

    assert entry["matching_reviews"][0]["text"] == "Good coffee, updated on refresh"


def test_save_as_copy_starts_with_no_history_and_source_keeps_its_own(engine):
    setup_target(engine)
    ask(engine, ANSWERED, question="Before the copy")

    copy = save_as_target(engine, owner_id="user-a", target_id="a", name="Copy")

    assert list_history(engine, owner_id="user-a", target_id=copy["id"]) == []
    source = list_history(engine, owner_id="user-a", target_id="a")
    assert [entry["question"] for entry in source] == ["Before the copy"]


# --- HTTP boundary: GET /api/targets/<id>/questions -----------------------------------------


@pytest.fixture
def qa_app(tmp_path, monkeypatch):
    """App whose Gemini extension is a FakeGemini, so no model is called."""
    monkeypatch.setenv("SERPAPI_API_KEY", "")
    monkeypatch.setenv("SERPAPI_API_KEYS", "")
    app = create_app(
        {
            "TESTING": True,
            "JWT_SECRET": SECRET,
            "SUPABASE_URL": "https://test.supabase.co",
            "DATABASE_URL": f"sqlite:///{tmp_path / 'qa.db'}",
        }
    )
    app.extensions["gemini"] = FakeGemini(ANSWERED)
    engine = app.extensions["database"]
    Base.metadata.create_all(engine)
    setup_target(engine)
    yield app
    engine.dispose()


def test_history_requires_authentication(qa_app):
    response = qa_app.test_client().get("/api/targets/a/questions")
    assert response.status_code == 401


def test_other_users_history_is_not_found(qa_app, auth_header):
    client = qa_app.test_client()
    client.post("/api/targets/a/questions", json={"question": "q"}, headers=auth_header("user-a"))

    response = client.get("/api/targets/a/questions", headers=auth_header("user-b"))

    assert response.status_code == 404
    assert response.get_json() == NOT_FOUND
    assert b"Good coffee" not in response.data


def test_api_round_trip_returns_saved_questions_in_order(qa_app, auth_header):
    client = qa_app.test_client()
    headers = auth_header("user-a")
    posted = []
    for question in ["How is the coffee?", "Is service fast?"]:
        response = client.post(
            "/api/targets/a/questions", json={"question": question}, headers=headers
        )
        assert response.status_code == 200
        posted.append(response.get_json())

    response = client.get("/api/targets/a/questions", headers=headers)

    assert response.status_code == 200
    questions = response.get_json()["questions"]
    assert [entry["question"] for entry in questions] == ["How is the coffee?", "Is service fast?"]
    assert [entry["id"] for entry in questions] == [reply["id"] for reply in posted]
    first = questions[0]
    assert first["status"] == "answered"
    assert first["answer"] == "Good coffee."
    assert first["review_ids"] == ["r1"]
    assert first["reviews_considered"] == 2
    assert first["matching_reviews"] == posted[0]["matching_reviews"]
    assert first["created_at"]
