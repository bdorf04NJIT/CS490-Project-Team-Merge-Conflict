# CSV import preview and column mapping (S3)

## Status

Implemented (feature proposal). Backend: preview endpoint, mapping-aware import, shared alias table.
Frontend: `previewReviewCsv` / `importReviewCsv` client, the preview-and-mapping
`ReviewCsvImport` component, and it mounted in `TargetWorkspace`. Extends the supplied-data
import documented in [review ingestion](review-ingestion-source.md).

## Why

Today importing a review CSV is a blind upload. A signed-in user picks a file and submits
it to `POST /api/targets/{id}/ingestions/import`; the server parses, validates, dedupes,
and persists in one request. The user does not see which columns were detected, cannot map
their own column names onto `review_text` / `rating`, and learns what was skipped only after
the rows are already saved. Exports from tools other than Google Maps, or files whose text
column is named `comment` or `body`, fail the header check (`Include a review_text column.`)
even though the data is usable.

This feature adds a two-step import: **preview then confirm**. The user uploads once, the
server returns the detected columns and a few sample rows without saving anything, the user
confirms or corrects the column mapping, and only then are reviews persisted. It subsumes the
earlier "generic review CSV" idea: mapping lets any column names through without changing the
review identity or dedup model.

Out of scope: raising the 2 MB / 5,000-row limits, background/async import, drag-and-drop,
and multi-file upload. The import stays synchronous, matching the Sprint 1 baseline.

## Requirements

Numbered so tasks and tests can cite them.

### R1 — Preview an uploaded CSV without saving

1. A new endpoint `POST /api/targets/{id}/ingestions/preview` accepts the same multipart
   `file` field as the import endpoint. It returns detected columns and sample rows and
   **persists nothing**: no `Review` rows, no ingestion run.
2. Ownership is verified from the JWT `sub` **before** the uploaded bytes are read, exactly as
   `import_supplied_reviews` does today. An authenticated non-owner gets 404 with no file
   content read and no data leaked.
3. The same byte and row limits apply as the import path (2 MB, 5,000 rows, UTF-8). A file
   that fails the structural checks (not CSV, bad encoding, duplicate/empty headers, ragged
   rows) returns `422 INGESTION_FAILED` with the existing safe `SourceFormatError` messages.
   The preview does **not** require a `review_text` or `rating` column to be present; detecting
   the absence of a usable text/rating column is the mapping step's job (R2, R3).
4. The response reports, for each detected column: its original header, its normalized key,
   and whether the parser auto-matched it to a canonical field (`review_text`, `rating`,
   `reviewer_name`, `review_date`, `source_review_id`, `review_url`, `source_name`). It
   includes up to 5 sample rows (first rows after the header) as raw string values, and the
   total row count.
5. Sample row values are capped per cell (e.g. 300 characters) so a preview cannot return a
   large payload. No cell value is interpreted or normalized in the preview; it is returned
   verbatim (after the per-cell cap) so the user sees their real data.

### R2 — Propose a column mapping

1. The preview response includes a proposed mapping from canonical field to detected column
   key, derived from the existing header aliases (`text`/`review`/`snippet`/`content` →
   `review_text`; `stars`/`review_rating` → `rating`; and the optional-field aliases already
   in `review_normalization.classify_review`).
2. `review_text` and `rating` are required target fields; every other canonical field is
   optional. The response marks which required fields the auto-match could not fill, so the UI
   can ask the user to pick a column for them.
3. A canonical field may map to at most one column, and one column may fill at most one
   canonical field. The server rejects a mapping that violates either (R3.4).

### R3 — Confirm the mapping and import

1. The import endpoint `POST /api/targets/{id}/ingestions/import` gains an optional `mapping`
   form field: a JSON object of `{canonical_field: column_key}`. With no `mapping` field, the
   endpoint behaves exactly as it does today (backward compatible; existing tests and the
   current blind-upload flow keep working).
2. When `mapping` is present, the server applies it to each parsed row before normalization:
   each row is rebuilt so that the mapped columns land under their canonical keys. Columns not
   named in the mapping are dropped. Normalization, per-record validation, skip-reason
   categories, dedup, and run recording are **unchanged** from the current pipeline; mapping
   only renames inputs.
3. Required-field rule: a submitted mapping must name a column for both `review_text` and
   `rating`. A mapping missing either returns `400` with a field-specific message
   (`error.fields` naming `review_text` and/or `rating`), and nothing is saved.
4. A mapping that points two canonical fields at the same column, or names a column key that
   was not in the uploaded file, returns `400` with a safe message and saves nothing.
5. The two requests (preview, then import) are independent and stateless: the preview stores
   no server-side session. The client re-uploads the same file with the confirmed mapping.
   This keeps the import idempotent against the existing dedup rules and avoids holding
   uploaded bytes between requests.

### R4 — Preview and mapping UI in the workspace

1. The existing `ReviewCsvImport` component becomes the import entry point and is **rendered**
   in `TargetWorkspace` under the ingestion controls. (It exists and is tested today but is not
   mounted on the page; this feature wires it in.)
2. Flow: the user chooses a file and selects **Preview import**. The component calls the
   preview endpoint and shows a table of detected columns with the proposed canonical field for
   each, plus the sample rows. Required fields the parser could not fill are flagged.
3. For each canonical field the user can choose which detected column fills it, from a
   dropdown of the file's columns (plus "not mapped" for optional fields). `review_text` and
   `rating` must be set before the confirm button enables. The UI enforces the one-to-one rule
   from R2.3 and shows a clear message if the user tries to reuse a column.
4. **Import reviews** submits the original file plus the confirmed `mapping`. Success, partial,
   and failure states reuse the existing counts-and-skip-reasons messaging
   (`skippedSentence`, amber for partial, green for success) and follow
   [UI/UX context](ui-ux-context.md): `role="status"`/`role="alert"`, 44px hit areas,
   sentence-case labels, focus and busy handling, no invented progress.
5. The workspace reloads persisted ingestion status after any answered attempt, as it does
   for SerpApi ingestion, so a failed import is still reflected from the stored run.

### R5 — Guardrails unchanged

1. The backend still never fabricates records and still presents imports as explicit
   user-supplied data, never as data the app fetched. Mapping does not change this framing.
2. No raw parser diagnostics are exposed; preview and mapping errors use the existing safe
   messages. No secrets, provider URLs, tokens, or stack traces appear in responses or logs.
3. Review identity and dedup (`source_review_id` or fingerprint) are computed from the
   normalized fields after mapping, so the identity model in
   [review ingestion](review-ingestion-source.md) is unchanged.

## Design

### Layering

Follows the repo rule: routes call services, services call adapters and models
([coding standards](coding-standards.md) §1).

- **Adapter** (`backend/app/adapters/review_source_csv.py`). Split the current single
  responsibility of `parse_review_csv` so parsing and canonical-field detection are reusable
  by both preview and import:
  - Keep `parse_review_csv(data) -> RawReviewBatch` for the structural parse (bytes → rows +
    normalized keys). Relax it so the required-column check (`review_text`, `rating`) moves out
    of the structural parse, because preview must accept files that need manual mapping. The
    import path enforces required fields through the mapping rule (R3.3), not the parser.
  - Add `detect_columns(batch) -> list[DetectedColumn]` and `propose_mapping(columns) ->
    dict[str, str]`, built from the same alias lists already used in
    `review_normalization.classify_review`. Keep the alias lists in one place and import them,
    rather than duplicating them, so detection and normalization never drift.
  - Add `apply_mapping(rows, mapping) -> list[dict]` that renames columns to canonical keys and
    drops unmapped columns. Pure function, no I/O.
- **Service** (`backend/app/services/ingestion.py`).
  - Add `preview_supplied_reviews(engine, *, owner_id, target_id, upload)`: verify ownership
    first (reuse `_ensure_owner`), read bounded bytes, parse, detect columns, propose mapping,
    build sample rows, return a plain dict. Persists nothing.
  - Extend `import_supplied_reviews(..., mapping=None)`: when `mapping` is given, validate it
    (R3.3, R3.4), call `apply_mapping` before handing the batch to the existing
    `_complete_batch`. The rest of the pipeline (`normalize_reviews`, `persist_reviews`,
    failure recording) is untouched.
- **Route** (`backend/app/routes.py`).
  - Add `POST /targets/<target_id>/ingestions/preview` calling `preview_supplied_reviews`,
    returning `200` with the preview body.
  - Extend `post_ingestion_import` to read the optional `mapping` form field, parse it as JSON
    (reject invalid JSON with `400` via `ValidationError`), and pass it to the service.

### Preview response shape

```jsonc
{
  "total_count": 128,
  "columns": [
    { "header": "Review", "key": "review", "matched_field": "review_text" },
    { "header": "Stars",  "key": "stars",  "matched_field": "rating" },
    { "header": "Who",    "key": "who",     "matched_field": null }
  ],
  "proposed_mapping": { "review_text": "review", "rating": "stars" },
  "missing_required": [],            // e.g. ["rating"] when no column auto-matched
  "sample_rows": [                    // up to 5 rows, raw strings, per-cell capped
    { "review": "Great coffee", "stars": "5", "who": "Alice" }
  ]
}
```

Error shape stays `{"error": {"code","message","fields"}}` ([coding standards](coding-standards.md) §5).

### Why re-upload instead of a server-side draft

Holding the parsed file between preview and import would need either server state (a draft
table or cache) or a larger in-memory lifetime for untrusted bytes. Re-uploading with the
confirmed mapping keeps both requests stateless and the import idempotent under the existing
dedup rules, at the cost of parsing the file twice. For a 2 MB / 5,000-row ceiling that cost
is small, and it avoids a new storage surface for unvalidated uploads.

### Backward compatibility

- Import without `mapping` is unchanged, so `test_review_source_import.py`,
  `test_ingestion_end_to_end.py`, and the current UI keep passing.
- Moving the required-column check out of `parse_review_csv` changes one behavior: the two
  existing `SourceFormatError` cases for a missing `review_text` / `rating` column. Preserve
  the user-facing outcome by enforcing required fields at import time (R3.3) and in the
  no-mapping path (parse still infers the default mapping via `propose_mapping`; if it can't
  fill `review_text` or `rating`, import fails `422` with the same intent as before). Update
  `test_review_source_import.py`'s `test_invalid_csv_rejected` case `b"rating\n4\n"` to assert
  the import-level failure rather than a parser-level one. Confirm this with the team, since it
  shifts where the error is raised even though the user-facing result is equivalent.

## Tasks

All implemented under S4-001. Each lists the files and the happy-path + negative tests
required by [coding standards](coding-standards.md) §8.

- [x] **T1 — Adapter: split parse, add detect/propose/apply.**
  - `adapters/review_source_csv.py`: `parse_review_csv` no longer enforces required columns;
    added `DetectedColumn`, `detect_columns`, `propose_mapping`, `apply_mapping`; alias table
    `CANONICAL_FIELD_ALIASES` moved to `review_normalization` and shared.
  - Tests in `tests/test_review_source_import.py`.
- [x] **T2 — Service: preview.** `services/ingestion.py` `preview_supplied_reviews`;
  ownership-before-bytes; sample-row and per-cell caps; persists nothing.
  Tests in `tests/test_review_preview.py`.
- [x] **T3 — Service: mapping on import.** `import_supplied_reviews(..., mapping=...)`;
  required and one-to-one validation via `_validated_mapping`; `apply_mapping` before
  normalization. Tests in `tests/test_review_import_mapping.py`.
- [x] **T4 — Routes.** Added the preview route; import reads an optional `mapping` form field;
  invalid JSON → `400`. Tests across the preview/mapping files.
- [x] **T5 — Cross-user authorization.** `tests/test_cross_user_authorization.py`: non-owner
  preview and mapped import return 404 and record nothing.
- [x] **T6 — Frontend API client.** `frontend/src/api/reviewImport.ts` with
  `previewReviewCsv` / `importReviewCsv`; tests in `reviewImport.test.ts`.
- [x] **T7 — Frontend component.** `components/ReviewCsvImport.tsx` rewritten as preview →
  map → import; tests in `ReviewCsvImport.test.tsx`.
- [x] **T8 — Wire into the workspace.** `pages/TargetWorkspace.tsx` mounts `ReviewCsvImport`
  under the ingestion controls, `onFinished` bumps `attempt`. Test in `TargetWorkspace.test.tsx`.
- [x] **T9 — Docs.** This file and [review ingestion](review-ingestion-source.md) updated.

## Acceptance test order

1. Sign in as User A; create a Google Maps target.
2. Upload a CSV whose columns are `Review,Stars,Who`. Select **Preview import**; confirm the
   preview shows three columns, auto-matches `Review→review_text` and `Stars→rating`, leaves
   `Who` unmapped, and shows sample rows. Nothing is saved yet (review count unchanged).
3. Map `Who→reviewer_name`, confirm, and **Import reviews**. Confirm a `succeeded`/`partial`
   run with correct imported/skipped counts and that reviewer names are stored.
4. Upload a CSV with no rating-like column. Confirm preview flags `rating` as missing and the
   confirm button stays disabled until the user maps a column; a forced import without it
   returns `422` and saves nothing.
5. As User B, call preview and mapped import on User A's target by id; both return 404 with no
   data leaked and no run recorded.
6. Import an old-style CSV (`review_text,rating`) with **no** mapping; confirm it still works
   unchanged.
7. Run backend Ruff + pytest and frontend ESLint/Vitest/build; ensure the coverage gate passes
   on changed code.

## Security / deployment

- Ownership is checked from the verified JWT before any upload bytes are read, on both preview
  and import ([data and security guardrails](data-and-security-guardrails.md)).
- No new persistent storage, no schema change, so `flask --app app init-db` does not need to be
  re-run.
- Preview and import stay synchronous and keep the 2 MB / 5,000-row / 3 MB request limits.
- Fixture CSVs in tests are synthetic test fixtures, not demo evidence.
