"""Review-source orchestration, validation, normalization, and run reporting."""

import logging
from dataclasses import asdict

from sqlalchemy.orm import Session

from ..adapters.review_source_csv import (
    MAX_CSV_BYTES,
    RawReviewBatch,
    SourceFormatError,
    apply_mapping,
    detect_columns,
    parse_review_csv,
    propose_mapping,
)
from ..adapters.serpapi_source import SerpApiGoogleMapsSource
from ..adapters.short_maps_links import ShortMapsLinkError, resolve_short_maps_link
from ..errors import AppError, IngestionFailed, IngestionUnavailable, ValidationError
from .review_normalization import REQUIRED_FIELDS, normalize_reviews
from .review_storage import count_reviews, persist_reviews, record_failed_run
from .targets import KIND_IMPORTED, find_owned_target, kind_of, source_url_error

logger = logging.getLogger(__name__)

SOURCE_MESSAGE = "This target needs a valid Google Maps URL before reviews can be ingested."
# S3-012: safe, user-facing messages for failures nobody anticipated. The real cause is
# logged; provider details and stack traces never reach the user or the database.
FETCH_FAILED_MESSAGE = (
    "Reviews couldn't be fetched from the source right now. Please try again later."
)
PROCESS_FAILED_MESSAGE = "The source returned review data that couldn't be processed."
SAVE_FAILED_MESSAGE = "The fetched reviews couldn't be saved. Please try again."

# S4-001: preview limits. A preview never persists, so these only bound the response size.
PREVIEW_SAMPLE_ROWS = 5
PREVIEW_CELL_CHARS = 300


def _record_failure(engine, **run):
    """Record a failed ingestion attempt without letting the bookkeeping hide the failure.

    S3-012: a failed refresh is recorded as its own run and never touches saved reviews.
    If recording it fails too (for example, the database is unreachable), log that and
    let the caller raise the original, meaningful error instead.
    """
    try:
        record_failed_run(engine, **run)
    except Exception:
        logger.exception("Could not record failed ingestion for target %s", run.get("target_id"))


def _ensure_owner(engine, owner_id, target_id):
    with Session(engine) as session:
        target = find_owned_target(session, owner_id=owner_id, target_id=target_id)
        return target.source_url


def _owned_target_platform(engine, owner_id, target_id):
    with Session(engine) as session:
        target = find_owned_target(session, owner_id=owner_id, target_id=target_id)
        return target.platform


def _complete_batch(engine, *, owner_id, target_id, batch):
    failed = {"owner_id": owner_id, "target_id": target_id, "source_kind": batch.source_kind}
    try:
        normalized = normalize_reviews(batch.rows)
        reviews = [asdict(review) for review in normalized.reviews]
    except Exception:
        logger.exception("Could not normalize reviews for target %s", target_id)
        _record_failure(engine, **failed, message=PROCESS_FAILED_MESSAGE)
        raise IngestionFailed(PROCESS_FAILED_MESSAGE) from None
    if not reviews:
        # S3-012: an empty result never replaces or clears the existing dataset.
        message = "No usable written reviews with ratings from 1 to 5 were found."
        _record_failure(
            engine,
            **failed,
            message=message,
            total_count=normalized.total_count,
            skipped_count=normalized.skipped_count,
            skip_reasons=normalized.skip_reasons,
        )
        raise IngestionFailed(message)
    try:
        # One transaction: either the whole run and its new reviews are saved, or nothing
        # is, so a failure part-way through can never leave a partial accidental result.
        return persist_reviews(
            engine,
            **failed,
            reviews=reviews,
            skipped_count=normalized.skipped_count,
            skip_reasons=normalized.skip_reasons,
        )
    except AppError:
        raise
    except Exception:
        logger.exception("Could not save reviews for target %s", target_id)
        _record_failure(
            engine,
            **failed,
            message=SAVE_FAILED_MESSAGE,
            total_count=normalized.total_count,
            skipped_count=normalized.skipped_count,
            skip_reasons=normalized.skip_reasons,
        )
        raise IngestionUnavailable(SAVE_FAILED_MESSAGE) from None


def start_ingestion(engine, review_source, *, owner_id, target_id, payload):
    """Preserve S1-019's owned empty-body request and source adapter contract.

    The legacy fake adapter returns None; that preserves its existing S1-019
    acceptance test. Real adapters return a RawReviewBatch and persist it here.
    """
    source_url = _ensure_owner(engine, owner_id, target_id)
    if kind_of(_owned_target_platform(engine, owner_id, target_id)) == KIND_IMPORTED:
        raise ValidationError(
            "This analysis takes reviews only from CSV import, so there is nothing to ingest."
        )
    if payload not in (None, {}):
        raise ValidationError(
            "Ingestion uses the target's saved source. Send an empty request body."
        )
    if source_url_error((source_url or "").strip()):
        raise ValidationError(SOURCE_MESSAGE, fields={"source_url": SOURCE_MESSAGE})

    logger.info("Starting ingestion for target %s", target_id)
    try:
        # Only the real SerpAPI source needs a stable place identifier.
        # Fake/test and unconfigured sources preserve their existing contract.
        if isinstance(review_source, SerpApiGoogleMapsSource):
            try:
                source_url = resolve_short_maps_link(source_url)
            except ShortMapsLinkError as exc:
                raise ValidationError(str(exc)) from None
        batch = review_source.submit(target_id=target_id, source_url=source_url)
    except (IngestionUnavailable, ValidationError) as exc:
        # Store a safe, user-facing error; provider keys and stack traces never enter DB.
        _record_failure(
            engine,
            owner_id=owner_id,
            target_id=target_id,
            source_kind="serpapi_google_maps",
            message=str(exc),
        )
        raise
    except AppError:
        raise
    except Exception:
        # S3-012: an unexpected provider failure is still a recorded, user-facing failure
        # rather than a bare 500, and it leaves the existing dataset untouched.
        logger.exception("Review source failed for target %s", target_id)
        _record_failure(
            engine,
            owner_id=owner_id,
            target_id=target_id,
            source_kind="serpapi_google_maps",
            message=FETCH_FAILED_MESSAGE,
        )
        raise IngestionUnavailable(FETCH_FAILED_MESSAGE) from None
    if batch is None:
        return {"target_id": target_id, "status": "accepted"}
    run = _complete_batch(engine, owner_id=owner_id, target_id=target_id, batch=batch)
    return {
        "target_id": target_id,
        "status": "accepted",
        "run_status": run["status"],
        "imported_count": run["imported_count"],
        "skipped_count": run["skipped_count"],
        "skip_reasons": run["skip_reasons"],
        # S3-009: a refresh merges into the existing dataset, so report what was already
        # there and how big the current dataset is now.
        "already_saved_count": run["already_saved_count"],
        # S3-010: saved reviews whose source values changed and were updated in place.
        "updated_count": run.get("updated_count", 0),
        "review_count": count_reviews(engine, owner_id=owner_id, target_id=target_id),
    }


def _read_upload(engine, *, owner_id, target_id, upload):
    """Ownership-before-bytes, then bounded read and structural parse.

    Returns the parsed RawReviewBatch. A structural failure records a failed run and
    raises IngestionFailed, matching the import contract. The caller decides what to do
    with the batch (persist, or just describe it for a preview).
    """
    _ensure_owner(engine, owner_id, target_id)
    upload = upload() if callable(upload) else upload
    if upload is None or not upload.filename:
        raise ValidationError("Select a real Google Maps review CSV to import.")
    try:
        data = upload.stream.read(MAX_CSV_BYTES + 1)
        return parse_review_csv(data)
    except (SourceFormatError, OSError) as exc:
        message = str(exc) if isinstance(exc, SourceFormatError) else "The CSV could not be read."
        _record_failure(
            engine,
            owner_id=owner_id,
            target_id=target_id,
            source_kind="supplied_csv",
            message=message,
        )
        raise IngestionFailed(message) from None


def preview_supplied_reviews(engine, *, owner_id, target_id, upload):
    """S4-001: describe an uploaded CSV without saving anything.

    Ownership is verified before the upload is read. The response names the detected
    columns, the auto-proposed mapping, which required fields still need a column, and a
    few verbatim sample rows (per-cell capped). No Review or IngestionRun is written, so a
    preview can never fail a run or change the dataset.
    """
    # A preview parses but never persists, so a malformed file is reported to the user
    # without recording a failed run.
    _ensure_owner(engine, owner_id, target_id)
    upload = upload() if callable(upload) else upload
    if upload is None or not upload.filename:
        raise ValidationError("Select a real Google Maps review CSV to preview.")
    try:
        data = upload.stream.read(MAX_CSV_BYTES + 1)
        batch = parse_review_csv(data)
    except (SourceFormatError, OSError) as exc:
        message = str(exc) if isinstance(exc, SourceFormatError) else "The CSV could not be read."
        raise IngestionFailed(message) from None
    columns = detect_columns(batch)
    proposed = propose_mapping(columns)
    missing_required = [field for field in REQUIRED_FIELDS if field not in proposed]
    sample_rows = [
        {key: _preview_cell(value) for key, value in row.items()}
        for row in batch.rows[:PREVIEW_SAMPLE_ROWS]
    ]
    return {
        "total_count": len(batch.rows),
        "columns": [
            {"header": c.header, "key": c.key, "matched_field": c.matched_field} for c in columns
        ],
        "proposed_mapping": proposed,
        "missing_required": missing_required,
        "sample_rows": sample_rows,
    }


def _preview_cell(value):
    if value is None:
        return ""
    return str(value)[:PREVIEW_CELL_CHARS]


def import_supplied_reviews(engine, *, owner_id, target_id, upload, mapping=None):
    """Authenticating and owning the target must precede reading uploaded bytes.

    With no mapping (the original blind-upload path), rows keep their parsed column keys
    and normalization reads them through its aliases. With a mapping (S4-001), the named
    columns are renamed to canonical keys before normalization; the mapping must name a
    column for every required field and may not reuse a column.
    """
    batch = _read_upload(engine, owner_id=owner_id, target_id=target_id, upload=upload)
    if mapping is not None:
        mapping = _validated_mapping(mapping, batch)
        batch = RawReviewBatch(
            rows=apply_mapping(batch.rows, mapping),
            source_kind=batch.source_kind,
            headers=batch.headers,
        )
    return _complete_batch(engine, owner_id=owner_id, target_id=target_id, batch=batch)


def _validated_mapping(mapping, batch):
    """Validate a submitted {canonical_field: column_key} mapping (S4-001).

    Rules: it must be an object, name a column for every required field, only reference
    columns present in the file, and never point two fields at the same column.
    """
    if not isinstance(mapping, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()
    ):
        raise ValidationError("The column mapping is not valid.")
    known = {column.key for column in detect_columns(batch)}
    if any(col not in known for col in mapping.values()):
        raise ValidationError("The column mapping names a column that is not in the file.")
    if len(set(mapping.values())) != len(mapping.values()):
        raise ValidationError("Each CSV column can fill only one review field.")
    missing = {
        field: f"Choose a column for {field.replace('_', ' ')}."
        for field in REQUIRED_FIELDS
        if field not in mapping
    }
    if missing:
        raise ValidationError("Map a column to every required field.", fields=missing)
    return mapping
