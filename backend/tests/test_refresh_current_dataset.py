"""S3-010: a successful refresh becomes the current dataset everywhere.

After a refresh, the current dataset is the deduplicated union of the reviews already
saved and the reviews just fetched. A fetched review with the same source id as a saved
one updates that saved review instead of adding a second row, and saved reviews that a
partial response left out stay current. The summary, the review list, and the Q&A
context must all use that same current dataset. (Export, S3-017, reads the same rows.)
"""

import json
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.review_source_csv import RawReviewBatch
from app.models import Review

SOURCE_URL = "https://www.google.com/maps/place/Coffee+Shop"


class ScriptedProvider:
    """Returns one scripted batch of raw provider rows per refresh."""

    def __init__(self, *batches):
        self.batches = list(batches)

    def submit(self, *, target_id, source_url):
        return RawReviewBatch(rows=self.batches.pop(0), source_kind="serpapi_google_maps")


class RecordingGemini:
    def __init__(self):
        self.calls = []

    def answer(self, *, system_prompt, user_content):
        self.calls.append(user_content)
        return json.dumps({"status": "answered", "answer": "ok", "review_ids": []})


def row(review_id, text, rating, **extra):
    return {"review_id": review_id, "snippet": text, "rating": rating, **extra}


def make_target(client, auth_header, user="user-a", name="Coffee shop"):
    response = client.post(
        "/api/targets",
        json={"name": name, "platform": "google_maps", "source_url": SOURCE_URL},
        headers=auth_header(user),
    )
    assert response.status_code == 201
    return response.get_json()["id"]


def refresh(client, auth_header, target_id, user="user-a"):
    response = client.post(f"/api/targets/{target_id}/ingestions", headers=auth_header(user))
    assert response.status_code == 202
    return response.get_json()


def reviews_by_id(client, auth_header, target_id, user="user-a"):
    body = client.get(f"/api/targets/{target_id}/reviews", headers=auth_header(user)).get_json()
    return {r["source_review_id"]: r for r in body["reviews"]}


def summary(client, auth_header, target_id):
    return client.get(f"/api/targets/{target_id}/summary", headers=auth_header()).get_json()


def row_count(client, target_id):
    with Session(client.application.extensions["database"]) as session:
        return session.scalar(select(func.count(Review.id)).where(Review.target_id == target_id))


def test_refetched_review_with_changed_source_values_is_updated_not_duplicated(client, auth_header):
    target_id = make_target(client, auth_header)
    client.application.extensions["review_source"] = ScriptedProvider(
        [row("g1", "Great coffee.", 5, iso_date="2026-01-01"), row("g2", "Slow wifi.", 3)],
        # The reviewer of g1 edited their review: new text, lower rating, new date.
        [row("g1", "Coffee went downhill.", 2, iso_date="2026-02-01"), row("g2", "Slow wifi.", 3)],
    )
    refresh(client, auth_header, target_id)

    body = refresh(client, auth_header, target_id)

    assert (body["imported_count"], body["already_saved_count"], body["updated_count"]) == (0, 2, 1)
    assert row_count(client, target_id) == 2  # still one row per source review
    g1 = reviews_by_id(client, auth_header, target_id)["g1"]
    assert (g1["text"], g1["rating"], g1["review_date"]) == (
        "Coffee went downhill.",
        2,
        "2026-02-01",
    )


def test_summary_reflects_the_updated_and_accumulated_dataset(client, auth_header):
    target_id = make_target(client, auth_header)
    client.application.extensions["review_source"] = ScriptedProvider(
        [row("g1", "Great.", 5), row("g2", "Fine.", 4), row("g3", "Okay.", 3)],
        # Partial/throttled: g2 and g3 are missing; g1 changed to 1 star; g4 is new.
        [row("g1", "Awful now.", 1), row("g4", "Decent.", 4)],
    )
    refresh(client, auth_header, target_id)
    assert summary(client, auth_header, target_id)["average_rating"] == 4.0

    refresh(client, auth_header, target_id)

    current = summary(client, auth_header, target_id)
    # g1 (updated to 1) + g2 (4) + g3 (3) kept + g4 (4) new = 4 reviews, average 3.0.
    assert current["review_count"] == 4
    assert current["average_rating"] == 3.0
    assert current["rating_distribution"] == {"1": 1, "2": 0, "3": 1, "4": 2, "5": 0}
    assert current["successful_run_count"] == 2
    assert sorted(reviews_by_id(client, auth_header, target_id)) == ["g1", "g2", "g3", "g4"]


def test_qa_context_uses_the_current_dataset_after_refresh(client, auth_header):
    target_id = make_target(client, auth_header)
    gemini = RecordingGemini()
    client.application.extensions["gemini"] = gemini
    client.application.extensions["review_source"] = ScriptedProvider(
        [row("g1", "The old espresso was bitter.", 2), row("g2", "Nice patio.", 4)],
        [row("g1", "The new espresso is excellent.", 5), row("g3", "Friendly baristas.", 5)],
    )
    refresh(client, auth_header, target_id)
    refresh(client, auth_header, target_id)

    response = client.post(
        f"/api/targets/{target_id}/questions",
        json={"question": "How is the espresso?"},
        headers=auth_header(),
    )

    assert response.status_code == 200
    supplied = re.findall(r"<review [^>]*>(.*?)</review>", gemini.calls[0])
    assert sorted(supplied) == [
        "Friendly baristas.",
        "Nice patio.",
        "The new espresso is excellent.",
    ]
    assert "bitter" not in gemini.calls[0]  # the outdated text is no longer evidence
    assert response.get_json()["reviews_considered"] == 3


def test_values_the_source_stops_sending_are_kept(client, auth_header):
    # A sparser response must not erase saved metadata such as the reviewer or date.
    target_id = make_target(client, auth_header)
    client.application.extensions["review_source"] = ScriptedProvider(
        [row("g1", "Great.", 5, iso_date="2026-01-01", user={"name": "Ana"})],
        [row("g1", "Great.", 5)],
    )
    refresh(client, auth_header, target_id)

    body = refresh(client, auth_header, target_id)

    assert body["updated_count"] == 0
    g1 = reviews_by_id(client, auth_header, target_id)["g1"]
    assert (g1["reviewer_name"], g1["review_date"]) == ("Ana", "2026-01-01")


def test_unchanged_refetch_is_not_counted_as_an_update(client, auth_header):
    target_id = make_target(client, auth_header)
    client.application.extensions["review_source"] = ScriptedProvider(
        [row("g1", "Great.", 5)], [row("g1", "Great.", 5)]
    )
    refresh(client, auth_header, target_id)

    body = refresh(client, auth_header, target_id)

    assert body["updated_count"] == 0
    workspace = client.get(f"/api/targets/{target_id}", headers=auth_header()).get_json()
    assert "updated" not in workspace["latest_ingestion"]["message"]


def test_the_same_review_twice_in_one_response_is_saved_once(client, auth_header):
    target_id = make_target(client, auth_header)
    client.application.extensions["review_source"] = ScriptedProvider(
        [row("g1", "First copy.", 5), row("g1", "Second copy.", 1)]
    )

    body = refresh(client, auth_header, target_id)

    assert body["imported_count"] == 1
    assert row_count(client, target_id) == 1
    assert reviews_by_id(client, auth_header, target_id)["g1"]["text"] == "First copy."


def test_refresh_only_reconciles_reviews_of_its_own_target(client, auth_header):
    # Two targets (and two users) can hold the same provider review id. Refreshing one
    # must never update or count the other's review.
    mine = make_target(client, auth_header, name="Mine")
    theirs = make_target(client, auth_header, user="user-b", name="Theirs")
    client.application.extensions["review_source"] = ScriptedProvider(
        [row("g1", "Their original text.", 4)],
        [row("g1", "My original text.", 5)],
        [row("g1", "My edited text.", 1)],
    )
    refresh(client, auth_header, theirs, user="user-b")
    refresh(client, auth_header, mine)

    body = refresh(client, auth_header, mine)

    assert body["updated_count"] == 1
    their_g1 = reviews_by_id(client, auth_header, theirs, user="user-b")["g1"]
    assert (their_g1["text"], their_g1["rating"]) == ("Their original text.", 4)
    assert reviews_by_id(client, auth_header, mine)["g1"]["text"] == "My edited text."


def test_run_message_records_the_update_count(client, auth_header):
    target_id = make_target(client, auth_header)
    client.application.extensions["review_source"] = ScriptedProvider(
        [row("g1", "Great.", 5), row("g2", "Good.", 4)],
        [row("g1", "Changed.", 3), row("g2", "Also changed.", 2)],
    )
    refresh(client, auth_header, target_id)
    refresh(client, auth_header, target_id)

    workspace = client.get(f"/api/targets/{target_id}", headers=auth_header()).get_json()
    assert (
        "2 saved reviews were updated from the source." in workspace["latest_ingestion"]["message"]
    )


# --- Working with S3-011's identity rules ------------------------------------------------


def test_review_saved_without_an_id_is_updated_when_returned_with_one(client, auth_header):
    # S3-011 matches these two by fingerprint; S3-010 then fills in the link the source
    # now provides, without creating a second review.
    target_id = make_target(client, auth_header)
    same = dict(iso_date="2026-01-02", user={"name": "Ann"})
    client.application.extensions["review_source"] = ScriptedProvider(
        [{"snippet": "Great coffee.", "rating": 5, **same}],
        [row("g1", "Great coffee.", 5, link="https://maps.google.com/review/g1", **same)],
    )
    refresh(client, auth_header, target_id)

    body = refresh(client, auth_header, target_id)

    assert (body["imported_count"], body["updated_count"]) == (0, 1)
    assert row_count(client, target_id) == 1
    body = client.get(f"/api/targets/{target_id}/reviews", headers=auth_header()).get_json()
    assert body["reviews"][0]["review_url"] == "https://maps.google.com/review/g1"


def test_identical_review_without_an_id_is_matched_and_not_counted_as_updated(client, auth_header):
    target_id = make_target(client, auth_header)
    review = {"snippet": "Nice patio.", "rating": 4, "iso_date": "2026-03-01"}
    client.application.extensions["review_source"] = ScriptedProvider([review], [review])
    refresh(client, auth_header, target_id)

    body = refresh(client, auth_header, target_id)

    assert (body["imported_count"], body["already_saved_count"], body["updated_count"]) == (0, 1, 0)
    assert row_count(client, target_id) == 1
