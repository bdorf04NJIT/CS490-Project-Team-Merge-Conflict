"""S3-017: CSV export uses real persisted reviews and enforces target ownership."""

import csv
import io

import pytest

from app.services.review_export import FIELDS, csv_cell
from app.services.review_storage import persist_reviews

SOURCE_URL = "https://www.google.com/maps/place/Blue+Bottle+Mint+Plaza"


def create_target(client, auth_header, user, name="Café Olé"):
    response = client.post(
        "/api/targets",
        json={"name": name, "platform": "google_maps", "source_url": SOURCE_URL},
        headers=auth_header(user),
    )
    assert response.status_code == 201
    return response.get_json()["id"]


def seed(client, owner_id, target_id, reviews):
    persist_reviews(
        client.application.extensions["database"],
        owner_id=owner_id,
        target_id=target_id,
        source_kind="google_maps",
        reviews=reviews,
        skipped_count=0,
    )


def test_csv_exports_complete_owned_dataset_and_preserves_real_metadata(client, auth_header):
    target_id = create_target(client, auth_header, "user-a")
    other = create_target(client, auth_header, "user-b", "Other")
    same_owner_other = create_target(client, auth_header, "user-a", "Second analysis")
    seed(client, "user-a", same_owner_other, [{"text": "OTHER TARGET REVIEW", "rating": 1}])
    seed(client, "user-b", other, [{"text": "PRIVATE OTHER REVIEW", "rating": 1}])
    seed(
        client,
        "user-a",
        target_id,
        [{"text": f"review {i}", "rating": 4} for i in range(105)]
        + [
            {
                "text": 'Café, "great"\nSecond line',
                "rating": 5,
                "reviewer_name": "Ana",
                "review_date": "2026-11-22",
                "source_review_id": "external-1",
                "review_url": "https://example.com/review",
            }
        ],
    )
    response = client.get(f"/api/targets/{target_id}/exports/csv", headers=auth_header("user-a"))
    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert response.headers["Content-Disposition"] == 'attachment; filename="cafe-ole-reviews.csv"'
    assert response.headers["Cache-Control"] == "no-store"
    reader = csv.DictReader(io.StringIO(response.get_data(as_text=True)))
    rows = list(reader)
    assert reader.fieldnames == list(FIELDS)
    assert len(rows) == 106
    special = next(row for row in rows if row["source_review_id"] == "external-1")
    assert special["text"] == 'Café, "great"\nSecond line'
    assert special["reviewer_name"] == "Ana"
    assert special["review_date"] == "2026-11-22"
    assert special["review_url"] == "https://example.com/review"
    assert next(row for row in rows if row["text"] == "review 0")["reviewer_name"] == ""
    assert "PRIVATE OTHER REVIEW" not in response.get_data(as_text=True)
    assert "OTHER TARGET REVIEW" not in response.get_data(as_text=True)


def test_csv_denies_foreign_missing_and_unauthenticated_targets(client, auth_header):
    target_id = create_target(client, auth_header, "user-a")
    path = f"/api/targets/{target_id}/exports/csv"
    foreign = client.get(path, headers=auth_header("user-b"))
    missing = client.get("/api/targets/missing/exports/csv", headers=auth_header("user-b"))
    assert foreign.status_code == missing.status_code == 404
    assert foreign.get_json() == missing.get_json()
    assert client.get(path).status_code == 401


def test_csv_empty_dataset_contains_only_headers(client, auth_header):
    target_id = create_target(client, auth_header, "user-a")
    response = client.get(f"/api/targets/{target_id}/exports/csv", headers=auth_header("user-a"))
    assert list(csv.reader(io.StringIO(response.get_data(as_text=True)))) == [list(FIELDS)]


@pytest.mark.parametrize(
    "value", ["=2+2", "+cmd", "-1+2", "@SUM(A1)", "  =2", "＝2+2", "\ttext", "\rtext", "\ntext"]
)
def test_csv_formula_like_values_are_neutralized(value):
    assert csv_cell(value) == "'" + value


def test_csv_normal_values_and_nulls():
    assert csv_cell(None) == ""
    assert csv_cell(5) == 5
    assert csv_cell("Great service") == "Great service"
