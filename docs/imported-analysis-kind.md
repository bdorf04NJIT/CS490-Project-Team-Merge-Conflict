# Imported analyses: a review source that is not Google Maps (S4-002)

## Status

Implemented (S4-002), **no migration**. An analysis `kind` is derived from the existing
`platform` column (`imported` vs `google_maps`); an imported analysis stores a sentinel
`source_url` that the API blanks to null. No schema change, so `init-db` need not be re-run
and the shared Supabase table is untouched. Builds on
[CSV import preview and mapping](csv-import-preview-mapping.md) and
[review ingestion](review-ingestion-source.md).

## Why

An analysis today is always a Google Maps place: creating one requires a valid Google Maps
URL, and the supplied-CSV import is framed as "genuine Google Maps exports." But a CSV of
reviews can come from anywhere, and requiring a Maps URL blocks the common case of "I just
have a spreadsheet of reviews." This introduces a second, explicit analysis **kind** so a
user can create an import-only analysis with no URL, and separates the CSV import from
Google Maps.

Out of scope: mixing kinds (an imported analysis never also pulls live reviews), raising the
CSV limits, async import, and any non-CSV import format.

## Requirements

### R1 — Two analysis kinds

1. An `AnalysisTarget` has a derived `kind` with two values: `google_maps` (live retrieval via
   SerpApi, as today) and `imported` (reviews come only from supplied CSV uploads). The kind
   is carried by the existing `platform` column (`imported` vs `google_maps`); no new column
   is added.
2. A `google_maps` analysis requires a valid Google Maps `source_url`, exactly as today.
3. An `imported` analysis has no live source URL. Because `source_url` stays `NOT NULL`, it
   stores a sentinel; the API exposes `source_url` as `null`. It requires only a name.
4. Kinds are mutually exclusive and fixed at creation. Neither `kind` nor `platform` is
   client-editable after creation (not in the update allowlist), like `owner_id`.
5. Existing rows keep `platform='google_maps'`, so they are all `google_maps` and nothing
   about current analyses changes. No backfill or migration is required.

### R2 — Creating each kind

1. `POST /api/targets` accepts an optional `kind` in the body, defaulting to `google_maps`
   when absent (backward compatible with the current contract and its tests).
2. `kind="google_maps"`: body is `{name, platform, source_url, kind?}`, validated as today.
3. `kind="imported"`: body is `{name, kind}` with **no** `source_url`. Sending a `source_url`
   with `kind="imported"` is a `400` validation error (an imported analysis has no live
   source). `platform` is optional here and, if sent, must be `google_maps` or is ignored in
   favor of a neutral stored value (see R4).
4. Validation stays field-specific: a missing name returns `400` with `error.fields.name`; a
   bad or missing URL for a `google_maps` analysis returns `error.fields.source_url`. An
   unknown `kind` returns `error.fields.kind`.

### R3 — Live ingestion only for google_maps

1. `POST /api/targets/{id}/ingestions` (SerpApi live retrieval / refresh) applies only to a
   `google_maps` analysis. Called on an `imported` analysis it returns `400` with a message
   that this analysis takes reviews only from CSV import.
2. CSV **preview** and **import** (`/ingestions/preview`, `/ingestions/import`) work on an
   analysis of **either** kind. An imported analysis is the primary case; a google_maps
   analysis may still accept a supplied CSV, as it does today.

### R4 — Source wording, not Google Maps

1. The CSV `source_kind` recorded on a run changes from `google_maps_csv` to `supplied_csv`.
   This is an internal run label; it is not shown to the user as a provider claim.
2. An `imported` analysis reports its source as "Imported reviews" (no URL), not a Google
   Maps platform. A `google_maps` analysis is unchanged ("Google Maps", with its URL).
3. The CSV parser keeps its column-alias auto-matching (the Google-Maps-style aliases are
   harmless and help real exports), but the parser and the UI drop the "genuine Google Maps
   export" framing. The import control reads "Import reviews from a CSV."
4. The backend still never fabricates records and still presents an import as explicit
   user-supplied data.

### R5 — Homepage creation flow

1. The create form on `/` lets the user choose the kind before entering details:
   - **Google Maps**: name + Google Maps URL (today's form).
   - **Import reviews from a CSV**: name only; the URL field is hidden and not required.
2. After creating an `imported` analysis, the user opens its workspace and uploads a CSV with
   the existing preview-and-map control (S4-001). Creation does not upload a file; the import
   happens in the workspace, as it does now.
3. The success panel and the target list show the kind and the right source line ("Imported
   reviews" vs the Maps URL). Follows [UI/UX context](ui-ux-context.md) for labels, required
   markers, validation, and focus.

### R6 — Workspace per kind

1. A `google_maps` workspace shows "Start ingestion" / "Refresh reviews" and the CSV import
   control, as today.
2. An `imported` workspace hides the SerpApi ingestion controls entirely and shows only the
   CSV import control, with copy that this analysis's reviews come from CSV uploads. The
   summary, review list, and Q&A behave the same once reviews exist.

## Design

### Data model (no migration)

Avoiding a schema change on the shared Supabase table: the analysis kind is carried by the
existing columns rather than a new `kind` column.

- **Kind signal.** A target's kind is derived from `platform`: `platform == 'imported'` means
  an imported analysis, anything else is `google_maps`. `kind_of(platform)` in
  `services/targets.py` is the single place that decides this.
- **No URL for imports.** `source_url` stays `NOT NULL` (unchanged column). An imported
  analysis stores the sentinel string `"imported"`; `_summary` blanks it to `null` in API
  responses, so the client sees `source_url: null`. The sentinel is never a valid Google Maps
  URL, so it cannot be mistaken for a real source.
- **API shape.** `_summary` adds a derived `kind` field (`google_maps` | `imported`) to every
  target response; `source_url` is the real URL for a Maps analysis and `null` for an imported
  one. No database column was added or altered, so `flask init-db` does not need to be re-run
  and there is no migration script.

### Service layer (`services/targets.py`)

- `PLATFORM` stays `google_maps`. Added `KIND_GOOGLE_MAPS`, `KIND_IMPORTED`, `PLATFORM_IMPORTED`
  (`"imported"`), `SENTINEL_IMPORTED_URL` (`"imported"`), and `kind_of(platform)`.
- `validate_target(payload)` branches on an optional `kind` (default `google_maps`):
  - `google_maps`: current rules (name, platform, source_url).
  - `imported`: require name; reject a sent `source_url`; store `platform="imported"` and
    `source_url=SENTINEL_IMPORTED_URL`.
- `create_target` returns `_summary(target)` so the create response and the workspace response
  share the derived `kind` and blanked URL. `ALLOWED_FIELDS` includes `kind` (create only);
  `UPDATABLE_FIELDS` does not, so kind is fixed after creation.
- `save_as_target` copies `platform` and `source_url` from the source, so an imported copy
  stays imported with its sentinel URL automatically.

### Ingestion layer (`services/ingestion.py`)

- `start_ingestion` rejects an imported analysis up front with a `ValidationError` ("This
  analysis takes reviews only from CSV import..."), before any source call, using
  `kind_of(platform)`. The owned-empty-body contract for google_maps is unchanged.
- `import_supplied_reviews` / `preview_supplied_reviews` are kind-agnostic (ownership only).
  The recorded `source_kind` is `supplied_csv`.

### Routes

- `post_target` passes `kind` through from the body (service validates it).
- `post_ingestion` relies on the service's kind check; no route change beyond that.

### Frontend

- `api/targets.ts`: add `kind` to `AnalysisTarget` / `TargetWorkspace`; `source_url` becomes
  `string | null`. `createTarget` takes an optional `kind` and omits `sourceUrl` for imports.
- `CreateTargetForm.tsx`: a kind selector (radio or segmented control). For `imported`, hide
  the URL field and its validation; submit `{name, kind:'imported'}`.
- `TargetWorkspace.tsx`: branch on `target.kind`. Hide SerpApi ingestion controls and the
  URL/source line for `imported`; always render `ReviewCsvImport`.
- `ReviewCsvImport.tsx`: neutral copy ("Import reviews from a CSV"), drop "Google Maps."

## Tasks

All implemented under S4-002, no migration.

- [x] **T1 — Model.** Verified the sentinel approach persists in the existing schema (no
  column added). Tests in `tests/test_target_model.py`.
- [x] **T2 — Target service.** `kind_of`, kind-aware `validate_target`, `create_target` via
  `_summary`, `save_as_target` keeps kind. Tests in `tests/test_imported_analysis_kind.py`
  and the unchanged `tests/test_target_validation.py`.
- [x] **T3 — Ingestion guard + source_kind rename.** `start_ingestion` rejects imported;
  `source_kind="supplied_csv"`. Tests in `tests/test_imported_analysis_kind.py` and
  `tests/test_review_source_import.py`.
- [x] **T4 — Routes.** `post_target` already passes the body through; the service validates
  `kind`. Covered by the API tests in `tests/test_imported_analysis_kind.py`.
- [x] **T5 — Cross-user + regression.** Full backend suite green with the default kind;
  response field-set tests updated for the new `kind` field.
- [x] **T6 — Frontend API client.** `kind` + `AnalysisKind` type, nullable `source_url`,
  kind-aware `createTarget`. Tests in `src/api/targets.test.ts`.
- [x] **T7 — Create form.** Card-styled kind selector ("Google Maps" / "Import reviews from a
  CSV"); URL hidden for imports. Tests in `src/components/CreateTargetForm.test.tsx`.
- [x] **T8 — Workspace per kind.** Imported hides live ingestion and the source line, shows
  only CSV import. Tests in `src/pages/TargetWorkspace.test.tsx`.
- [x] **T9 — Docs.** This file; wording in [review ingestion](review-ingestion-source.md) and
  [CSV import](csv-import-preview-mapping.md) (`supplied_csv`, no Google Maps framing).

## Acceptance test order

1. No migration needed. Tests use SQLite; existing rows stay `google_maps` with their URLs.
2. On `/`, choose **Import reviews from a CSV** and create an analysis with only a name;
   confirm no URL is required and the source shows "Imported reviews."
3. In its workspace, confirm there is no "Start ingestion" button, only the CSV import control.
   Import a CSV (any columns, mapped) and confirm reviews, summary and Q&A work.
4. Call `POST /api/targets/{imported_id}/ingestions`; confirm `400` with the "CSV import only"
   message and no run recorded.
5. Create a **Google Maps** analysis as before; confirm URL is required and live ingestion and
   CSV import both work.
6. Confirm a non-owner still gets 404 on every endpoint for both kinds.
7. Backend Ruff + pytest, frontend ESLint/Vitest/build, coverage gate green.

## Security / deployment

- `kind` is derived from `platform`, set only at creation, and never client-editable
  afterward (`kind`/`platform` are not in `UPDATABLE_FIELDS`), like `owner_id`.
- **No schema change and no migration.** The existing `platform` column carries the kind and
  the existing `source_url` column holds a sentinel for imports, so `init-db` does not need to
  be re-run and the shared Supabase table is untouched.
- Ownership, 404-for-non-owner, and "no fabricated records" rules are unchanged.
