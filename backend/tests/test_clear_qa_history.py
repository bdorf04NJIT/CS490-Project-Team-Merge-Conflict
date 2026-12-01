"""S3-008: clear an analysis's Q&A history without deleting the analysis or its data.

Clearing removes only the saved questions and answers of one owned analysis. The
AnalysisTarget, its source URL, saved reviews, ingestion history, and summary must stay
exactly as they were; another analysis's history is untouched; and another user can't
clear it. The model and review provider are scripted fakes.
"""

import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.review_source_csv import RawReviewBatch
from app.models import QaEntry

SOURCE_URL = "https://www.google.com/maps/place/Coffee+Shop"


class FakeProvider:
    def submit(self, *, target_id, source_url):
        rows = [
            {"review_id": "g1", "snippet": "Great espresso.", "rating": 5},
            {"review_id": "g2", "snippet": "Slow service.", "rating": 2},
        ]
        return RawReviewBatch(rows=rows, source_kind="serpapi_google_maps")


class FakeGemini:
    def answer(self, *, system_prompt, user_content):
        return json.dumps({"status": "answered", "answer": "Mixed.", "review_ids": []})


def setup_analysis(client, auth_header, user="user-a", name="Coffee shop"):
    """Create an ingested analysis with two saved questions; return its id."""
    client.application.extensions["review_source"] = FakeProvider()
    client.application.extensions["gemini"] = FakeGemini()
    target_id = client.post(
        "/api/targets",
        json={"name": name, "platform": "google_maps", "source_url": SOURCE_URL},
        headers=auth_header(user),
    ).get_json()["id"]
    assert (
        client.post(f"/api/targets/{target_id}/ingestions", headers=auth_header(user)).status_code
        == 202
    )
    for question in ("How is the espresso?", "How is the service?"):
        response = client.post(
            f"/api/targets/{target_id}/questions",
            json={"question": question},
            headers=auth_header(user),
        )
        assert response.status_code == 200
    return target_id


def history(client, auth_header, target_id, user="user-a"):
    response = client.get(f"/api/targets/{target_id}/questions", headers=auth_header(user))
    return [entry["question"] for entry in response.get_json()["questions"]]


def clear(client, auth_header, target_id, user="user-a"):
    return client.delete(f"/api/targets/{target_id}/questions", headers=auth_header(user))


def snapshot(client, auth_header, target_id):
    """Everything clearing must leave unchanged."""
    get = lambda path: client.get(f"/api/targets/{target_id}{path}", headers=auth_header())  # noqa: E731
    workspace = get("").get_json()
    summary = get("/summary").get_json()
    reviews = get("/reviews").get_json()["reviews"]
    return {
        "name": workspace["name"],
        "source_url": workspace["source_url"],
        "latest_ingestion": workspace["latest_ingestion"],
        "review_count": summary["review_count"],
        "average_rating": summary["average_rating"],
        "rating_distribution": summary["rating_distribution"],
        "reviews": sorted((r["id"], r["text"], r["rating"]) for r in reviews),
    }


def test_owner_clears_the_history(client, auth_header):
    target_id = setup_analysis(client, auth_header)
    assert history(client, auth_header, target_id) == [
        "How is the espresso?",
        "How is the service?",
    ]

    response = clear(client, auth_header, target_id)

    assert response.status_code == 200
    assert response.get_json() == {"cleared": 2}
    assert history(client, auth_header, target_id) == []


def test_clearing_keeps_the_analysis_source_reviews_and_summary(client, auth_header):
    target_id = setup_analysis(client, auth_header)
    before = snapshot(client, auth_header, target_id)

    clear(client, auth_header, target_id)

    assert snapshot(client, auth_header, target_id) == before
    assert before["review_count"] == 2  # the snapshot really contains a dataset


def test_clearing_one_analysis_leaves_another_analysis_history(client, auth_header):
    first = setup_analysis(client, auth_header, name="First")
    second = setup_analysis(client, auth_header, name="Second")

    clear(client, auth_header, first)

    assert history(client, auth_header, first) == []
    assert history(client, auth_header, second) == ["How is the espresso?", "How is the service?"]


def test_another_user_cannot_clear_the_history(client, auth_header):
    target_id = setup_analysis(client, auth_header)

    response = clear(client, auth_header, target_id, user="user-b")

    assert response.status_code == 404
    assert "How is" not in response.get_data(as_text=True)
    assert len(history(client, auth_header, target_id)) == 2


def test_unauthenticated_request_clears_nothing(client, auth_header):
    target_id = setup_analysis(client, auth_header)

    response = client.delete(f"/api/targets/{target_id}/questions")

    assert response.status_code == 401
    with Session(client.application.extensions["database"]) as session:
        assert session.scalar(select(func.count(QaEntry.id))) == 2


def test_clearing_an_empty_history_succeeds(client, auth_header):
    target_id = setup_analysis(client, auth_header)
    clear(client, auth_header, target_id)

    response = clear(client, auth_header, target_id)

    assert response.status_code == 200
    assert response.get_json() == {"cleared": 0}


def test_new_questions_are_saved_after_clearing(client, auth_header):
    target_id = setup_analysis(client, auth_header)
    clear(client, auth_header, target_id)

    client.post(
        f"/api/targets/{target_id}/questions",
        json={"question": "Is it quiet?"},
        headers=auth_header(),
    )

    assert history(client, auth_header, target_id) == ["Is it quiet?"]


def test_clearing_a_missing_analysis_is_not_found(client, auth_header):
    assert clear(client, auth_header, "no-such-analysis").status_code == 404
