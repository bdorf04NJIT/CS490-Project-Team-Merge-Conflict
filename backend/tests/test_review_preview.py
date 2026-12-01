"""S4-001: previewing a supplied review CSV before import.

A preview parses the file and returns detected columns, a proposed mapping, and a few
sample rows. It persists nothing (no reviews, no ingestion run) and checks ownership
before reading the upload, like the import path.
"""

import io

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


def preview(client, headers, target_id, csv_bytes):
    return client.post(
        f"/api/targets/{target_id}/ingestions/preview",
        headers=headers,
        data={"file": (io.BytesIO(csv_bytes), "reviews.csv")},
        content_type="multipart/form-data",
    )


def test_preview_reports_columns_mapping_and_samples_without_saving(client, auth_header):
    target_id = make_target(client, auth_header)
    response = preview(
        client,
        auth_header("user-a"),
        target_id,
        b"Review,Stars,Who\nGreat coffee,5,Alice\nCold tea,2,Bob\n",
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body["total_count"] == 2
    assert body["columns"] == [
        {"header": "Review", "key": "review", "matched_field": "review_text"},
        {"header": "Stars", "key": "stars", "matched_field": "rating"},
        {"header": "Who", "key": "who", "matched_field": None},
    ]
    assert body["proposed_mapping"] == {"review_text": "review", "rating": "stars"}
    assert body["missing_required"] == []
    assert body["sample_rows"][0] == {"review": "Great coffee", "stars": "5", "who": "Alice"}
    # Nothing persisted.
    with Session(client.application.extensions["database"]) as session:
        assert session.scalars(select(Review)).all() == []
        assert session.scalars(select(IngestionRun)).all() == []


def test_preview_flags_a_missing_required_field(client, auth_header):
    target_id = make_target(client, auth_header)
    response = preview(client, auth_header("user-a"), target_id, b"Review,Who\nGreat,Alice\n")
    assert response.status_code == 200
    body = response.get_json()
    assert body["missing_required"] == ["rating"]
    assert "rating" not in body["proposed_mapping"]


def test_preview_caps_the_number_of_sample_rows(client, auth_header):
    target_id = make_target(client, auth_header)
    rows = b"".join(b"Row %d,5\n" % i for i in range(10))
    response = preview(client, auth_header("user-a"), target_id, b"review_text,rating\n" + rows)
    body = response.get_json()
    assert body["total_count"] == 10
    assert len(body["sample_rows"]) == 5


def test_preview_caps_each_sample_cell(client, auth_header):
    target_id = make_target(client, auth_header)
    long_text = b"x" * 1000
    response = preview(
        client, auth_header("user-a"), target_id, b"review_text,rating\n" + long_text + b",5\n"
    )
    body = response.get_json()
    assert len(body["sample_rows"][0]["review_text"]) == 300


def test_preview_rejects_a_malformed_file_with_a_safe_message(client, auth_header):
    target_id = make_target(client, auth_header)
    response = preview(client, auth_header("user-a"), target_id, b"\xff\xfe not utf8")
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "INGESTION_FAILED"


def test_non_owner_preview_returns_404_and_reads_nothing(client, auth_header):
    target_id = make_target(client, auth_header, "user-a")
    response = preview(client, auth_header("user-b"), target_id, b"review_text,rating\nLeak,5\n")
    assert response.status_code == 404
    with Session(client.application.extensions["database"]) as session:
        assert session.scalars(select(Review)).all() == []
        assert session.scalars(select(IngestionRun)).all() == []
