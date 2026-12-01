"""Trend aggregation and authenticated endpoint coverage; no external API required."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.errors import NotFound
from app.models import AnalysisTarget, Base, IngestionRun, Review
from app.services.review_trends import _month_from_date, calculate_review_trends


@pytest.fixture
def trend_db():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        session.add_all(
            [
                AnalysisTarget(
                    id="a",
                    owner_id="alice",
                    name="A",
                    platform="google_maps",
                    source_url="https://maps.google.com/a",
                ),
                AnalysisTarget(
                    id="b",
                    owner_id="bob",
                    name="B",
                    platform="google_maps",
                    source_url="https://maps.google.com/b",
                ),
            ]
        )
        run_a = IngestionRun(
            target_id="a",
            source_kind="google_maps_csv",
            status="succeeded",
            total_count=6,
            imported_count=6,
            skipped_count=0,
        )
        run_b = IngestionRun(
            target_id="b",
            source_kind="google_maps_csv",
            status="succeeded",
            total_count=1,
            imported_count=1,
            skipped_count=0,
        )
        session.add_all([run_a, run_b])
        session.flush()
        session.add_all(
            [
                Review(
                    target_id="a",
                    ingestion_run_id=run_a.id,
                    rating=5,
                    text="January great",
                    review_date="2026-01-02",
                    reviewer_name="A",
                ),
                Review(
                    target_id="a",
                    ingestion_run_id=run_a.id,
                    rating=2,
                    text="January poor",
                    review_date="2026-01-29T18:00:00Z",
                ),
                Review(
                    target_id="a",
                    ingestion_run_id=run_a.id,
                    rating=3,
                    text="March okay",
                    review_date="2026-03-01",
                ),
                Review(
                    target_id="a",
                    ingestion_run_id=run_a.id,
                    rating=4,
                    text="March good",
                    review_date="2026-03-12T23:45:00Z",
                ),
                Review(
                    target_id="a",
                    ingestion_run_id=run_a.id,
                    rating=5,
                    text="Not a dated review",
                    review_date="2 weeks ago",
                ),
                Review(
                    target_id="a",
                    ingestion_run_id=run_a.id,
                    rating=5,
                    text="No date",
                    review_date=None,
                ),
                Review(
                    target_id="b",
                    ingestion_run_id=run_b.id,
                    rating=1,
                    text="Private Bob review",
                    review_date="2026-02-03",
                ),
            ]
        )
    yield engine
    engine.dispose()


def test_trends_include_empty_months_and_rating_groups(trend_db):
    value = calculate_review_trends(trend_db, owner_id="alice", target_id="a")
    assert (
        value["total_review_count"],
        value["dated_review_count"],
        value["undated_review_count"],
    ) == (6, 4, 2)
    assert [row["period"] for row in value["periods"]] == ["2026-01", "2026-02", "2026-03"]
    jan, feb, mar = value["periods"]
    assert (jan["review_count"], jan["average_rating"], jan["rating_sum"]) == (2, 3.5, 7)
    assert (jan["positive_count"], jan["neutral_count"], jan["negative_count"]) == (1, 0, 1)
    assert jan["positive_percent"] == 50
    assert (feb["review_count"], feb["average_rating"], feb["positive_percent"]) == (0, None, None)
    assert (mar["review_count"], mar["average_rating"], mar["neutral_count"]) == (2, 3.5, 1)
    assert all(
        "Private Bob review" not in ex["text"] for row in value["periods"] for ex in row["examples"]
    )


def test_cross_user_or_unknown_target_has_no_trends(trend_db):
    for target in ("a", "missing"):
        with pytest.raises(NotFound):
            calculate_review_trends(trend_db, owner_id="bob", target_id=target)


def test_valid_iso_date_and_timezone_boundary():
    assert _month_from_date("2026-01-01") == "2026-01"
    assert _month_from_date("2026-01-01T00:10:00+02:00") == "2025-12"
    assert _month_from_date("2026-01-01T00:10:00Z") == "2026-01"
    assert _month_from_date("2026-02-31") is None
    assert _month_from_date("3 months ago") is None
    assert _month_from_date(None) is None


def test_trends_endpoint_requires_login_and_isolates_users(client, auth_header):
    alice = auth_header("alice")
    bob = auth_header("bob")
    creation = client.post(
        "/api/targets",
        json={
            "name": "Demo",
            "platform": "google_maps",
            "source_url": "https://www.google.com/maps/place/Test",
        },
        headers=alice,
    )
    assert creation.status_code == 201
    target_id = creation.get_json()["id"]

    unauth = client.get(f"/api/targets/{target_id}/trends")
    denied = client.get(f"/api/targets/{target_id}/trends", headers=bob)
    good = client.get(f"/api/targets/{target_id}/trends", headers=alice)
    assert unauth.status_code == 401
    assert denied.status_code == 404
    assert good.status_code == 200
    assert good.get_json()["periods"] == []
    assert good.get_json()["dated_review_count"] == 0


def test_examples_are_bounded_to_five(trend_db):
    with Session(trend_db) as session, session.begin():
        run = session.query(IngestionRun).filter_by(target_id="a").first()
        for idx in range(15):
            session.add(
                Review(
                    target_id="a",
                    ingestion_run_id=run.id,
                    rating=4,
                    text=f"Extra {idx}",
                    review_date="2026-03-15",
                )
            )
    value = calculate_review_trends(trend_db, owner_id="alice", target_id="a")
    march = value["periods"][-1]
    assert march["review_count"] == 17
    assert len(march["examples"]) == 5


def test_imported_analysis_preview_import_and_trends(client, auth_header):
    """S4-001/S4-002: imported-analysis preview and mapping feed the trends endpoint."""
    import io
    import json

    auth = auth_header("demo")
    created = client.post(
        "/api/targets", json={"name": "Synthetic demo", "kind": "imported"}, headers=auth
    )
    assert created.status_code == 201
    target_id = created.get_json()["id"]
    content = (
        b"review_text,rating,review_date,reviewer_name\n"
        b"First visit,5,2026-01-05,Demo Reviewer A\n"
        b"Second visit,2,2026-03-12,Demo Reviewer B\n"
    )
    url = f"/api/targets/{target_id}/ingestions"
    preview = client.post(
        f"{url}/preview",
        data={"file": (io.BytesIO(content), "demo.csv")},
        headers=auth,
    )
    assert preview.status_code == 200, preview.get_json()
    mapping = {
        "review_text": "review_text",
        "rating": "rating",
        "review_date": "review_date",
        "reviewer_name": "reviewer_name",
    }
    imported = client.post(
        f"{url}/import",
        data={"file": (io.BytesIO(content), "demo.csv"), "mapping": json.dumps(mapping)},
        headers=auth,
    )
    assert imported.status_code == 201, imported.get_json()
    assert imported.get_json()["run"]["imported_count"] == 2
    trends = client.get(f"/api/targets/{target_id}/trends", headers=auth)
    assert trends.status_code == 200
    data = trends.get_json()
    assert [x["period"] for x in data["periods"]] == ["2026-01", "2026-02", "2026-03"]
    assert [x["review_count"] for x in data["periods"]] == [1, 0, 1]
    assert data["dated_review_count"] == 2
    assert (
        client.get(f"/api/targets/{target_id}/trends", headers=auth_header("other")).status_code
        == 404
    )
