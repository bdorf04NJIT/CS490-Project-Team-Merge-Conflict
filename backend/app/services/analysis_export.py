"""Human-readable Markdown export of one owned saved analysis (S3-018).

The export reads only persisted, owner-scoped data: the AnalysisTarget, the summary of
its current review dataset, and its latest ingestion run. Another user's analysis and a
missing id raise the same NotFound as every other target route.

Q&A history is not persisted yet (S3-006), so the export says so instead of inventing
one. When questions are saved, add them (and their supporting review references) in
``_qa_section``.
"""

import re
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from .export_naming import export_filename, format_timestamp
from .review_summary import summarize_reviews
from .targets import find_owned_target

PLATFORM_LABELS = {"google_maps": "Google Maps"}

STATUS_LABELS = {
    "succeeded": "Succeeded",
    "partial": "Partially succeeded",
    "failed": "Failed",
}

# Same wording the frontend uses for skipped-record categories (lib/skipReasons.ts).
SKIP_REASON_LABELS = {
    "missing_text": "missing review text",
    "text_too_long": "review text too long",
    "invalid_rating": "missing or invalid rating",
    "malformed_record": "malformed source record",
}

# Characters that can start Markdown formatting, links, raw HTML, or table cells.
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>#|~])")


def md_text(value):
    """Render user or provider text as literal Markdown text on a single line.

    Analysis names, URLs, and run messages are not trusted Markdown. Escaping stops a
    name like ``[click](javascript:...)`` or ``<img ...>`` from becoming a link or HTML
    in a Markdown viewer, and folding newlines stops it from adding headings or lines.
    """
    single_line = " ".join(str(value).split())
    return _MARKDOWN_SPECIAL.sub(r"\\\1", single_line)


def _export_details(exported_at, latest_run):
    """Opening line: when the file was made and how fresh its review data is (S3-019)."""
    line = f"ReviewLens analysis export. Exported {format_timestamp(exported_at)}."
    if latest_run is not None:
        line += f" Review data as of {format_timestamp(latest_run['completed_at'])}."
    return [line]


def _source_section(target):
    platform = PLATFORM_LABELS.get(target.platform, target.platform)
    return [
        "## Source",
        "",
        f"- **Review platform:** {md_text(platform)}",
        f"- **Source URL:** {md_text(target.source_url)}",
        f"- **Analysis created:** {format_timestamp(target.created_at)}",
    ]


def _dataset_lines(summary):
    count = summary["review_count"]
    lines = ["### Current review dataset", "", f"- **Reviews:** {count}"]
    if not count:
        return [*lines, "", "No reviews have been saved for this analysis yet."]
    lines += [
        f"- **Average rating:** {summary['average_rating']:.2f} / 5",
        "",
        "| Rating | Reviews |",
        "| --- | ---: |",
    ]
    distribution = summary["rating_distribution"]
    lines += [
        f"| {star} star{'' if star == '1' else 's'} | {distribution[star]} |" for star in "54321"
    ]
    return lines


def _skip_detail(reasons):
    parts = [
        f"{count} {SKIP_REASON_LABELS.get(reason, 'could not be processed')}"
        for reason, count in sorted(reasons.items())
    ]
    return f" ({', '.join(parts)})" if parts else ""


def _latest_run_lines(run):
    lines = ["### Latest ingestion", ""]
    if run is None:
        return [*lines, "Reviews have not been ingested for this analysis yet."]
    lines += [
        f"- **Status:** {STATUS_LABELS.get(run['status'], md_text(run['status']))}",
        f"- **Completed:** {format_timestamp(run['completed_at'])}",
        f"- **Records received:** {run['total_count']}",
        f"- **New reviews added:** {run['imported_count']}",
    ]
    if run["already_saved_count"]:
        lines.append(f"- **Already saved:** {run['already_saved_count']}")
    if run["skipped_count"]:
        lines.append(
            f"- **Skipped:** {run['skipped_count']}{_skip_detail(run['skip_reasons'])}"
            " - not included in the review dataset"
        )
    if run["message"]:
        lines.append(f"- **Message:** {md_text(run['message'])}")
    return lines


def _qa_section():
    return [
        "## Q&A history",
        "",
        "No questions and answers have been saved for this analysis.",
    ]


def export_analysis_markdown(engine, *, owner_id, target_id, now=None):
    """Return ``(filename, markdown)`` for an analysis owned by ``owner_id``.

    Raises NotFound for a missing or foreign analysis before anything is rendered.
    """
    with Session(engine) as session:
        target = find_owned_target(session, owner_id=owner_id, target_id=target_id)
        session.expunge(target)
    summary = summarize_reviews(engine, owner_id=owner_id, target_id=target_id)
    exported_at = now or datetime.now(UTC)

    lines = [
        f"# {md_text(target.name)}",
        "",
        *_export_details(exported_at, summary["latest_ingestion"]),
        "",
        *_source_section(target),
        "",
        "## Ingestion summary",
        "",
        *_dataset_lines(summary),
        "",
        *_latest_run_lines(summary["latest_ingestion"]),
        "",
        *_qa_section(),
        "",
    ]
    return export_filename(target.name, "analysis"), "\n".join(lines)
