# Review Trends Over Time

This feature calculates calendar-month statistics from persisted reviews in the active, authenticated analysis. It makes no external requests and does not claim to reconstruct a business's historical Google Maps rating.

## Scope

- `GET /api/targets/<target_id>/trends`, protected by Supabase JWT (`@require_auth`), with ownership enforced in the SQL query. Results are computed from *currently persisted* Review rows, never the external provider.
- Group by source `review_date` calendar month. Count reviews; average numerical ratings; classify 4–5 positive, 3–<4 neutral and <3 negative. This is rating-based, not LLM sentiment.
- Fill interior empty months with count zero (up to a 120-month span) rather than connecting ratings across data gaps. For a suspiciously long date range, return only actual reviewed months to prevent huge empty outputs.
- Exclude unknown/non-ISO/relative dates, report the number excluded, never infer dates from ingestion timestamps.
- For each month, return at most five actual persisted review snippets (up to 300 characters) for drill-down. Never fabricate evidence.
- Frontend includes rating and review-volume charts, period filter, rating distribution, month drill-down and accessible data table. No chart dependency added.
- The latest main (PR #150) provides an Imported analysis kind and a two-step CSV preview/mapping flow. Trends reuse those persisted reviews. No additional upload or storage path is added.

## API example

`GET /api/targets/owned-id/trends` returns:

```json
{
  "target_id": "owned-id",
  "total_review_count": 2,
  "dated_review_count": 1,
  "undated_review_count": 1,
  "granularity": "month",
  "periods": [
    {
      "period": "2026-10",
      "review_count": 1,
      "rating_sum": 4,
      "average_rating": 4,
      "positive_count": 1,
      "neutral_count": 0,
      "negative_count": 0,
      "positive_percent": 100,
      "examples": [{"id": "id", "text": "Review text", "rating": 4, "review_date": "2026-10-10", "reviewer_name": "A"}]
    }
  ]
}
```

`404` is used for unknown or inaccessible targets, matching existing ownership contracts. Source strings such as `2 months ago` are not reliable historical timestamps; they are not grouped.

## Demonstration datasets

The version-controlled `demo-data/review-trends-synthetic-360.csv` is 100% fabricated. Every reviewer display name starts with `Demo Reviewer`, and all text and ratings are invented. It is intentionally a 4-column CSV to match the new column-mapping wizard in PR #150. Follow [`demo-data/README.md`](../demo-data/README.md) and create an **Imported analysis** for the demo; do not mix this CSV with genuine customer data or present its aggregates as actual business history.

## SerpApi contract

SerpApi Google Maps Reviews API documents `iso_date` as well as other review metadata. The existing `review_normalization.py` already reads `iso_date`, `review_date` and `date` (in that priority), into `Review.review_date`. ISO dates are preferable. Some source dates may describe the last modified review date rather than original publication; the dashboard describes the dataset rather than claiming original historical Google ratings. Official API: https://serpapi.com/google-maps-reviews-api

## Running checks

From `backend/`: `python -m ruff check .`, `python -m ruff format --check .`, `python -m pytest -q`, and `python -m compileall -q app`.

From `frontend/`: `npm run lint`, `npm run format:check`, `npm test`, and `npm run build`.

No database migration, environment variables, third-party chart library, or additional external service is required. Existing CSV preview/import UI, its tests, and the imported-analysis data model are left untouched. See the package README for a main-synchronization workflow that backs up the previous uncommitted prototype.

## Operational guidance

The endpoint requires the same authentication and target ownership checks as `/api/targets/<id>/summary`. Only verified source-date values are included; undated or relative-date reviews remain in the analysis but are excluded from trends. All review excerpts and labels come from the saved target, not generated AI text. The dataset must not be described as the complete historical Google Maps rating.
