"""S3-011: refreshing an analysis never stores a second record for the same source review.

Strategy (documented in docs/review-ingestion-source.md): a stable source_review_id when
the source supplies one, otherwise a normalized fingerprint of stable review attributes.
"""

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.adapters.review_source_csv import RawReviewBatch
from app.models import AnalysisTarget, Base, Review
from app.services import review_storage
from app.services.review_normalization import NormalizedReview, review_fingerprint
from app.services.review_storage import list_reviews, persist_reviews


def make_target(client, auth_header):
    response = client.post(
        "/api/targets",
        json={
            "name": "Coffee shop",
            "platform": "google_maps",
            "source_url": "https://www.google.com/maps/place/Coffee+Shop",
        },
        headers=auth_header("user-a"),
    )
    assert response.status_code == 201
    return response.get_json()["id"]


@pytest.fixture
def storage():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        for target_id, owner in (("a", "user-a"), ("b", "user-b")):
            session.add(
                AnalysisTarget(
                    id=target_id,
                    owner_id=owner,
                    name=target_id,
                    platform="google_maps",
                    source_url="https://www.google.com/maps/place/X",
                )
            )
    yield engine
    engine.dispose()


def refresh(engine, reviews, *, owner_id="user-a", target_id="a"):
    return persist_reviews(
        engine,
        owner_id=owner_id,
        target_id=target_id,
        source_kind="serpapi_google_maps",
        reviews=reviews,
        skipped_count=0,
    )


def stored_count(engine, target_id="a"):
    with Session(engine) as session:
        return session.scalar(select(func.count()).where(Review.target_id == target_id))


def review(text, rating=4.0, **fields):
    return {"text": text, "rating": rating, **fields}


# --- Fingerprint --------------------------------------------------------------------------


def test_fingerprint_is_deterministic_and_ignores_cosmetic_differences():
    a = review("Great  coffee,\nfriendly staff", reviewer_name="Ann Lee", review_date="2026-01-02")
    b = review(" great coffee, FRIENDLY staff ", reviewer_name="ann  lee", review_date="2026-01-02")
    assert review_fingerprint(a) == review_fingerprint(b)
    assert review_fingerprint(a) == review_fingerprint(dict(a))
    assert len(review_fingerprint(a)) == 64


def test_fingerprint_accepts_normalized_reviews_and_review_rows():
    fields = dict(text="Nice", rating=5.0, reviewer_name="Bo", review_date="2026-02-01")
    expected = review_fingerprint(fields)
    assert review_fingerprint(NormalizedReview(**fields)) == expected
    assert review_fingerprint(Review(**fields)) == expected
    # An integer rating from one source equals the same float rating from another.
    assert review_fingerprint({**fields, "rating": 5}) == expected


@pytest.mark.parametrize(
    "change",
    [
        {"text": "Nice!"},
        {"rating": 4.0},
        {"reviewer_name": "Cy"},
        {"review_date": "2026-02-02"},
        {"source_name": "Google"},
    ],
)
def test_fingerprint_changes_when_any_stable_attribute_differs(change):
    base = dict(text="Nice", rating=5.0, reviewer_name="Bo", review_date="2026-02-01")
    assert review_fingerprint({**base, **change}) != review_fingerprint(base)


def test_fingerprint_fields_cannot_run_together():
    assert review_fingerprint(review("b c", reviewer_name="a")) != review_fingerprint(
        review("c", reviewer_name="a b")
    )


# --- Stable source identifiers -----------------------------------------------------------


def test_same_source_id_is_stored_once_across_many_refresh_batches(storage):
    batches = [["g1", "g2"], ["g2", "g3"], ["g1", "g2", "g3"], ["g3"]]
    imported = [
        refresh(storage, [review(f"Review {i}", source_review_id=i) for i in ids])["imported_count"]
        for ids in batches
    ]
    assert imported == [2, 1, 0, 0]
    assert stored_count(storage) == 3
    ids = sorted(
        r["source_review_id"] for r in list_reviews(storage, owner_id="user-a", target_id="a")
    )
    assert ids == ["g1", "g2", "g3"]


def test_same_source_id_repeated_inside_one_batch_is_stored_once(storage):
    run = refresh(
        storage,
        [review("First copy", source_review_id="g1"), review("Second copy", source_review_id="g1")],
    )
    assert (run["imported_count"], run["already_saved_count"]) == (1, 1)
    assert stored_count(storage) == 1


def test_source_id_wins_even_when_the_review_text_was_edited(storage):
    refresh(storage, [review("Good", source_review_id="g1")])
    run = refresh(storage, [review("Good, edited later", rating=3.0, source_review_id="g1")])
    assert run["imported_count"] == 0
    assert stored_count(storage) == 1


def test_distinct_source_ids_with_identical_content_are_both_kept(storage):
    run = refresh(
        storage,
        [review("Great!", source_review_id="g1"), review("Great!", source_review_id="g2")],
    )
    assert run["imported_count"] == 2


# --- Fingerprint fallback ----------------------------------------------------------------


def test_review_without_source_id_is_stored_once_across_refreshes(storage):
    batch = [
        review("Great coffee", 5.0, reviewer_name="Ann", review_date="2026-01-02"),
        review("Slow service", 2.0, reviewer_name="Bo", review_date="2026-01-03"),
    ]
    assert refresh(storage, batch)["imported_count"] == 2
    # The source returns the same reviews again, with cosmetic whitespace/case noise.
    again = [
        review(" great coffee ", 5.0, reviewer_name="ANN", review_date="2026-01-02"),
        review("New review", 4.0, reviewer_name="Cy", review_date="2026-01-04"),
    ]
    run = refresh(storage, again)
    assert (run["imported_count"], run["already_saved_count"]) == (1, 1)
    assert refresh(storage, batch + again)["imported_count"] == 0
    assert stored_count(storage) == 3


def test_review_without_source_id_repeated_inside_one_batch_is_stored_once(storage):
    run = refresh(storage, [review("Same", reviewer_name="Ann")] * 3)
    assert (run["imported_count"], run["already_saved_count"]) == (1, 2)
    assert stored_count(storage) == 1


def test_different_reviews_without_source_ids_are_all_kept(storage):
    run = refresh(
        storage,
        [
            review("Great!", 5.0, reviewer_name="Ann"),
            review("Great!", 5.0, reviewer_name="Bo"),
            review("Great!", 4.0, reviewer_name="Ann"),
        ],
    )
    assert run["imported_count"] == 3


def test_review_first_saved_without_id_matches_same_review_later_returned_with_id(storage):
    fields = dict(reviewer_name="Ann", review_date="2026-01-02")
    refresh(storage, [review("Great coffee", 5.0, **fields)])
    run = refresh(storage, [review("Great coffee", 5.0, source_review_id="g1", **fields)])
    assert run["imported_count"] == 0
    assert stored_count(storage) == 1


def test_review_first_saved_with_id_matches_same_review_later_returned_without_id(storage):
    fields = dict(reviewer_name="Ann", review_date="2026-01-02")
    refresh(storage, [review("Great coffee", 5.0, source_review_id="g1", **fields)])
    run = refresh(storage, [review("Great coffee", 5.0, **fields)])
    assert run["imported_count"] == 0
    assert stored_count(storage) == 1


# --- Scope and concurrency ---------------------------------------------------------------


def test_duplicates_are_detected_per_target_not_across_targets(storage):
    refresh(storage, [review("Great", source_review_id="g1"), review("Okay", reviewer_name="Ann")])
    run = refresh(
        storage,
        [review("Great", source_review_id="g1"), review("Okay", reviewer_name="Ann")],
        owner_id="user-b",
        target_id="b",
    )
    assert run["imported_count"] == 2
    assert (stored_count(storage, "a"), stored_count(storage, "b")) == (2, 2)


def test_refresh_locks_the_target_row_so_concurrent_refreshes_serialize(storage, monkeypatch):
    statements = []
    original = review_storage._owned_target

    def spy(session, **kwargs):
        statements.append(kwargs.get("lock", False))
        return original(session, **kwargs)

    monkeypatch.setattr(review_storage, "_owned_target", spy)
    refresh(storage, [review("Great", source_review_id="g1")])
    assert statements == [True]
    # On Postgres the locked lookup compiles to SELECT ... FOR UPDATE.
    query = select(AnalysisTarget).with_for_update()
    assert "FOR UPDATE" in str(query.compile(dialect=postgresql.dialect()))


# --- Through the refresh API -------------------------------------------------------------


def test_refreshing_through_the_api_never_duplicates_reviews_without_source_ids(
    client, auth_header
):
    target_id = make_target(client, auth_header)
    batches = [["Ann", "Bo"], ["Bo", "Cy"], ["Ann", "Bo", "Cy"]]

    class FakeProvider:
        def submit(self, *, target_id, source_url):
            rows = [
                {"snippet": f"Visit by {name}", "rating": 4, "user": {"name": name}}
                for name in batches.pop(0)
            ]
            return RawReviewBatch(rows=rows, source_kind="serpapi_google_maps")

    client.application.extensions["review_source"] = FakeProvider()
    url = f"/api/targets/{target_id}/ingestions"
    headers = auth_header("user-a")
    imported = [client.post(url, headers=headers).get_json()["imported_count"] for _ in range(3)]
    assert imported == [2, 1, 0]
    reviews = client.get(f"/api/targets/{target_id}/reviews", headers=headers).get_json()
    assert sorted(r["reviewer_name"] for r in reviews["reviews"]) == ["Ann", "Bo", "Cy"]
