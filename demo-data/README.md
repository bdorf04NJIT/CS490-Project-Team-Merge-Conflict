# ReviewLens AI — synthetic review-trends demonstration data

**THIS DATASET IS FABRICATED.** It contains no real customer reviews, real reviewer identities, or real Google Maps evidence. Do not use it in a genuine business analysis or present its statistics as observed performance.

`review-trends-synthetic-360.csv` contains exactly **360 invented reviews**: 30 reviews for each month from **December 2025 through November 2026**. The ratings intentionally decline in the middle of the year and recover later to demonstrate the review-trends charts. All reviewer names are `Demo Reviewer ...` pseudonyms. The dataset is UTF-8 and uses the four canonical columns `review_text`, `rating`, `review_date`, `reviewer_name`.

## Demo instructions

1. Create a new **Imported analysis** named `SYNTHETIC DEMO — Maple & Oak Coffee` (separate from real analyses).
2. Use **Import CSV**, select this file, inspect the preview, and verify the four column mappings.
3. Confirm import; expect 360 new reviews and 0 skipped for the first import.
4. In **Review trends over time**, inspect all 12 months, including July 2026 (2.60 average stars) and November 2026 (4.33 average stars).
5. Re-importing the same data should not increase the unique review count, because the existing review identity/deduplication policy applies.

**Reminder:** The Trends dashboard describes the *imported review sample*, not the complete historical rating of a Google Maps business. The CSV is intentionally committed to the repository for repeatable teammate demos.
