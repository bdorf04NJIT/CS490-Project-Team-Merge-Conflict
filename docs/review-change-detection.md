# S3-023: Automatic Review Change Detection with Supporting Evidence

This feature extends [Review Trends Over Time](review-trends.md) (S3-022). Instead of adding only another chart, it **automatically compares adjacent periods**, identifies specified changes, and provides stored customer review excerpts for verification. No LLM, external request, or model prediction is involved.

## User capability

The **Automatic review change detection** panel appears below the Trends dashboard for analyses with reviews. A user chooses two consecutive equal windows (1 month each, 3 months each, or 6 months each). Windows end at the month containing the latest valid saved source review date, **not** today or the ingestion date.

The panel reports previous/recent counts, mean star ratings, and the share of reviews rated below 3 stars. It generates at most three rules-based signals:

| Signal | Condition |
| --- | --- |
| Mean star rating changed | Absolute change **at least 0.5 stars** |
| Low-star review share changed | Absolute change **at least 15 percentage points** |
| Review volume changed | Absolute change **at least 50% AND at least 5 reviews** |

**Minimum sample requirement:** Both windows must contain at least **five dated reviews** for *any* signal. When not met, the UI says **Insufficient comparable reviews**, not that nothing changed. These thresholds are **heuristics** and not statistical significance tests. In the absence of a detected signal, the UI says **No meaningful changes crossed the configured thresholds**.

Source dates are parsed with the same `_month_from_date` helper used for S3-022. Timezone-aware timestamps are grouped into calendar months in UTC; date-only or naive dates retain their written calendar month. Missing, relative, and invalid review dates do not participate and their count is returned. Missing months naturally count as zero; no history is fabricated.

## Evidence and limitations

Each signal includes **up to three actual persisted review excerpts**, selected deterministically from the current and previous comparison windows (two current, one previous), with stable ID, rating, date, reviewer name when available, and a text excerpt capped at 300 characters. These examples **illustrate the rating mix and periods**; they do **not prove the cause** of the change. Both windows' sample counts remain visible at all times.

Only the user's currently saved review sample is analyzed. This feature does **not** reconstruct the platform's historic overall business rating or infer customer sentiment from review text. In particular, the low-star share is based on numeric ratings, not Gemini. The feature is read-only and doesn't overwrite any ingestion data, summary, Q&A, exports, or the S3-022 chart endpoint.

## Endpoint

`GET /api/targets/<target_id>/trends/changes?window=3`

- Valid `window` values: `1`, `3`, `6`. Default: `3`. Invalid/duplicate parameter: 400.
- Requires Supabase JWT, `@require_auth`. Missing or expired token: 401.
- Loads `AnalysisTarget` filtered by **both** verified user ID and target ID before reading saved reviews. Missing and non-owned target: identical 404.
- No additional dependency, configuration, schema migration, or third-party API.

Example shape (illustrative):

```json
{
  "target_id": "owned-target-id",
  "window_months": 3,
  "anchor_month": "2026-11",
  "dated_review_count": 360,
  "undated_review_count": 0,
  "status": "ready",
  "previous": {
    "start_month": "2026-06", "end_month": "2026-08", "review_count": 90,
    "average_rating": 2.88, "negative_count": 42, "negative_share_percent": 46.7
  },
  "current": {
    "start_month": "2026-09", "end_month": "2026-11", "review_count": 90,
    "average_rating": 4.03, "negative_count": 11, "negative_share_percent": 12.2
  },
  "thresholds": {
    "minimum_reviews_per_window": 5,
    "rating_delta_stars": 0.5,
    "negative_share_delta_percentage_points": 15,
    "volume_delta_percent": 50,
    "volume_delta_reviews": 5
  },
  "findings": [
    {
      "kind": "rating", "direction": "up", "title": "Average rating increased",
      "previous_value": 2.88, "current_value": 4.03, "delta": 1.15,
      "unit": "stars",
      "evidence": []
    }
  ]
}
```

The values and evidence above are illustrative; all real endpoint values derive from stored rows.

## Testing and review

- Backend: `ruff check .`, `ruff format --check .`, `pytest -q`, `python -m compileall -q app`.
- Frontend: `npm run lint`, `npm run format:check`, `npm test`, `npm run build`.
- PR CI coverage thresholds: >=80% backend changed lines and >=70% frontend changed lines.
- Verify two signed-in users cannot read each other's comparisons, and late responses never appear after a target/session switch.
- Review the original S3-022 charts and CSV import to confirm unchanged behavior.
- `demo-data/review-trends-synthetic-360.csv` is invented; it must **never** be represented as authentic Google Maps reviews. Use an Imported analysis.
- The team must add the complete authentic AI-assistance transcript in `/ai-transcripts/S3-023/` and obtain another teammate's approval, including a security review of ownership checks.
