# ReviewLens Sprint 1 — Google Maps review acquisition

The application supports two kinds of analysis (S4-002): a **Google Maps** analysis, which
has a place URL and two acquisition methods below, and an **imported** analysis, which has no
URL and takes reviews only from supplied CSV uploads. See
[imported analyses](imported-analysis-kind.md). The two acquisition methods for getting
reviews into any analysis:

1. **Live retrieval:** For full Google Maps place links containing a `data_id` or a `place_id`, configure the backend-only `SERPAPI_API_KEY` in `backend/.env`. The existing **Start ingestion** button makes a bodyless `POST /api/targets/{id}/ingestions`. The Flask service checks ownership and the saved URL before calling SerpApi's structured Google Maps Reviews API. Shortened `maps.app.goo.gl` links are not automatically resolved: use a full place link.
2. **Supplied data:** A signed-in user may import an authentic CSV export of Google Maps reviews. As of **S4-001** this is a two-step flow: first **preview** the file with the `POST /api/targets/{id}/ingestions/preview` multipart endpoint (`file` field), which returns the detected columns, an auto-proposed column mapping, which required fields still need a column, and up to 5 verbatim sample rows **without saving anything**. Then **import** with `POST /api/targets/{id}/ingestions/import` (multipart `file`, plus an optional JSON `mapping` form field of `{canonical_field: column_key}`). The import remains an explicit *user-supplied import* and must never be represented as data independently fetched by the app. Canonical fields are `review_text` and `rating` (required) plus optional `reviewer_name`, `review_date`, `source_review_id`, `review_url`, `source_name`. The parser auto-matches common header aliases (`text`/`review`/`snippet`/`content` for text; `stars`/`review_rating` for rating), so a straightforward Google Maps export imports with the proposed mapping unchanged. A mapping lets a user import a CSV whose columns have different names by pointing each required field at the right column; two fields may not share one column, and both required fields must be mapped or the import is rejected `400` with per-field messages. Importing with no `mapping` keeps the original blind-upload behavior. The two requests are stateless: the client re-uploads the same file with the confirmed mapping, so no unvalidated upload is held server-side. The preview and mapping only rename inputs; normalization, per-record validation, skip-reason categories, dedup, and run recording are unchanged. See [CSV import preview and mapping](csv-import-preview-mapping.md).

The backend does not fabricate records. Each successful Review contains written text and a 1–5 rating. Invalid individual records are skipped; an import that contains some valid and some invalid records is marked `partial`. A completely unusable file is `failed`. Counts and latest run state come from persisted database records, not Gemini or hardcoded values. Prior valid reviews are not erased if another ingestion fails.

### Skipped and rejected records (S2-007)

Each skipped record is assigned exactly one user-facing reason category. Raw parser diagnostics are never exposed:

| Category | Meaning |
| --- | --- |
| `missing_text` | No written review text (blank or absent). |
| `text_too_long` | Review text longer than 20,000 characters. |
| `invalid_rating` | Rating missing, non-numeric, or outside 1–5. |
| `malformed_record` | The source record is not a usable object/row. |

Per-category counts are stored in `ingestion_run_skip_reasons` and returned on every run as `skip_reasons`, e.g. `{"missing_text": 2, "invalid_rating": 1}`. They always sum to `skipped_count`. A run where every record was rejected is `failed`, but it still keeps its `total_count`, `skipped_count`, and `skip_reasons`. The workspace shows the breakdown and states that skipped records are not included in the review dataset. Skipped records are never persisted, so they are never counted by the summary or used by Q&A.

### Failed refreshes keep the last known-good dataset (S3-012)

The current review dataset is every review saved by an earlier successful run. A refresh only adds to it and never deletes or replaces reviews, so a failed refresh cannot change it. The rules for each kind of failure:

- **Provider unavailable or unexpected provider error.** No reviews are fetched. A `failed` run is recorded with a safe message, and the user gets `503 INGESTION_UNAVAILABLE`. Unexpected exceptions are logged on the server. They do not reach the user or the stored run, and they never surface as a bare 500.
- **Empty or entirely unusable result.** Nothing is saved. A `failed` run is recorded with its counts and skip reasons, and the user gets `422 INGESTION_FAILED`.
- **Database error while saving.** `persist_reviews` writes the run and its new reviews in a single transaction, so the whole attempt rolls back and no partial result remains. Afterwards a separate `failed` run is recorded, and the user gets `503`.
- **Recording the failed run also fails** (for example, the database is unreachable). That failure is logged, and the user still gets the original, meaningful error.

The workspace marks the last ingestion as failed and adds a note: "Your previously saved N reviews are unchanged and still current." The summary, review list and Q&A keep using the preserved dataset, and the next successful refresh builds on it. Automated coverage is in `backend/tests/test_refresh_failure.py`.
### Duplicate reviews during re-ingestion (S3-011)

Refreshing an analysis merges newly fetched reviews into the target's existing dataset and never stores a second `Review` record for a source review the target already holds. That applies to reviews already saved by an earlier run, to a review repeated inside one batch, and to a review returned across many refresh batches. Every received review that is not stored is counted as `already_saved_count` on the run. It is not reported as a skipped record.

Review identity is decided in this order:

1. **Stable source identifier (preferred).** If the source supplies `source_review_id` (SerpApi `review_id`, or the CSV `source_review_id` column), two reviews of the same target that have the same id are the same review. When both reviews carry ids, only the id is compared, so editing the text or rating on the source never creates a second record. Distinct ids are never merged.
2. **Normalized fingerprint (fallback).** If a review has no source id, its identity is a SHA-256 hash of `source_name`, `reviewer_name`, `review_date`, `rating`, and `text`. Before hashing, every text field has its leading and trailing whitespace trimmed, internal whitespace collapsed to one space, and its case folded. The rating is formatted canonically, so `5` and `5.0` are equal. These fields are ones a source repeats unchanged on every fetch. Volatile data such as like counts and owner responses is excluded. The implementation is `review_fingerprint` in `backend/app/services/review_normalization.py`.
3. **Across strategies.** The fingerprint also links a review saved without an id to the same review returned later with an id, and the reverse.

Known limitation: if a review has no source id and its reviewer later edits its text, rating, or date, the edited review has a new fingerprint and is stored as a new review. Prefer sources that provide stable ids.

### The current dataset after a refresh (S3-010)

After a successful refresh, the current dataset is the deduplicated union of the reviews already saved and the reviews just fetched. It is what the summary, review browsing, Q&A, and export all read. When a fetched review matches a saved review under the identity rules above, the saved row is updated in place with the source's changed values (`text`, `rating`, `reviewer_name`, `review_date`, `review_url`, `source_name`). That is how an edited review with a stable id shows its new text and rating. A value the source no longer sends is kept as saved, so a sparser response never erases metadata. The review's identity (its id, target, the run that first collected it, and `source_review_id`) never changes. Saved reviews that a partial or throttled response leaves out stay in the current dataset.

Each refresh returns `updated_count` and records it in the run's `message`. It is not a stored column, because `init-db` cannot add columns to existing tables. The summary returns `successful_run_count`, and the workspace states that the current dataset is every unique review collected across that many successful ingestions. Automated coverage is in `backend/tests/test_refresh_current_dataset.py`.

Identity is scoped to one analysis target. The same review in two different targets is stored once in each target. While it checks for duplicates and inserts reviews, `persist_reviews` locks the target row (`SELECT ... FOR UPDATE`) in the same transaction. Two simultaneous refreshes of one target therefore run one after the other and cannot both insert the same review. No schema change is needed, so `init-db` does not have to be re-run. Automated coverage is in `backend/tests/test_review_deduplication.py`.

## Security / deployment

- Only the verified Supabase JWT `sub` determines the owner. The backend checks ownership before external fetch or reading CSV contents. Authenticated non-owners receive 404, not target data.
- Only Flask sends the SerpApi key. Never use `VITE_SERPAPI_API_KEY` or put it in a browser payload.
- Do not log provider URLs (they contain `api_key`) or exception bodies from the provider. Provider errors are converted to safe user-facing messages.
- CSV file limit: 2 MB and 5,000 rows. API request maximum: 3 MB. Ingestion occurs synchronously for this Sprint 1 baseline.
- Repeat ingestions (refreshes) are deduplicated; see *Duplicate reviews during re-ingestion (S3-011)* above.
- `flask --app app init-db` creates missing tables. It is **not** a production migration mechanism; do not use it to revise existing tables.
- After pulling S2-007, re-run `flask --app app init-db` once against each existing database. It adds the new `ingestion_run_skip_reasons` table (with RLS enabled); without that table, reading ingestion runs fails.
- S3-006 adds the `qa_entries` table (saved Q&A history). Run `flask --app app init-db` once against the shared Supabase database **before this merges**; it creates `qa_entries` and enables RLS on it. Without the table, asking a question fails when the answer is saved.
- Example fixture files in automated tests are synthetic **test fixtures**, not actual customer review evidence for a demo. Use genuine supplied reviews for the demo.

## Acceptance test order

1. Register or log in with User A. Either create an **imported** analysis (name only) and use
   the CSV import control, or create a **Google Maps** analysis with a full place URL.
2. Import a CSV of reviews using the CSV import control, or (for a Google Maps analysis) add
   the private SerpApi key and use a full Google Maps place URL.
3. Confirm an ingestion run reports `succeeded` or `partial`; reload the workspace and confirm it retains the result.
4. Query `/api/targets/{id}/reviews` as User A and confirm stored text and ratings.
5. Log in as User B. Attempt to read or ingest User A's target directly by ID; both must return 404 with no data leaked.
6. Upload a malformed CSV as User A; confirm failed run state and unchanged valid reviews.
7. Run backend Ruff and pytest, frontend ESLint/Vitest/build, and ensure required PR checks are green before merge.

Official external API contract: https://serpapi.com/google-maps-reviews-api .
