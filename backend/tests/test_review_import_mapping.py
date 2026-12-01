"""S4-001: importing a supplied CSV with a confirmed column mapping.

The mapping renames the user's columns onto canonical review fields before the existing
normalization and dedup pipeline runs. Blind upload (no mapping) is unchanged.
"""

import io
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import IngestionRun, Review

SOURCE_URL = "https://www.google.com/maps/place/Coffee+Shop"


def make_target(client, auth_header, user="user-a"):
    response = client.post(
        "/api/targets",
        json={"name": "Coffee shop", "platform": "google_maps", "source_url": SOURCE_URL},
        headers=auth_header(user),
    )
    assert response.status_code == 201
    return response.get_json()["id"]


def import_csv(client, headers, target_id, csv_bytes, mapping=None):
    data = {"file": (io.BytesIO(csv_bytes), "reviews.csv")}
    if mapping is not None:
        data["mapping"] = mapping if isinstance(mapping, str) else json.dumps(mapping)
    return client.post(
        f"/api/targets/{target_id}/ingestions/import",
        headers=headers,
        data=data,
        content_type="multipart/form-data",
    )


def test_mapping_imports_reviews_from_nonstandard_headers(client, auth_header):
    target_id = make_target(client, auth_header)
    response = import_csv(
        client,
        auth_header("user-a"),
        target_id,
        b"Comment,Score,Author\nGreat place,5,Alice\nToo loud,2,Bob\n",
        mapping={"review_text": "comment", "rating": "score", "reviewer_name": "author"},
    )
    assert response.status_code == 201
    run = response.get_json()["run"]
    assert (run["status"], run["imported_count"]) == ("succeeded", 2)
    reviews = client.get(f"/api/targets/{target_id}/reviews", headers=auth_header("user-a"))
    rows = reviews.get_json()["reviews"]
    assert sorted(r["text"] for r in rows) == ["Great place", "Too loud"]
    assert {r["reviewer_name"] for r in rows} == {"Alice", "Bob"}


def test_blind_upload_without_mapping_still_works(client, auth_header):
    target_id = make_target(client, auth_header)
    response = import_csv(client, auth_header("user-a"), target_id, b"review_text,rating\nGood,5\n")
    assert response.status_code == 201
    assert response.get_json()["run"]["imported_count"] == 1


def test_mapping_missing_a_required_field_is_rejected_and_saves_nothing(client, auth_header):
    target_id = make_target(client, auth_header)
    response = import_csv(
        client,
        auth_header("user-a"),
        target_id,
        b"Comment,Score\nGreat,5\n",
        mapping={"review_text": "comment"},
    )
    assert response.status_code == 400
    assert "rating" in response.get_json()["error"]["fields"]
    with Session(client.application.extensions["database"]) as session:
        assert session.scalars(select(Review)).all() == []
        assert session.scalars(select(IngestionRun)).all() == []


def test_mapping_that_reuses_one_column_is_rejected(client, auth_header):
    target_id = make_target(client, auth_header)
    response = import_csv(
        client,
        auth_header("user-a"),
        target_id,
        b"Comment,Score\nGreat,5\n",
        mapping={"review_text": "comment", "rating": "comment"},
    )
    assert response.status_code == 400


def test_mapping_naming_an_absent_column_is_rejected(client, auth_header):
    target_id = make_target(client, auth_header)
    response = import_csv(
        client,
        auth_header("user-a"),
        target_id,
        b"Comment,Score\nGreat,5\n",
        mapping={"review_text": "comment", "rating": "nope"},
    )
    assert response.status_code == 400


def test_invalid_mapping_json_is_rejected(client, auth_header):
    target_id = make_target(client, auth_header)
    response = import_csv(
        client, auth_header("user-a"), target_id, b"Comment,Score\nGreat,5\n", mapping="{not json"
    )
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "VALIDATION_ERROR"
