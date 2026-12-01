"""Source-specific parsing for *supplied* Google Maps review CSV exports.

The file is user-supplied evidence, not a claim that we fetched it from Google.
Normalization and persistence happen in their own application layers.
"""

import csv
import io
import re
from dataclasses import dataclass

from ..services.review_normalization import CANONICAL_FIELD_ALIASES

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_CSV_ROWS = 5000


class SourceFormatError(ValueError):
    """An uploaded document cannot be interpreted as a review CSV."""


@dataclass(frozen=True)
class RawReviewBatch:
    rows: list[dict]
    source_kind: str
    # Original CSV headers in order, so a preview can show the user's own column names.
    headers: tuple[str, ...] = ()


@dataclass(frozen=True)
class DetectedColumn:
    """A column found in a supplied CSV and the canonical field it auto-matched, if any."""

    header: str
    key: str
    matched_field: str | None


def _column_name(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower().strip()).strip("_")


def parse_review_csv(data: bytes) -> RawReviewBatch:
    """Parse a bounded UTF-8 CSV into rows keyed by normalized headers.

    This is the structural parse only. It does not require any particular column:
    detecting usable text and rating columns is the mapping step's job (S4-001), so a
    file awaiting column mapping still parses here. Per-record validation stays in the
    normalization layer.
    """
    if not data or len(data) > MAX_CSV_BYTES:
        raise SourceFormatError("Select a nonempty UTF-8 CSV smaller than 2 MB.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise SourceFormatError("The CSV must use UTF-8 encoding.") from None
    if "\x00" in text:
        raise SourceFormatError("The supplied file is not a valid CSV.")
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
        if not reader.fieldnames or any(not isinstance(x, str) for x in reader.fieldnames):
            raise SourceFormatError("The CSV needs column headers.")
        keys = [_column_name(x) for x in reader.fieldnames]
        if len(keys) != len(set(keys)) or not all(keys):
            raise SourceFormatError("The CSV contains duplicate or empty column names.")
        rows = []
        for row in reader:
            if len(rows) >= MAX_CSV_ROWS:
                raise SourceFormatError("Import at most 5,000 review rows at a time.")
            if None in row:
                raise SourceFormatError("The CSV includes a row with more values than columns.")
            rows.append({keys[i]: row.get(header) for i, header in enumerate(reader.fieldnames)})
    except csv.Error:
        raise SourceFormatError("The CSV contains malformed quoting or rows.") from None
    return RawReviewBatch(
        rows=rows, source_kind="google_maps_csv", headers=tuple(reader.fieldnames)
    )


def _match_field(key: str) -> str | None:
    """The canonical field whose aliases include this normalized column key, if any."""
    for field, aliases in CANONICAL_FIELD_ALIASES.items():
        if key in aliases:
            return field
    return None


def detect_columns(batch: RawReviewBatch) -> list[DetectedColumn]:
    """Describe each column in order: original header, normalized key, auto-matched field."""
    columns = []
    for header in batch.headers:
        key = _column_name(header)
        columns.append(DetectedColumn(header=header, key=key, matched_field=_match_field(key)))
    return columns


def propose_mapping(columns: list[DetectedColumn]) -> dict[str, str]:
    """Propose {canonical_field: column_key}, first matching column wins per field."""
    mapping: dict[str, str] = {}
    for column in columns:
        if column.matched_field and column.matched_field not in mapping:
            mapping[column.matched_field] = column.key
    return mapping


def apply_mapping(rows: list[dict], mapping: dict[str, str]) -> list[dict]:
    """Rename mapped columns to canonical keys and drop columns not named in the mapping."""
    rebuilt = []
    for row in rows:
        rebuilt.append({field: row.get(key) for field, key in mapping.items() if key in row})
    return rebuilt
