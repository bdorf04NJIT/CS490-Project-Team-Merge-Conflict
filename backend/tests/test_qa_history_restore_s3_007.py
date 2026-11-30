"""S3-007: reopening an analysis restores its saved Q&A history in the order it was asked.

These tests go through the real HTTP endpoints (auth, routing, ownership, saving, and
reading) on a file-backed SQLite database, with a scripted fake Gemini so no model is
called. Every question and answer carries a distinctive marker (BATTERY-..., SERVICE-...,
OTHER-USER-...), so any history that leaks into the wrong analysis is easy to spot.

Covered rules: S3-BR-010 (history stays with its AnalysisTarget), S3-BR-011 (reopening
restores it), S3-BR-013 (one analysis's history never appears under another).
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_review_qa import seed_reviews

from app import create_app
from app.models import AnalysisTarget, Base, QaEntry

SECRET = "test-secret-at-least-32-bytes-long!!"  # matches conftest.auth_header
SOURCE_URL = "https://www.google.com/maps/place/Example"
NOT_FOUND = {"error": {"code": "NOT_FOUND", "message": "We couldn't find that analysis target."}}


class ScriptedGemini:
    """Fake model: answers each question with the reply registered for its marker.

    The marker is looked up in the user content sent to the model, which contains the
    question. Review texts never contain a marker, so the match is the question's.
    """

    def __init__(self):
        self.replies = {}

    def on(self, marker, answer, review_ids=(), status="answered"):
        self.replies[marker] = json.dumps(
            {"status": status, "answer": answer, "review_ids": list(review_ids)}
        )

    def answer(self, *, system_prompt, user_content):
        for marker, reply in self.replies.items():
            if marker in user_content:
                return reply
        raise AssertionError("no scripted reply for this question")


def make_app(db_path, monkeypatch, gemini):
    monkeypatch.setenv("SERPAPI_API_KEY", "")
    monkeypatch.setenv("SERPAPI_API_KEYS", "")
    app = create_app(
        {
            "TESTING": True,
            "JWT_SECRET": SECRET,
            "SUPABASE_URL": "https://test.supabase.co",
            "DATABASE_URL": f"sqlite:///{db_path}",
        }
    )
    app.extensions["gemini"] = gemini
    Base.metadata.create_all(app.extensions["database"])
    return app


def add_target(engine, *, owner_id, target_id, name, reviews):
    with Session(engine) as session, session.begin():
        session.add(
            AnalysisTarget(
                id=target_id,
                owner_id=owner_id,
                name=name,
                platform="google_maps",
                source_url=SOURCE_URL,
            )
        )
    seed_reviews(engine, target_id, reviews, owner_id=owner_id)


@pytest.fixture
def gemini():
    return ScriptedGemini()


@pytest.fixture
def app(tmp_path, monkeypatch, gemini):
    app = make_app(tmp_path / "restore.db", monkeypatch, gemini)
    engine = app.extensions["database"]
    # User A owns two analyses with distinctive review datasets.
    add_target(
        engine,
        owner_id="user-a",
        target_id="battery",
        name="Battery Barn",
        reviews=[
            {"id": "battery-r1", "text": "The charge lasts a whole week.", "rating": 5},
            {"id": "battery-r2", "text": "It gets warm while charging.", "rating": 3},
        ],
    )
    add_target(
        engine,
        owner_id="user-a",
        target_id="service",
        name="Service Shack",
        reviews=[
            {"id": "service-r1", "text": "Staff fixed my order quickly.", "rating": 4},
            {"id": "service-r2", "text": "The counter was understaffed.", "rating": 2},
        ],
    )
    yield app
    engine.dispose()


def ask(client, headers, target_id, question):
    response = client.post(
        f"/api/targets/{target_id}/questions", json={"question": question}, headers=headers
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def history(client, headers, target_id):
    response = client.get(f"/api/targets/{target_id}/questions", headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["questions"]


BATTERY_QUESTIONS = [
    "BATTERY-1: how long does a charge last?",
    "BATTERY-2: does it overheat?",
    "BATTERY-3: is the charger included?",
]


def script_battery(gemini):
    gemini.on("BATTERY-1", "BATTERY-ANSWER-1: about a week.", ["battery-r1"])
    gemini.on("BATTERY-2", "BATTERY-ANSWER-2: it gets warm.", ["battery-r2"])
    gemini.on("BATTERY-3", "BATTERY-ANSWER-3: not covered.", status="insufficient_evidence")


def script_service(gemini):
    gemini.on("SERVICE-1", "SERVICE-ANSWER-1: staff are quick.", ["service-r1"])
    gemini.on("SERVICE-2", "SERVICE-ANSWER-2: sometimes understaffed.", ["service-r2"])


# --- order ----------------------------------------------------------------------------------


def test_history_is_restored_in_the_order_it_was_asked(app, gemini, auth_header):
    script_battery(gemini)
    client = app.test_client()
    headers = auth_header("user-a")
    posted = [ask(client, headers, "battery", question) for question in BATTERY_QUESTIONS]

    restored = history(client, headers, "battery")

    assert [entry["question"] for entry in restored] == BATTERY_QUESTIONS
    assert [entry["answer"] for entry in restored] == [
        "BATTERY-ANSWER-1: about a week.",
        "BATTERY-ANSWER-2: it gets warm.",
        "BATTERY-ANSWER-3: not covered.",
    ]
    assert [entry["status"] for entry in restored] == [
        "answered",
        "answered",
        "insufficient_evidence",
    ]
    assert [entry["id"] for entry in restored] == [reply["id"] for reply in posted]


@pytest.mark.parametrize("clock", ["identical", "reversed"])
def test_order_does_not_depend_on_timestamps(app, gemini, auth_header, clock):
    """Entries saved within one clock tick, or with skewed clocks, keep the asked order."""
    script_battery(gemini)
    client = app.test_client()
    headers = auth_header("user-a")
    for question in BATTERY_QUESTIONS:
        ask(client, headers, "battery", question)

    base = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    with Session(app.extensions["database"]) as session, session.begin():
        entries = session.scalars(select(QaEntry).order_by(QaEntry.id)).all()
        for position, entry in enumerate(entries):
            # identical: every entry has the same timestamp.
            # reversed: the first question looks newest and the last looks oldest.
            offset = 0 if clock == "identical" else len(entries) - position
            entry.created_at = base + timedelta(minutes=offset)

    restored = history(client, headers, "battery")

    assert [entry["question"] for entry in restored] == BATTERY_QUESTIONS


# --- association with the right analysis ----------------------------------------------------


def test_each_analysis_restores_only_its_own_history(app, gemini, auth_header):
    script_battery(gemini)
    script_service(gemini)
    client = app.test_client()
    headers = auth_header("user-a")
    # Interleave the two analyses so per-target ordering is actually exercised.
    ask(client, headers, "battery", BATTERY_QUESTIONS[0])
    ask(client, headers, "service", "SERVICE-1: are the staff quick?")
    ask(client, headers, "battery", BATTERY_QUESTIONS[1])
    ask(client, headers, "service", "SERVICE-2: is it ever understaffed?")

    battery = history(client, headers, "battery")
    service = history(client, headers, "service")

    assert [entry["question"] for entry in battery] == BATTERY_QUESTIONS[:2]
    assert [entry["question"] for entry in service] == [
        "SERVICE-1: are the staff quick?",
        "SERVICE-2: is it ever understaffed?",
    ]
    assert "SERVICE" not in json.dumps(battery)
    assert "BATTERY" not in json.dumps(service)

    # Reopening A again (A -> B -> A) still gives A's history, unchanged.
    assert history(client, headers, "battery") == battery


def test_another_users_history_never_appears(app, gemini, auth_header):
    engine = app.extensions["database"]
    # User B owns an analysis with the same display name as one of user A's.
    add_target(
        engine,
        owner_id="user-b",
        target_id="other-battery",
        name="Battery Barn",
        reviews=[{"id": "other-r1", "text": "Mine died in a day.", "rating": 1}],
    )
    script_battery(gemini)
    gemini.on("OTHER-USER-1", "OTHER-USER-ANSWER: it died fast.", ["other-r1"])
    client = app.test_client()
    user_a = auth_header("user-a")
    user_b = auth_header("user-b")
    ask(client, user_a, "battery", BATTERY_QUESTIONS[0])
    ask(client, user_b, "other-battery", "OTHER-USER-1: how long does it last?")

    a_history = history(client, user_a, "battery")
    b_history = history(client, user_b, "other-battery")

    assert [entry["question"] for entry in a_history] == [BATTERY_QUESTIONS[0]]
    assert [entry["question"] for entry in b_history] == ["OTHER-USER-1: how long does it last?"]
    assert "OTHER-USER" not in json.dumps(a_history)
    assert "BATTERY-" not in json.dumps(b_history)

    # Neither user can read the other's history, even knowing the id.
    for headers, target_id, leaked in [
        (user_b, "battery", b"BATTERY-"),
        (user_a, "other-battery", b"OTHER-USER"),
    ]:
        response = client.get(f"/api/targets/{target_id}/questions", headers=headers)
        assert response.status_code == 404
        assert response.get_json() == NOT_FOUND
        assert leaked not in response.data


# --- returning user -------------------------------------------------------------------------


def test_history_survives_a_new_app_instance(tmp_path, monkeypatch, auth_header):
    db_path = tmp_path / "returning.db"
    first_gemini = ScriptedGemini()
    script_battery(first_gemini)
    first = make_app(db_path, monkeypatch, first_gemini)
    add_target(
        first.extensions["database"],
        owner_id="user-a",
        target_id="battery",
        name="Battery Barn",
        reviews=[
            {"id": "battery-r1", "text": "The charge lasts a whole week.", "rating": 5},
            {"id": "battery-r2", "text": "It gets warm while charging.", "rating": 3},
        ],
    )
    client = first.test_client()
    for question in BATTERY_QUESTIONS:
        ask(client, auth_header("user-a"), "battery", question)
    before = history(client, auth_header("user-a"), "battery")
    first.extensions["database"].dispose()

    # The user signs in again later: a fresh app (and fresh token) on the same database.
    second = make_app(db_path, monkeypatch, ScriptedGemini())
    try:
        after = history(second.test_client(), auth_header("user-a"), "battery")
    finally:
        second.extensions["database"].dispose()

    assert [entry["question"] for entry in after] == BATTERY_QUESTIONS
    assert after == before
    assert [review["id"] for review in after[0]["matching_reviews"]] == ["battery-r1"]


# --- evidence -------------------------------------------------------------------------------


def test_restored_evidence_only_references_the_analysis_own_reviews(app, gemini, auth_header):
    # The model tries to cite a review from the user's other analysis as well.
    gemini.on("BATTERY-1", "BATTERY-ANSWER-1: about a week.", ["battery-r1", "service-r1"])
    client = app.test_client()
    headers = auth_header("user-a")
    ask(client, headers, "battery", BATTERY_QUESTIONS[0])
    # A stored entry that somehow references another analysis's review is still filtered.
    with Session(app.extensions["database"]) as session, session.begin():
        session.add(
            QaEntry(
                target_id="battery",
                question="BATTERY-LEGACY: anything?",
                status="answered",
                answer="BATTERY-LEGACY-ANSWER",
                review_ids=["service-r2", "battery-r2"],
                reviews_considered=2,
            )
        )

    restored = history(client, headers, "battery")

    battery_ids = {"battery-r1", "battery-r2"}
    assert [entry["review_ids"] for entry in restored] == [["battery-r1"], ["battery-r2"]]
    for entry in restored:
        assert {review["id"] for review in entry["matching_reviews"]} <= battery_ids
    assert "Staff fixed my order" not in json.dumps(restored)
    assert "understaffed" not in json.dumps(restored)
    assert restored[0]["matching_reviews"][0]["text"] == "The charge lasts a whole week."
