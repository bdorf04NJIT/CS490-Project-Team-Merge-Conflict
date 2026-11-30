"""S3-018: export a saved analysis as human-readable Markdown.

Service tests seed persisted rows directly, so the export can only be right if it reads
persisted data. API tests prove the download contract and ownership at the HTTP boundary.
"""

import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session

from app.errors import NotFound
from app.models import AnalysisTarget, Base, IngestionRun
from app.services.analysis_export import export_analysis_markdown, md_text
from app.services.export_naming import export_filename
from app.services.review_storage import persist_reviews, record_failed_run

SOURCE_URL = "https://www.google.com/maps/place/Blue+Bottle+Mint+Plaza"
NOW = datetime(2026, 11, 28, 15, 41, tzinfo=UTC)
NOT_FOUND = {"error": {"code": "NOT_FOUND", "message": "We couldn't find that analysis target."}}


@pytest.fixture
def storage():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        session.add_all(
            [
                AnalysisTarget(
                    id="mine",
                    owner_id="user-a",
                    name="Blue Bottle Mint Plaza",
                    platform="google_maps",
                    source_url=SOURCE_URL,
                    created_at=datetime(2026, 11, 20, 9, 5, tzinfo=UTC),
                ),
                AnalysisTarget(
                    id="theirs",
                    owner_id="user-b",
                    name="Someone Else's Cafe",
                    platform="google_maps",
                    source_url="https://www.google.com/maps/place/Secret",
                ),
            ]
        )
    yield engine
    engine.dispose()


def seed(engine, ratings, *, target_id="mine", owner_id="user-a", skipped=0, reasons=None):
    return persist_reviews(
        engine,
        owner_id=owner_id,
        target_id=target_id,
        source_kind="google_maps",
        reviews=[{"text": f"review {i}", "rating": r} for i, r in enumerate(ratings)],
        skipped_count=skipped,
        skip_reasons=reasons,
    )


def backdate_runs(engine):
    """Make existing runs older, so the next one is unambiguously the latest.

    Runs saved back-to-back can share a started_at on coarse clocks (e.g. Windows).
    """
    with Session(engine) as session, session.begin():
        session.execute(
            update(IngestionRun).values(started_at=IngestionRun.started_at - timedelta(hours=1))
        )


def export(engine, target_id="mine", owner_id="user-a"):
    return export_analysis_markdown(engine, owner_id=owner_id, target_id=target_id, now=NOW)


# --- Content ---------------------------------------------------------------------------


def test_export_includes_name_source_summary_and_latest_run(storage):
    seed(storage, [5, 5, 4, 2], skipped=1, reasons={"missing_text": 1})
    filename, markdown = export(storage)

    assert filename == "blue-bottle-mint-plaza-analysis.md"
    assert markdown.startswith("# Blue Bottle Mint Plaza\n")
    assert re.search(
        r"^ReviewLens analysis export\. Exported 2026-11-28 15:41 UTC\. "
        r"Review data as of \d{4}-\d\d-\d\d \d\d:\d\d UTC\.$",
        markdown,
        re.M,
    )
    assert "- **Review platform:** Google Maps" in markdown
    assert f"- **Source URL:** {SOURCE_URL}" in markdown
    assert "- **Analysis created:** 2026-11-20 09:05 UTC" in markdown
    assert "- **Reviews:** 4" in markdown
    assert "- **Average rating:** 4.00 / 5" in markdown
    assert "| 5 stars | 2 |" in markdown
    assert "| 4 stars | 1 |" in markdown
    assert "| 3 stars | 0 |" in markdown
    assert "| 1 star | 0 |" in markdown
    assert "- **Status:** Partially succeeded" in markdown
    assert "- **Records received:** 5" in markdown
    assert "- **New reviews added:** 4" in markdown
    assert "- **Skipped:** 1 (1 missing review text)" in markdown


def test_export_reports_reviews_already_saved_by_a_refresh(storage):
    seed(storage, [5, 4])
    backdate_runs(storage)
    seed(storage, [5, 4, 3])  # the first two match reviews already saved
    _, markdown = export(storage)
    assert "- **Reviews:** 3" in markdown
    assert "- **New reviews added:** 1" in markdown
    assert "- **Already saved:** 2" in markdown


def test_failed_refresh_shows_failed_run_without_hiding_current_dataset(storage):
    seed(storage, [5, 3])
    backdate_runs(storage)
    record_failed_run(
        storage,
        owner_id="user-a",
        target_id="mine",
        source_kind="google_maps",
        message="The review source is unavailable.",
    )
    _, markdown = export(storage)
    assert "- **Reviews:** 2" in markdown
    assert "- **Status:** Failed" in markdown
    assert "- **Message:** The review source is unavailable." in markdown


def test_analysis_without_ingestion_exports_empty_state(storage):
    _, markdown = export(storage)
    assert "- **Reviews:** 0" in markdown
    assert "No reviews have been saved for this analysis yet." in markdown
    assert "Reviews have not been ingested for this analysis yet." in markdown
    assert "Average rating" not in markdown
    assert "Review data as of" not in markdown


def test_q_and_a_section_does_not_invent_history(storage):
    seed(storage, [4])
    _, markdown = export(storage)
    assert "## Q&A history" in markdown
    assert "No questions and answers have been saved for this analysis." in markdown


def test_export_excludes_other_analyses_reviews(storage):
    seed(storage, [1, 1, 1], target_id="theirs", owner_id="user-b")
    seed(storage, [5])
    _, markdown = export(storage)
    assert "- **Reviews:** 1" in markdown
    assert "Someone Else" not in markdown


# --- Untrusted text --------------------------------------------------------------------


def test_names_cannot_inject_markdown_links_html_or_headings(storage):
    with Session(storage) as session, session.begin():
        session.get(AnalysisTarget, "mine").name = "[Click](javascript:alert(1)) <img src=x>\n# Hi"
    _, markdown = export(storage)
    first_line = markdown.splitlines()[0]
    assert first_line == r"# \[Click\](javascript:alert(1)) \<img src=x\> \# Hi"
    assert "\n# Hi" not in markdown


def test_md_text_escapes_formatting_characters():
    assert md_text("a*b_c`d|e~f\\g") == r"a\*b\_c\`d\|e\~f\\g"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Blue Bottle — Mint Plaza!", "blue-bottle-mint-plaza-analysis.md"),
        ("  Joe's  Coffee  ", "joe-s-coffee-analysis.md"),
        ("カフェ", "reviewlens-analysis.md"),
        ("x" * 300, f"{'x' * 80}-analysis.md"),
    ],
)
def test_export_filename_is_a_safe_descriptive_slug(name, expected):
    assert export_filename(name, "analysis", "md") == expected


# --- Ownership -------------------------------------------------------------------------


def test_foreign_and_missing_analyses_raise_not_found(storage):
    seed(storage, [5], target_id="theirs", owner_id="user-b")
    with pytest.raises(NotFound):
        export(storage, target_id="theirs")
    with pytest.raises(NotFound):
        export(storage, target_id="does-not-exist")


# --- API -------------------------------------------------------------------------------


def _create(client, headers, name="Blue Bottle Mint Plaza"):
    response = client.post(
        "/api/targets",
        json={"name": name, "platform": "google_maps", "source_url": SOURCE_URL},
        headers=headers,
    )
    assert response.status_code == 201
    return response.get_json()["id"]


def test_api_downloads_markdown_attachment(client, auth_header):
    headers = auth_header("user-a")
    target_id = _create(client, headers)

    response = client.get(f"/api/targets/{target_id}/exports/markdown", headers=headers)

    assert response.status_code == 200
    assert response.headers["Content-Type"] == "text/markdown; charset=utf-8"
    assert (
        response.headers["Content-Disposition"]
        == 'attachment; filename="blue-bottle-mint-plaza-analysis.md"'
    )
    assert response.headers["Cache-Control"] == "no-store"
    body = response.get_data(as_text=True)
    assert body.startswith("# Blue Bottle Mint Plaza\n")
    assert "## Ingestion summary" in body


def test_api_denies_another_users_analysis(client, auth_header):
    target_id = _create(client, auth_header("user-a"))

    response = client.get(
        f"/api/targets/{target_id}/exports/markdown", headers=auth_header("user-b")
    )

    assert response.status_code == 404
    assert response.get_json() == NOT_FOUND
    assert "Content-Disposition" not in response.headers


def test_api_requires_authentication(client, auth_header):
    target_id = _create(client, auth_header("user-a"))
    response = client.get(f"/api/targets/{target_id}/exports/markdown")
    assert response.status_code == 401
