# S3-006 Persist Questions and ReviewLens Responses: AI session transcript

- **Story:** S3-006 (#113), branch `feature/S3-006-persist-qa-history`
- **Date:** 2026-11-30
- **Tool:** Claude Code
- **Author:** Iverson Lopez
- **Format:** Condensed transcript. Key messages, commands, and results are kept in order,
  including dead ends. Routine back and forth is shortened.

---

## 1. Catching up on main

**Iverson:**
> okay first of all can you pull the latest changes

**Claude:** Fast-forwarded local `main` to `origin/main` (a405acf, PRs #107 and #128 to #142,
the merged Sprint 3 work).

**Iverson:**
> No , remove that gemini timeout fall back that was from last sprint thats old news

**Claude:** The local `fix/gemini-timeout-fallback` branch had no commits and no remote, only
40 uncommitted lines. Saved them as a patch, discarded them, switched to `main`, and deleted
the branch.

```bash
git fetch origin main:main
git checkout main
git branch -D fix/gemini-timeout-fallback
```

## 2. Reading the Sprint 3 stories

Iverson took S3-005 to S3-007. The issues only list rule numbers (S3-BR-007 to 013), so
Iverson pasted the Sprint 3 spec from Canvas. It was saved as `../context/s3_stories.md`,
the same way Sprint 2's rules live in `s2_stores.md`.

Spec points that affect these tickets: Save As must clearly copy or omit Q&A history
(S3-003), the Markdown export should include Q&A history (S3-018), and the demo reopens an
analysis with its history on the public site.

## 3. Analysis of the codebase

**Iverson:**
> Yes, do an in-depth analysis of the current state, the codebase, the current tickets to be
> done and the tickets already completed to get a clear idea

**Claude:** A read-only subagent reviewed the backend, frontend, tests, CI and merged S3 PRs.
Findings:

- No Q&A table existed. `ReviewQa.tsx` kept only the latest answer.
- `init-db` only creates missing tables, so the new table must be created on Supabase before
  merge (merging auto-deploys), and no columns can be added to existing tables.
- SQLite in tests does not enforce foreign keys, so cascades aren't tested there.
- Five exact-match asserts in `test_review_qa.py` would break once `id`/`created_at` are added.
- Order: S3-006, then S3-007, then S3-005. S3-008 (lpucci) builds on S3-006.

Decisions Iverson confirmed: save all three reply statuses, Save As does not copy history,
hard delete for S3-005, and evidence stored as review ids (not copied text).

## 4. Implementing S3-006

Branched from `main`. An implementation subagent made the changes; Claude reviewed the core
code and reran every check.

- `models.py`: new `QaEntry` (`qa_entries`): question, status, answer, `review_ids` (JSON),
  `reviews_considered`, `created_at`, integer id for ordering, cascade FK to the analysis.
- `services/qa_history.py` (new): `record_answer` (own short session after Gemini, re-checks
  ownership) and `list_history` (oldest first, evidence looked up only in that analysis).
- `review_qa.py`: saves each reply and returns its `id` and `created_at`.
- `routes.py`: `GET /api/targets/<id>/questions`.
- `targets.py` docstring and Save As help text: Q&A history isn't copied.
- `api/targets.ts`: `getQaHistory` and the new answer fields, for S3-007.
- Docs: Q&A history section and `init-db` note.

```bash
ruff check .            # All checks passed
ruff format --check .   # 69 files already formatted
pytest                  # 587 passed (21 new), 20 skipped
npm run lint; npx prettier --check .
npx vitest run          # 191 passed (6 new)
npm run build
```

Changed-line coverage was 100% backend and 100% frontend.

## 5. Creating the table on Supabase

**Iverson:**
> can you run that flask --app to confirm

**Claude:** Checked that `init-db` never drops or changes columns, then ran it. Verified
through the Supabase MCP (read-only query) that `qa_entries` exists with RLS on, the status
check, and a cascade FK. All other tables' FKs in the live database also cascade.

```bash
flask --app app init-db   # Database tables initialized.
```
