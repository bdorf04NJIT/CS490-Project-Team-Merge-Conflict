"""Human-readable Markdown export of one owned saved analysis (S3-018).

The export reads only persisted, owner-scoped data: the AnalysisTarget, the summary of
its current review dataset, its latest ingestion run, and its saved Q&A history. Another
user's analysis and a missing id raise the same NotFound as every other target route,
before anything is rendered.

The Q&A section lists the analysis's saved questions (S3-006) in the order they were
asked, each with when it was saved, its status label, the answer, and for answered
questions the evidence line and supporting reviews. Evidence comes from ``list_history``,
which resolves cited review ids only against this analysis's own reviews and drops ids
that no longer resolve, so another analysis's or user's reviews can never appear. With
no saved questions (or after the history is cleared, S3-008) the section says so.
"""

import re
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from .export_naming import export_filename, format_timestamp
from .qa_history import list_history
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

# Same wording the Q&A panel uses for replies that aren't answers (ReviewQa.tsx).
QA_STATUS_LABELS = {
    "insufficient_evidence": "Not covered by these reviews",
    "out_of_scope": "Outside the scope of these reviews",
}

# Longest review excerpt shown under an answer's supporting reviews.
EXCERPT_LENGTH = 200

# Characters that can start Markdown formatting, links, raw HTML, or table cells.
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>#|~])")
# Line starts that would begin a list, or a setext heading underline / thematic break.
_BULLET_START = re.compile(r"^([-+=])")
_ORDERED_START = re.compile(r"^(\d+)([.)])")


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


def md_block(value):
    """Render multi-line user or model text as a Markdown blockquote, line breaks kept.

    Each line is escaped like ``md_text`` and also loses any list or heading-underline
    marker at its start, so an answer containing ``## fake`` or ``- item`` lines reads
    as quoted text and can't add headings, lists, or sections to the export. Blank lines
    separate paragraphs; runs of them collapse to one.
    """
    lines = []
    for raw in str(value).splitlines():
        line = _ORDERED_START.sub(r"\1\\\2", _BULLET_START.sub(r"\\\1", md_text(raw)))
        if line or (lines and lines[-1] != ">"):
            lines.append(f"> {line}" if line else ">")
    while lines and lines[-1] == ">":
        lines.pop()
    # A trailing backslash is a hard line break, so single newlines aren't merged.
    return [
        f"{line}\\" if line != ">" and following != ">" else line
        for line, following in zip(lines, [*lines[1:], ">"], strict=True)
    ] or [">"]


def excerpt(text, limit=EXCERPT_LENGTH):
    """First ``limit`` characters of ``text`` on one line, cut at a word where possible."""
    single_line = " ".join(str(text).split())
    if len(single_line) <= limit:
        return single_line
    cut = single_line[:limit].rsplit(" ", 1)[0] or single_line[:limit]
    return f"{cut.rstrip()}..."


def _evidence_line(entry):
    """The Q&A panel's evidence wording (ReviewQa.tsx ``evidenceLine``)."""
    cited = len(entry["review_ids"])
    considered = entry["reviews_considered"]
    if considered < cited:
        return f"Based on {cited} {'review' if cited == 1 else 'reviews'}."
    noun = "review" if considered == 1 else "reviews"
    verb = "mentions" if cited == 1 else "mention"
    return f"{cited} of {considered} {noun} {verb} this."


def _review_line(review):
    """One supporting review: rating, reviewer and date when known, and an excerpt."""
    rating = review["rating"]
    parts = [f"**{rating:g} star{'' if rating == 1 else 's'}**"]
    if review["reviewer_name"]:
        parts.append(md_text(review["reviewer_name"]))
    if review["review_date"]:
        parts.append(md_text(review["review_date"]))
    return f"- {' - '.join(parts)}: {md_text(excerpt(review['text']))}"


def _qa_entry_lines(number, entry):
    lines = [
        f"### Q{number}: {md_text(entry['question'])}",
        "",
        f"- **Saved:** {format_timestamp(entry['created_at'])}",
    ]
    if entry["status"] in QA_STATUS_LABELS:
        lines.append(f"- **Status:** {QA_STATUS_LABELS[entry['status']]}")
    lines += ["", *md_block(entry["answer"])]
    if entry["status"] == "answered" and entry["review_ids"]:
        lines += ["", _evidence_line(entry)]
    if entry["status"] == "answered" and entry["matching_reviews"]:
        lines += ["", "**Supporting reviews:**", ""]
        lines += [_review_line(review) for review in entry["matching_reviews"]]
    return lines


def _qa_section(history):
    """Saved Q&A, oldest first, as ``list_history`` returns it (S3-006)."""
    lines = ["## Q&A history"]
    if not history:
        return [*lines, "", "No questions and answers have been saved for this analysis."]
    for number, entry in enumerate(history, start=1):
        lines += ["", *_qa_entry_lines(number, entry)]
    return lines


def export_analysis_markdown(engine, *, owner_id, target_id, now=None):
    """Return ``(filename, markdown)`` for an analysis owned by ``owner_id``.

    Raises NotFound for a missing or foreign analysis before anything is rendered.
    """
    with Session(engine) as session:
        target = find_owned_target(session, owner_id=owner_id, target_id=target_id)
        session.expunge(target)
    summary = summarize_reviews(engine, owner_id=owner_id, target_id=target_id)
    history = list_history(engine, owner_id=owner_id, target_id=target_id)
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
        *_qa_section(history),
        "",
    ]
    return export_filename(target.name, "analysis"), "\n".join(lines)
