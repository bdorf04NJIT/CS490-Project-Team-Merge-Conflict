"""S4-002: creating and using an imported analysis (reviews from CSV, no live source)."""

import io
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AnalysisTarget, IngestionRun


def post(client, auth_header, payload, user="user-a"):
    return client.post("/api/targets", json=payload, headers=auth_header(user))


def stored(client):
    with Session(client.application.extensions["database"]) as session:
        return session.scalars(select(AnalysisTarget)).all()


def test_imported_analysis_is_created_with_name_only(client, auth_header):
    response = post(client, auth_header, {"name": "My spreadsheet", "kind": "imported"})
    assert response.status_code == 201
    body = response.get_json()
    assert body["kind"] == "imported"
    assert body["platform"] == "imported"
    assert body["source_url"] is None


def test_imported_analysis_rejects_a_source_url(client, auth_header):
    response = post(
        client,
        auth_header,
        {"name": "X", "kind": "imported", "source_url": "https://example.com"},
    )
    assert response.status_code == 400
    assert "source_url" in response.get_json()["error"]["fields"]
    assert stored(client) == []


def test_imported_analysis_still_requires_a_name(client, auth_header):
    response = post(client, auth_header, {"name": "  ", "kind": "imported"})
    assert response.status_code == 400
    assert "name" in response.get_json()["error"]["fields"]


def test_default_kind_is_google_maps_and_needs_a_url(client, auth_header):
    # No kind in the body keeps the original Google Maps contract.
    valid = {
        "name": "Joe's Coffee",
        "platform": "google_maps",
        "source_url": "https://www.google.com/maps/place/Joe",
    }
    assert post(client, auth_header, valid).status_code == 201
    assert post(client, auth_header, {"name": "No url", "platform": "google_maps"}).status_code == (
        400
    )


def test_unknown_kind_is_rejected(client, auth_header):
    response = post(client, auth_header, {"name": "X", "kind": "yelp"})
    assert response.status_code == 400
    assert "kind" in response.get_json()["error"]["fields"]
    assert stored(client) == []


def test_google_maps_analysis_reports_its_kind(client, auth_header):
    valid = {
        "name": "Joe's Coffee",
        "platform": "google_maps",
        "source_url": "https://www.google.com/maps/place/Joe",
    }
    target_id = post(client, auth_header, valid).get_json()["id"]
    workspace = client.get(f"/api/targets/{target_id}", headers=auth_header("user-a")).get_json()
    assert workspace["kind"] == "google_maps"


def test_live_ingestion_on_imported_analysis_is_rejected(client, auth_header):
    target_id = post(client, auth_header, {"name": "X", "kind": "imported"}).get_json()["id"]
    response = client.post(f"/api/targets/{target_id}/ingestions", headers=auth_header("user-a"))
    assert response.status_code == 400
    with Session(client.application.extensions["database"]) as session:
        assert session.scalars(select(IngestionRun)).all() == []


def test_csv_import_works_on_an_imported_analysis(client, auth_header):
    target_id = post(client, auth_header, {"name": "X", "kind": "imported"}).get_json()["id"]
    response = client.post(
        f"/api/targets/{target_id}/ingestions/import",
        headers=auth_header("user-a"),
        data={"file": (io.BytesIO(b"review_text,rating\nGreat,5\n"), "reviews.csv")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 201
    run = response.get_json()["run"]
    assert run["imported_count"] == 1
    with Session(client.application.extensions["database"]) as session:
        kinds = {r.source_kind for r in session.scalars(select(IngestionRun)).all()}
    assert kinds == {"supplied_csv"}


def test_save_as_keeps_the_imported_kind(client, auth_header):
    target_id = post(client, auth_header, {"name": "X", "kind": "imported"}).get_json()["id"]
    copy = client.post(
        f"/api/targets/{target_id}/copies",
        json={"name": "Copy"},
        headers=auth_header("user-a"),
    )
    assert copy.status_code == 201
    body = copy.get_json()
    assert body["kind"] == "imported"
    assert body["source_url"] is None


def test_imported_workspace_full_ui_flow_create_preview_import(client, auth_header):
    """Mirror the UI: create imported, preview the CSV, then import with the mapping."""
    target_id = post(client, auth_header, {"name": "Spreadsheet", "kind": "imported"}).get_json()[
        "id"
    ]
    csv = b"Comment,Score\nGreat place,5\nToo loud,2\n"

    preview = client.post(
        f"/api/targets/{target_id}/ingestions/preview",
        headers=auth_header("user-a"),
        data={"file": (io.BytesIO(csv), "reviews.csv")},
        content_type="multipart/form-data",
    )
    assert preview.status_code == 200, preview.get_json()
    body = preview.get_json()
    # The columns are returned so the user can map them in the dropdowns, even when the
    # non-standard headers don't auto-match.
    assert [c["key"] for c in body["columns"]] == ["comment", "score"]
    mapping = {"review_text": "comment", "rating": "score"}

    imported = client.post(
        f"/api/targets/{target_id}/ingestions/import",
        headers=auth_header("user-a"),
        data={
            "file": (io.BytesIO(csv), "reviews.csv"),
            "mapping": json.dumps(mapping),
        },
        content_type="multipart/form-data",
    )
    assert imported.status_code == 201, imported.get_json()
    assert imported.get_json()["run"]["imported_count"] == 2
