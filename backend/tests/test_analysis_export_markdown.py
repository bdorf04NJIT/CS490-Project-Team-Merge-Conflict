"""S3-018: export a saved analysis as human-readable Markdown.

Service tests seed persisted rows directly, so the export can only be right if it reads
persisted data. API tests prove the download contract and ownership at the HTTP boundary.
"""

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session

from app.errors import NotFound
from app.models import AnalysisTarget, Base, IngestionRun, QaEntry, Review
from app.services.analysis_export import EXCERPT_LENGTH, export_analysis_markdown, md_text
from app.services.export_naming import export_filename
from app.services.qa_history import clear_history, record_answer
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


class FakeGemini:
    def answer(self, *, system_prompt, user_content):
        return json.dumps({"status": "answered", "answer": "Mixed.", "review_ids": []})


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


def test_export_excludes_other_analyses_reviews(storage):
    seed(storage, [1, 1, 1], target_id="theirs", owner_id="user-b")
    seed(storage, [5])
    _, markdown = export(storage)
    assert "- **Reviews:** 1" in markdown
    assert "Someone Else" not in markdown


# --- Q&A history -----------------------------------------------------------------------

NO_QA = "No questions and answers have been saved for this analysis."


def seed_reviews(engine, reviews, *, target_id="mine", owner_id="user-a"):
    """Save full review records; return their ids keyed by review text."""
    persist_reviews(
        engine,
        owner_id=owner_id,
        target_id=target_id,
        source_kind="google_maps",
        reviews=reviews,
        skipped_count=0,
    )
    with Session(engine) as session:
        rows = session.scalars(select(Review).where(Review.target_id == target_id)).all()
        return {row.text: row.id for row in rows}


def ask(
    engine,
    question,
    *,
    status="answered",
    answer="An answer.",
    review_ids=(),
    considered=10,
    target_id="mine",
    owner_id="user-a",
):
    """Save one reply through the real S3-006 service, as the questions route does."""
    return record_answer(
        engine,
        owner_id=owner_id,
        target_id=target_id,
        question=question,
        result={
            "status": status,
            "answer": answer,
            "review_ids": list(review_ids),
            "reviews_considered": considered,
        },
    )


def qa_section(markdown):
    return markdown.split("## Q&A history", 1)[1]


def test_q_and_a_section_without_saved_questions_says_so(storage):
    seed(storage, [4])
    _, markdown = export(storage)
    assert "## Q&A history" in markdown
    assert qa_section(markdown).strip() == NO_QA


def test_q_and_a_is_exported_in_the_order_it_was_asked(storage):
    for question in ("First question?", "Second question?", "Third question?"):
        ask(storage, question)
    # Make the newest entry's timestamp the oldest: the saved order still wins.
    with Session(storage) as session, session.begin():
        session.execute(
            update(QaEntry)
            .where(QaEntry.question == "Third question?")
            .values(created_at=datetime(2026, 1, 1, tzinfo=UTC))
        )

    section = qa_section(export(storage)[1])

    assert re.findall(r"^### Q(\d): (.+)$", section, re.M) == [
        ("1", "First question?"),
        ("2", "Second question?"),
        ("3", "Third question?"),
    ]
    assert NO_QA not in section
    assert "- **Saved:** 2026-01-01 00:00 UTC" in section


def test_answered_entry_shows_answer_evidence_and_supporting_reviews(storage):
    ids = seed_reviews(
        storage,
        [
            {
                "text": "Great espresso and friendly baristas.",
                "rating": 5,
                "reviewer_name": "Alice",
                "review_date": "2026-10-01",
            },
            {"text": "Espresso was " + "really " * 60 + "good.", "rating": 4},
            {"text": "Too loud to work.", "rating": 2, "reviewer_name": "Bob"},
        ],
    )
    long_text = next(text for text in ids if text.startswith("Espresso was"))
    ask(
        storage,
        "How is the espresso?",
        answer="Customers love the espresso.\n\n\nA few call it pricey.\nSome say it's slow.\n\n  \n",
        review_ids=[ids["Great espresso and friendly baristas."], ids[long_text]],
        considered=3,
    )

    section = qa_section(export(storage)[1])

    assert "### Q1: How is the espresso?" in section
    assert re.search(r"^- \*\*Saved:\*\* \d{4}-\d\d-\d\d \d\d:\d\d UTC$", section, re.M)
    assert "**Status:**" not in section
    # Line breaks survive in one blockquote: paragraphs stay apart (extra blank lines
    # collapse) and a single newline is a hard break (trailing backslash).
    assert (
        "\n\n> Customers love the espresso.\n>\n> A few call it pricey.\\\n"
        "> Some say it's slow.\n\n"
    ) in section
    assert "2 of 3 reviews mention this." in section
    assert "**Supporting reviews:**" in section
    assert "- **5 stars** - Alice - 2026-10-01: Great espresso and friendly baristas." in section
    # A long review is cut to a short excerpt at a word boundary.
    long_line = next(line for line in section.splitlines() if "Espresso was" in line)
    assert long_line.startswith("- **4 stars**: Espresso was really")
    assert long_line.endswith("really...")
    assert len(long_line) < len("- **4 stars**: ") + EXCERPT_LENGTH + len("...") + 1
    # Uncited reviews are not listed as evidence.
    assert "Too loud" not in section


@pytest.mark.parametrize(
    ("status", "label"),
    [
        ("insufficient_evidence", "Not covered by these reviews"),
        ("out_of_scope", "Outside the scope of these reviews"),
    ],
)
def test_unanswered_entries_show_their_label_and_no_evidence(storage, status, label):
    ids = seed_reviews(storage, [{"text": "Nice patio.", "rating": 4}])
    ask(
        storage,
        "Is parking easy?",
        status=status,
        answer="The reviews don't say.",
        review_ids=[ids["Nice patio."]],
    )

    section = qa_section(export(storage)[1])

    assert f"- **Status:** {label}" in section
    assert "> The reviews don't say." in section
    assert "mention" not in section
    assert "Based on" not in section
    assert "Supporting reviews" not in section
    assert "Nice patio." not in section


@pytest.mark.parametrize(
    ("cited", "considered", "expected"),
    [
        (1, 1, "1 of 1 review mentions this."),
        (1, 12, "1 of 12 reviews mentions this."),
        (3, 12, "3 of 12 reviews mention this."),
        (2, 1, "Based on 2 reviews."),
        (1, 0, "Based on 1 review."),
    ],
)
def test_evidence_line_matches_the_q_and_a_panel_wording(storage, cited, considered, expected):
    texts = [f"Review {i}." for i in range(cited)]
    ids = seed_reviews(storage, [{"text": text, "rating": 3} for text in texts])
    ask(storage, "Q?", review_ids=[ids[text] for text in texts], considered=considered)
    assert f"\n{expected}\n" in qa_section(export(storage)[1])


def test_cited_review_that_no_longer_exists_is_omitted(storage):
    ids = seed_reviews(storage, [{"text": "Still here.", "rating": 5}])
    ask(storage, "Q?", review_ids=["deleted-review-id", ids["Still here."]], considered=4)

    section = qa_section(export(storage)[1])

    assert "1 of 4 reviews mentions this." in section
    assert "- **5 stars**: Still here." in section
    assert "deleted-review-id" not in section


def test_answer_whose_citations_all_disappeared_shows_no_evidence(storage):
    ask(storage, "Q?", answer="Answer kept.", review_ids=["gone"], considered=4)
    section = qa_section(export(storage)[1])
    assert "> Answer kept." in section
    assert "mention" not in section
    assert "Supporting reviews" not in section


def test_export_never_includes_another_analysis_q_and_a(storage):
    with Session(storage) as session, session.begin():
        session.add(
            AnalysisTarget(
                id="mine-too",
                owner_id="user-a",
                name="Other Cafe",
                platform="google_maps",
                source_url=SOURCE_URL,
            )
        )
    other_ids = seed_reviews(storage, [{"text": "OTHER REVIEW", "rating": 1}], target_id="mine-too")
    theirs_ids = seed_reviews(
        storage, [{"text": "THEIR REVIEW", "rating": 1}], target_id="theirs", owner_id="user-b"
    )
    ask(
        storage,
        "OTHER QUESTION",
        answer="OTHER ANSWER",
        review_ids=other_ids.values(),
        target_id="mine-too",
    )
    ask(
        storage,
        "THEIR QUESTION",
        answer="THEIR ANSWER",
        review_ids=theirs_ids.values(),
        target_id="theirs",
        owner_id="user-b",
    )
    # Even a citation of another analysis's review saved on this one is never resolved.
    ask(storage, "My question", review_ids=[*other_ids.values(), *theirs_ids.values()])

    _, markdown = export(storage)

    assert "### Q1: My question" in markdown
    assert "### Q2" not in markdown
    for foreign in ("OTHER", "THEIR"):
        assert foreign not in markdown
    assert "Supporting reviews" not in markdown
    with pytest.raises(NotFound):
        export(storage, target_id="theirs")


def test_q_and_a_text_cannot_inject_markdown_structure(storage):
    ask(
        storage,
        "# Heading\n- item",
        answer="## fake\n- injected item\n1. step\n---\n> quote\n<script>x</script>",
    )

    section = qa_section(export(storage)[1])

    assert r"### Q1: \# Heading - item" in section
    lines = section.splitlines()
    # No line the user or model wrote starts a heading, list, rule, or raw HTML.
    assert not [
        line
        for line in lines
        if re.match(r"#|- item|- injected|1\.|---|<", line) and not line.startswith("### Q1: ")
    ]
    answer = [line for line in lines if line.startswith(">")]
    assert answer == [
        "> \\#\\# fake\\",
        "> \\- injected item\\",
        "> 1\\. step\\",
        "> \\---\\",
        "> \\> quote\\",
        "> \\<script\\>x\\</script\\>",
    ]


def test_cleared_history_exports_the_empty_line(storage):
    ask(storage, "Will this be cleared?")
    assert "Will this be cleared?" in export(storage)[1]

    clear_history(storage, owner_id="user-a", target_id="mine")

    assert qa_section(export(storage)[1]).strip() == NO_QA


def test_api_export_includes_questions_asked_through_the_api(client, auth_header):
    headers = auth_header("user-a")
    target_id = _create(client, headers)
    client.application.extensions["gemini"] = FakeGemini()
    # Questions need saved reviews; seed them on the app's own database.
    seed(client.application.extensions["database"], [5, 4], target_id=target_id)
    response = client.post(
        f"/api/targets/{target_id}/questions",
        json={"question": "How is the coffee?"},
        headers=headers,
    )
    assert response.status_code == 200

    body = client.get(f"/api/targets/{target_id}/exports/markdown", headers=headers).get_data(
        as_text=True
    )

    assert "### Q1: How is the coffee?" in body
    assert "> Mixed." in body
    assert NO_QA not in body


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
