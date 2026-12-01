"""S3-023: thresholds, temporal boundaries, evidence, ownership and API security."""

from dataclasses import dataclass

import pytest
from sqlalchemy.orm import Session

from app.models import IngestionRun, Review
from app.services.review_changes import calculate_review_changes, detect_review_changes


@dataclass
class Row:
    id: str
    review_date: str | None
    rating: float
    text: str = "Illustrative saved review"
    reviewer_name: str | None = None


def make_rows(month, ratings, *, prefix="a"):
    return [
        Row(
            id=f"{prefix}-{month}-{index}",
            review_date=f"{month}-12",
            rating=value,
            text=f"{prefix} saved {index}",
        )
        for index, value in enumerate(ratings)
    ]


def test_detects_rating_decline_and_negative_share_jump_with_saved_evidence():
    rows = make_rows("2026-01", [5] * 10, prefix="prior") + make_rows(
        "2026-02", [2] * 10, prefix="current"
    )
    result = detect_review_changes(rows, target_id="t", window_months=1)
    assert result["status"] == "ready"
    assert [f["kind"] for f in result["findings"]] == ["rating", "negative_share"]
    assert result["previous"]["average_rating"] == 5
    assert result["current"]["average_rating"] == 2
    assert result["findings"][1]["delta"] == 100
    assert result["findings"][0]["delta"] == -3
    for finding in result["findings"]:
        assert len(finding["evidence"]) == 3
        assert {ex["id"] for ex in finding["evidence"]} <= {r.id for r in rows}
        assert {ex["window"] for ex in finding["evidence"]} == {"previous", "current"}


def test_detects_recovery_and_volume_increase():
    rows = make_rows("2025-12", [2] * 6) + make_rows("2026-01", [5] * 12)
    result = detect_review_changes(rows, target_id="t", window_months=1)
    assert result["status"] == "ready"
    assert [f["kind"] for f in result["findings"]] == ["rating", "negative_share", "volume"]
    assert result["findings"][2]["delta"] == 100
    assert result["findings"][0]["direction"] == "up"
    assert result["previous"]["start_month"] == "2025-12"
    assert result["current"]["end_month"] == "2026-01"


def test_subthreshold_changes_produce_no_finding():
    rows = make_rows("2026-01", [4] * 10) + make_rows("2026-02", [4] * 12)
    result = detect_review_changes(rows, target_id="t", window_months=1)
    assert result["status"] == "ready"
    assert result["findings"] == []


def test_insufficient_history_and_undated_are_honestly_reported():
    rows = make_rows("2026-03", [5] * 9) + make_rows("2026-04", [1] * 4)
    rows += [Row("undated", "3 months ago", 5), Row("missing", None, 2)]
    result = detect_review_changes(rows, target_id="t", window_months=1)
    assert result["status"] == "insufficient_data"
    assert result["undated_review_count"] == 2
    assert result["dated_review_count"] == 13
    assert result["findings"] == []
    none = detect_review_changes([Row("x", "yesterday", 3)], target_id="t", window_months=3)
    assert none["status"] == "no_dated_reviews"
    assert none["previous"] is None


def test_six_month_windows_cover_calendar_years_without_data_invention():
    old = make_rows("2025-12", [5] * 5)
    new = make_rows("2026-06", [1] * 5)
    result = detect_review_changes(old + new, target_id="t", window_months=6)
    assert result["previous"]["start_month"] == "2025-07"
    assert result["previous"]["end_month"] == "2025-12"
    assert result["current"]["start_month"] == "2026-01"
    assert result["current"]["end_month"] == "2026-06"
    assert result["status"] == "ready"


def test_comparison_endpoint_auth_validation_ownership_and_happy_path(client, auth_header):
    mine = auth_header("alice")
    other = auth_header("bob")
    created = client.post(
        "/api/targets", json={"name": "My sample", "kind": "imported"}, headers=mine
    )
    assert created.status_code == 201
    target_id = created.get_json()["id"]
    path = f"/api/targets/{target_id}/trends/changes"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=other).status_code == 404
    assert client.get(path + "?window=abc", headers=mine).status_code == 400
    assert client.get(path + "?window=2", headers=mine).status_code == 400
    assert client.get(path + "?window=1&window=6", headers=mine).status_code == 400

    with Session(client.application.extensions["database"]) as session, session.begin():
        run = IngestionRun(
            target_id=target_id,
            source_kind="supplied_csv",
            status="succeeded",
            total_count=12,
            imported_count=12,
            skipped_count=0,
        )
        session.add(run)
        session.flush()
        for month, rating in [("2026-01", 5), ("2026-02", 2)]:
            for i in range(6):
                session.add(
                    Review(
                        target_id=target_id,
                        ingestion_run_id=run.id,
                        rating=rating,
                        text=f"{month} actual persisted review {i}",
                        review_date=f"{month}-08",
                    )
                )

    response = client.get(path + "?window=1", headers=mine)
    assert response.status_code == 200
    data = response.get_json()
    assert data["target_id"] == target_id
    assert len(data["findings"]) == 2
    assert data["status"] == "ready"
    assert not any("bob" in repr(x) for x in data["findings"])
    assert client.get(path, headers=other).status_code == 404


def test_service_rejects_foreign_targets_even_when_called_directly(client, auth_header):
    mine = auth_header("alice")
    created = client.post(
        "/api/targets", json={"name": "My sample", "kind": "imported"}, headers=mine
    )
    target_id = created.get_json()["id"]
    from app.errors import NotFound

    with pytest.raises(NotFound):
        calculate_review_changes(
            client.application.extensions["database"], owner_id="bob", target_id=target_id
        )


def test_volume_decline_and_no_false_positive_on_small_count_change():
    previous = make_rows("2026-01", [4] * 20)
    current = make_rows("2026-02", [4] * 10)
    detected = detect_review_changes(previous + current, target_id="t", window_months=1)
    assert [item["kind"] for item in detected["findings"]] == ["volume"]
    assert detected["findings"][0]["direction"] == "down"
    assert detected["findings"][0]["delta"] == -50
    assert len(detected["findings"][0]["evidence"]) == 3

    small_shift = detect_review_changes(
        make_rows("2026-01", [4] * 6) + make_rows("2026-02", [4] * 9),
        target_id="t",
        window_months=1,
    )
    assert small_shift["findings"] == []  # only 3 extra reviews, below 5 absolute minimum


def test_no_dated_reviews_and_invalid_window_do_not_leak_user_data(client, auth_header):
    mine = auth_header("alice")
    created = client.post(
        "/api/targets", json={"name": "Imported", "kind": "imported"}, headers=mine
    )
    target_id = created.get_json()["id"]
    from app.errors import ValidationError

    with pytest.raises(ValidationError):
        calculate_review_changes(
            client.application.extensions["database"],
            owner_id="alice",
            target_id=target_id,
            window_months=True,
        )
    response = client.get(f"/api/targets/{target_id}/trends/changes", headers=mine)
    assert response.status_code == 200
    assert response.get_json()["status"] == "no_dated_reviews"
    assert response.get_json()["previous"] is None
