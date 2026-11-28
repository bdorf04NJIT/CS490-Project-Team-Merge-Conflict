"""S3-012: a failed refresh preserves the last known-good review dataset.

Whatever goes wrong during re-ingestion (the provider is down, raises something
unexpected, returns nothing usable, or the database fails part-way through saving), the
reviews saved by earlier successful runs must remain the current dataset, unchanged. The
attempt is recorded as its own failed run and the user gets a meaningful, safe error.
The provider is a scripted fake, so no test calls SerpApi.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app import models
from app.adapters.review_source_csv import RawReviewBatch
from app.errors import IngestionUnavailable
from app.models import IngestionRun, Review
from app.services import ingestion

SOURCE_URL = "https://www.google.com/maps/place/Coffee+Shop"


@pytest.fixture(autouse=True)
def distinct_run_times(monkeypatch):
    """Give every timestamp a strictly later value than the one before it.

    The Windows clock ticks about every 15 ms, so a refresh that fails fast can get the
    same `started_at` as the run before it, and "latest run" then depends on random ids.
    """
    last = [datetime.min]

    class StrictlyIncreasingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            now = datetime.now(tz)
            if last[0] != datetime.min and now <= last[0]:
                now = last[0] + timedelta(microseconds=1)
            last[0] = now
            return now

    monkeypatch.setattr(models, "datetime", StrictlyIncreasingClock)


class ScriptedProvider:
    """Returns one scripted response per refresh: review ids, raw rows, or an exception."""

    def __init__(self, *responses):
        self.responses = list(responses)

    def submit(self, *, target_id, source_url):
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        rows = [
            row
            if isinstance(row, dict)
            else {"snippet": f"Review {row}", "rating": 4, "review_id": row}
            for row in response
        ]
        return RawReviewBatch(rows=rows, source_kind="serpapi_google_maps")


def make_target(client, auth_header):
    response = client.post(
        "/api/targets",
        json={"name": "Coffee shop", "platform": "google_maps", "source_url": SOURCE_URL},
        headers=auth_header(),
    )
    assert response.status_code == 201
    return response.get_json()["id"]


def refresh(client, auth_header, target_id):
    return client.post(f"/api/targets/{target_id}/ingestions", headers=auth_header())


def saved_ids(client, auth_header, target_id):
    body = client.get(f"/api/targets/{target_id}/reviews", headers=auth_header()).get_json()
    return sorted(review["source_review_id"] for review in body["reviews"])


def runs(client, target_id):
    with Session(client.application.extensions["database"]) as session:
        return [
            (run.status, run.imported_count, run.message)
            for run in session.scalars(
                select(IngestionRun)
                .where(IngestionRun.target_id == target_id)
                .order_by(IngestionRun.started_at, IngestionRun.id)
            )
        ]


def with_known_good_dataset(client, auth_header, failure):
    """Ingest g1 and g2 successfully, then run a refresh that fails with `failure`."""
    target_id = make_target(client, auth_header)
    client.application.extensions["review_source"] = ScriptedProvider(["g1", "g2"], failure)
    assert refresh(client, auth_header, target_id).status_code == 202
    return target_id, refresh(client, auth_header, target_id)


def assert_dataset_unchanged(client, auth_header, target_id):
    assert saved_ids(client, auth_header, target_id) == ["g1", "g2"]
    workspace = client.get(f"/api/targets/{target_id}", headers=auth_header()).get_json()
    assert workspace["review_count"] == 2
    assert workspace["latest_ingestion"]["status"] == "failed"
    assert workspace["latest_ingestion"]["imported_count"] == 0
    summary = client.get(f"/api/targets/{target_id}/summary", headers=auth_header()).get_json()
    assert summary["review_count"] == 2
    assert summary["rating_distribution"]["4"] == 2


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (IngestionUnavailable(), 503),
        ([], 422),  # the provider answered, but with no reviews at all
        ([{"snippet": "", "rating": 9}], 422),  # nothing usable
    ],
    ids=["provider-unavailable", "empty-result", "only-unusable-records"],
)
def test_failed_refresh_keeps_the_previous_dataset_current(client, auth_header, failure, status):
    target_id, response = with_known_good_dataset(client, auth_header, failure)

    assert response.status_code == status
    assert response.get_json()["error"]["message"]
    assert_dataset_unchanged(client, auth_header, target_id)
    assert [run[:2] for run in runs(client, target_id)] == [("succeeded", 2), ("failed", 0)]


def test_unexpected_provider_error_is_recorded_as_a_meaningful_failure(client, auth_header):
    target_id, response = with_known_good_dataset(
        client, auth_header, RuntimeError("secret-key-123 exploded at line 42")
    )

    # Not a bare 500: the user gets an ingestion failure they can act on.
    assert response.status_code == 503
    error = response.get_json()["error"]
    assert error == {"code": "INGESTION_UNAVAILABLE", "message": ingestion.FETCH_FAILED_MESSAGE}
    assert_dataset_unchanged(client, auth_header, target_id)
    # The internal cause never reaches the stored run either.
    assert runs(client, target_id)[-1] == ("failed", 0, ingestion.FETCH_FAILED_MESSAGE)


def test_unprocessable_provider_data_is_recorded_as_a_failure(client, auth_header, monkeypatch):
    target_id = make_target(client, auth_header)
    client.application.extensions["review_source"] = ScriptedProvider(["g1", "g2"], ["g3"])
    assert refresh(client, auth_header, target_id).status_code == 202

    def broken_normalize(rows):
        raise TypeError("unexpected row shape")

    monkeypatch.setattr(ingestion, "normalize_reviews", broken_normalize)
    response = refresh(client, auth_header, target_id)

    assert response.status_code == 422
    assert response.get_json()["error"]["message"] == ingestion.PROCESS_FAILED_MESSAGE
    assert_dataset_unchanged(client, auth_header, target_id)


def test_database_failure_mid_save_leaves_no_partial_result(client, auth_header):
    target_id = make_target(client, auth_header)
    client.application.extensions["review_source"] = ScriptedProvider(
        ["g1", "g2"], ["g3", "g4", "g5"]
    )
    assert refresh(client, auth_header, target_id).status_code == 202

    # Fail the refresh after its run row is written but while its reviews are saved.
    def fail_on_review_insert(session, flush_context, instances):
        if any(isinstance(obj, Review) for obj in session.new):
            raise RuntimeError("database connection lost")

    event.listen(Session, "before_flush", fail_on_review_insert)
    try:
        response = refresh(client, auth_header, target_id)
    finally:
        event.remove(Session, "before_flush", fail_on_review_insert)

    assert response.status_code == 503
    assert response.get_json()["error"]["message"] == ingestion.SAVE_FAILED_MESSAGE
    # None of g3-g5 were kept, and the half-written run was rolled back with them.
    assert_dataset_unchanged(client, auth_header, target_id)
    assert runs(client, target_id) == [
        ("succeeded", 2, "Import succeeded."),
        ("failed", 0, ingestion.SAVE_FAILED_MESSAGE),
    ]


def test_failure_to_record_the_failed_run_does_not_hide_the_real_error(
    client, auth_header, monkeypatch
):
    target_id = make_target(client, auth_header)
    client.application.extensions["review_source"] = ScriptedProvider(
        ["g1", "g2"], IngestionUnavailable("SerpApi is rate limited. Try again later.")
    )
    assert refresh(client, auth_header, target_id).status_code == 202

    def broken_record(*args, **kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(ingestion, "record_failed_run", broken_record)
    response = refresh(client, auth_header, target_id)

    assert response.status_code == 503
    assert response.get_json()["error"]["message"] == "SerpApi is rate limited. Try again later."
    assert saved_ids(client, auth_header, target_id) == ["g1", "g2"]


def test_refresh_after_a_failure_builds_on_the_preserved_dataset(client, auth_header):
    target_id = make_target(client, auth_header)
    client.application.extensions["review_source"] = ScriptedProvider(
        ["g1", "g2"], RuntimeError("boom"), ["g2", "g3"]
    )
    refresh(client, auth_header, target_id)
    refresh(client, auth_header, target_id)

    body = refresh(client, auth_header, target_id).get_json()

    assert (body["imported_count"], body["already_saved_count"], body["review_count"]) == (1, 1, 3)
    assert saved_ids(client, auth_header, target_id) == ["g1", "g2", "g3"]
    with Session(client.application.extensions["database"]) as session:
        assert session.scalar(select(func.count(IngestionRun.id))) == 3
