export const PLATFORM = { id: 'google_maps', label: 'Google Maps' } as const

export type AnalysisKind = 'google_maps' | 'imported'

export type AnalysisTarget = {
  id: string
  name: string
  platform: string
  // S4-002: 'google_maps' (live, has a URL) or 'imported' (CSV only, source_url is null).
  kind: AnalysisKind
  source_url: string | null
  created_at: string
}

// A Google Maps analysis needs a URL; an imported analysis needs only a name.
export type NewTarget = { name: string; sourceUrl?: string; kind?: AnalysisKind }

export type FieldErrors = Partial<Record<'name' | 'source_url' | 'platform', string>>

export class TargetError extends Error {
  readonly status: number
  readonly fields: FieldErrors

  constructor(status: number, message: string, fields: FieldErrors = {}) {
    super(message)
    this.status = status
    this.fields = fields
  }
}

const MESSAGES: Record<number, string> = {
  400: 'Check the target name and Google Maps URL, then try again.',
  401: 'Your session has expired. Please sign in again.',
}
const FALLBACK = 'Unable to create the target right now. Please try again.'

async function readFieldErrors(response: Response): Promise<FieldErrors> {
  try {
    const body = await response.json()
    const fields = body?.error?.fields ?? {}
    const result: FieldErrors = {}
    for (const key of ['name', 'source_url', 'platform'] as const) {
      if (typeof fields[key] === 'string') result[key] = fields[key]
    }
    return result
  } catch {
    return {}
  }
}

export async function createTarget(
  accessToken: string,
  target: NewTarget,
): Promise<AnalysisTarget> {
  // An imported analysis sends only name + kind (no source_url); the default Google Maps
  // analysis sends name, platform and source_url, matching the original contract.
  const body =
    target.kind === 'imported'
      ? { name: target.name, kind: 'imported' }
      : { name: target.name, platform: PLATFORM.id, source_url: target.sourceUrl }
  let response: Response
  try {
    response = await fetch('/api/targets', {
      method: 'POST',
      headers: { Authorization: `Bearer ${accessToken}`, 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    const fields = response.status === 400 ? await readFieldErrors(response) : {}
    throw new TargetError(response.status, MESSAGES[response.status] ?? FALLBACK, fields)
  }
  return response.json()
}

const LIST_MESSAGES: Record<number, string> = {
  401: 'Your session has expired. Please sign in again.',
}
const LIST_FALLBACK = 'Unable to load your targets right now. Please try again.'

export async function listTargets(accessToken: string): Promise<AnalysisTarget[]> {
  let response: Response
  try {
    response = await fetch('/api/targets', {
      headers: { Authorization: `Bearer ${accessToken}` },
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    throw new TargetError(response.status, LIST_MESSAGES[response.status] ?? LIST_FALLBACK)
  }

  const body: { targets?: AnalysisTarget[] } = await response.json()
  if (!Array.isArray(body.targets)) throw new TargetError(response.status, LIST_FALLBACK)
  return body.targets
}

// The most recent persisted IngestionRun for a target, as returned by the backend.
// Only `status` is guaranteed; the other fields are shown when present.
export type IngestionState = {
  status: string
  total_count?: number
  imported_count?: number
  skipped_count?: number
  // Per-category counts of skipped records, e.g. { missing_text: 2 }.
  skip_reasons?: Record<string, number>
  message?: string | null
  completed_at?: string
}

export type TargetWorkspace = AnalysisTarget & {
  latest_ingestion: IngestionState | null
  // S3-009: size of the current review dataset; above 0, ingestion becomes a refresh.
  review_count?: number
}

const GET_MESSAGES: Record<number, string> = {
  401: 'Your session has expired. Please sign in again.',
  404: "This analysis target doesn't exist or you don't have access to it.",
}
const GET_FALLBACK = 'Unable to open this target right now. Please try again.'

export async function getTarget(accessToken: string, id: string): Promise<TargetWorkspace> {
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(id)}`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    throw new TargetError(response.status, GET_MESSAGES[response.status] ?? GET_FALLBACK)
  }

  const body: Partial<TargetWorkspace> = await response.json()
  if (typeof body?.id !== 'string' || typeof body.name !== 'string')
    throw new TargetError(response.status, GET_FALLBACK)
  return { ...body, latest_ingestion: body.latest_ingestion ?? null } as TargetWorkspace
}

const RENAME_MESSAGES: Record<number, string> = {
  400: 'Check the analysis name and try again.',
  401: 'Your session has expired. Please sign in again.',
  404: "This analysis doesn't exist or you don't have access to it.",
}
const RENAME_FALLBACK = 'Unable to rename this analysis right now. Please try again.'

// Rename a saved analysis (S3-002). Only the user-facing name changes; the source URL,
// review dataset, and Q&A data are untouched because the request sends only `name`.
// Ownership is enforced by the backend: a non-owner gets the same 404 as a missing id.
export async function renameTarget(
  accessToken: string,
  id: string,
  name: string,
): Promise<AnalysisTarget> {
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { Authorization: `Bearer ${accessToken}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    const fields = response.status === 400 ? await readFieldErrors(response) : {}
    throw new TargetError(
      response.status,
      RENAME_MESSAGES[response.status] ?? RENAME_FALLBACK,
      fields,
    )
  }
  return response.json()
}

const SAVE_AS_MESSAGES: Record<number, string> = {
  400: 'Check the new analysis name and try again.',
  401: 'Your session has expired. Please sign in again.',
  404: "This analysis doesn't exist or you don't have access to it.",
}
const SAVE_AS_FALLBACK = 'Unable to copy this analysis right now. Please try again.'

// Save As (S3-003): create a separate analysis from an owned source, with a new name.
// The backend copies the source's current persisted review dataset into a new identity;
// the copy is independent of the source afterwards.
export async function saveAsTarget(
  accessToken: string,
  id: string,
  name: string,
): Promise<AnalysisTarget> {
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(id)}/copies`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${accessToken}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    const fields = response.status === 400 ? await readFieldErrors(response) : {}
    throw new TargetError(
      response.status,
      SAVE_AS_MESSAGES[response.status] ?? SAVE_AS_FALLBACK,
      fields,
    )
  }
  return response.json()
}

const DELETE_MESSAGES: Record<number, string> = {
  401: 'Your session has expired. Please sign in again.',
  404: "This analysis doesn't exist or you don't have access to it.",
}
const DELETE_FALLBACK = 'Unable to delete this analysis right now. Please try again.'

// Delete an analysis (S3-005). This is permanent: the backend removes the analysis and
// its saved reviews, ingestion history, and Q&A history. Save As copies are separate
// analyses and are not affected. A non-owner gets the same 404 as a missing id.
export async function deleteTarget(accessToken: string, id: string): Promise<void> {
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(id)}`, {
      method: 'DELETE',
      headers: { Authorization: `Bearer ${accessToken}` },
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  // Success is 204 No Content, so there is no body to read.
  if (!response.ok) {
    throw new TargetError(response.status, DELETE_MESSAGES[response.status] ?? DELETE_FALLBACK)
  }
}

export type Review = {
  id: string
  text: string
  rating: number
  reviewer_name: string | null
  review_date: string | null
}

const REVIEWS_FALLBACK = 'Unable to load reviews right now. Please try again.'

export async function listReviews(
  accessToken: string,
  targetId: string,
  offset = 0,
): Promise<Review[]> {
  let response: Response
  const suffix = offset ? `?offset=${offset}` : ''
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(targetId)}/reviews${suffix}`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    throw new TargetError(response.status, GET_MESSAGES[response.status] ?? REVIEWS_FALLBACK)
  }
  const body: { reviews?: Review[] } = await response.json()
  if (!Array.isArray(body?.reviews)) throw new TargetError(response.status, REVIEWS_FALLBACK)
  return body.reviews
}

export type IngestionRequest = {
  target_id: string
  status: string
  run_status?: 'succeeded' | 'partial' | 'failed'
  imported_count?: number
  skipped_count?: number
  skip_reasons?: Record<string, number>
  // S3-009: reviews the run received that were already saved, and the dataset size after.
  already_saved_count?: number
  review_count?: number
  // S3-010: saved reviews updated in place because the source's values changed.
  updated_count?: number
}

const INGEST_MESSAGES: Record<number, string> = {
  400: "This target's source can't be ingested. Check that it has a valid Google Maps URL.",
  401: 'Your session has expired. Please sign in again.',
  404: "This analysis target doesn't exist or you don't have access to it.",
  503: "Review ingestion isn't available right now. Please try again later.",
  422: 'The source did not return usable written reviews.',
}
const INGEST_FALLBACK = 'Unable to start ingestion right now. Please try again.'

export async function startIngestion(
  accessToken: string,
  targetId: string,
): Promise<IngestionRequest> {
  let response: Response
  try {
    // No body: the backend always ingests from the target's saved source URL.
    response = await fetch(`/api/targets/${encodeURIComponent(targetId)}/ingestions`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${accessToken}` },
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    throw new TargetError(response.status, INGEST_MESSAGES[response.status] ?? INGEST_FALLBACK)
  }
  return response.json()
}

export const STAR_VALUES = ['5', '4', '3', '2', '1'] as const

export type ReviewSummary = {
  review_count: number
  average_rating: number | null
  rating_distribution: Record<(typeof STAR_VALUES)[number], number>
  // S3-010: succeeded or partial ingestions that make up the current dataset.
  successful_run_count?: number
}

const SUMMARY_FALLBACK = 'Unable to load the review summary right now. Please try again.'

function isReviewSummary(body: unknown): body is ReviewSummary {
  const summary = body as Partial<ReviewSummary> | null
  return (
    typeof summary?.review_count === 'number' &&
    (summary.average_rating === null || typeof summary.average_rating === 'number') &&
    STAR_VALUES.every((star) => typeof summary.rating_distribution?.[star] === 'number')
  )
}

export async function getReviewSummary(
  accessToken: string,
  targetId: string,
): Promise<ReviewSummary> {
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(targetId)}/summary`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    throw new TargetError(response.status, GET_MESSAGES[response.status] ?? SUMMARY_FALLBACK)
  }
  const body: unknown = await response.json()
  if (!isReviewSummary(body)) throw new TargetError(response.status, SUMMARY_FALLBACK)
  return body
}

// --- Review Q&A (S2-009) ---------------------------------------------------
// The user asks a natural-language question about the active target's reviews and
// ReviewLens (the LLM) answers from those reviews only. The answer contract mirrors
// the system prompt in backend/app/services/qa_prompt.py: the model replies with a
// status, an answer, and the ids of the reviews it used as evidence. The backend keeps
// only ids of reviews it actually supplied to the model (S2-011) and reports how many
// reviews the model was given in `reviews_considered`.

export const QA_STATUSES = ['answered', 'insufficient_evidence', 'out_of_scope'] as const
export type QaStatus = (typeof QA_STATUSES)[number]

export type QaAnswer = {
  status: QaStatus
  answer: string
  review_ids: string[]
  /** How many reviews were supplied to the model as evidence. */
  reviews_considered?: number
  /** S3-014: the persisted reviews behind `review_ids`, in citation order. */
  matching_reviews?: Review[]
  /** S3-006: id of the saved history entry for this reply. */
  id?: string
  /** S3-006: when the reply was saved (ISO 8601). */
  created_at?: string
}

function isReview(value: unknown): value is Review {
  const review = value as Partial<Review> | null
  return (
    typeof review?.id === 'string' &&
    typeof review.text === 'string' &&
    typeof review.rating === 'number' &&
    (review.reviewer_name === null || typeof review.reviewer_name === 'string') &&
    (review.review_date === null || typeof review.review_date === 'string')
  )
}

const QA_MESSAGES: Record<number, string> = {
  400: 'Enter a question, then ask again.',
  401: 'Your session has expired. Please sign in again.',
  404: "This analysis target doesn't exist or you don't have access to it.",
  422: 'There are no reviews to answer from yet. Ingest reviews first.',
  503: "The review assistant isn't available right now. Please try again later.",
}
const QA_FALLBACK = 'Unable to answer that right now. Please try again.'

function isQaAnswer(body: unknown): body is QaAnswer {
  const answer = body as Partial<QaAnswer> | null
  return (
    typeof answer?.answer === 'string' &&
    typeof answer.status === 'string' &&
    (QA_STATUSES as readonly string[]).includes(answer.status) &&
    Array.isArray(answer.review_ids) &&
    answer.review_ids.every((id) => typeof id === 'string') &&
    (answer.reviews_considered === undefined ||
      (Number.isInteger(answer.reviews_considered) && answer.reviews_considered >= 0)) &&
    (answer.matching_reviews === undefined ||
      (Array.isArray(answer.matching_reviews) && answer.matching_reviews.every(isReview))) &&
    (answer.id === undefined || typeof answer.id === 'string') &&
    (answer.created_at === undefined || typeof answer.created_at === 'string')
  )
}

export async function askQuestion(
  accessToken: string,
  targetId: string,
  question: string,
): Promise<QaAnswer> {
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(targetId)}/questions`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${accessToken}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ question }),
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    throw new TargetError(response.status, QA_MESSAGES[response.status] ?? QA_FALLBACK)
  }
  const body: unknown = await response.json()
  if (!isQaAnswer(body)) throw new TargetError(response.status, QA_FALLBACK)
  return body
}

// --- Saved Q&A history (S3-006) --------------------------------------------
// Every answered question is saved on its analysis. History comes back oldest first,
// with evidence resolved to the analysis's current reviews.

export type QaHistoryEntry = QaAnswer & { id: string; question: string; created_at: string }

const QA_HISTORY_FALLBACK = 'Unable to load the question history right now. Please try again.'

function isQaHistoryEntry(value: unknown): value is QaHistoryEntry {
  const entry = value as Partial<QaHistoryEntry> | null
  return (
    typeof entry?.id === 'string' &&
    typeof entry.question === 'string' &&
    typeof entry.created_at === 'string' &&
    isQaAnswer(entry)
  )
}

export async function getQaHistory(
  accessToken: string,
  targetId: string,
): Promise<QaHistoryEntry[]> {
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(targetId)}/questions`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    throw new TargetError(response.status, GET_MESSAGES[response.status] ?? QA_HISTORY_FALLBACK)
  }
  const body = await response.json()
  if (!Array.isArray(body?.questions) || !body.questions.every(isQaHistoryEntry))
    throw new TargetError(response.status, QA_HISTORY_FALLBACK)
  return body.questions
}

// --- Clear Q&A history (S3-008) ---------------------------------------------
// Removes only the saved questions and answers of an analysis. The analysis, its source,
// saved reviews, and summary are kept. A non-owner gets the same 404 as a missing id.

const CLEAR_HISTORY_MESSAGES: Record<number, string> = {
  401: 'Your session has expired. Please sign in again.',
  404: "This analysis doesn't exist or you don't have access to it.",
}
const CLEAR_HISTORY_FALLBACK = 'Unable to clear the question history right now. Please try again.'

/** Returns how many saved questions were cleared. */
export async function clearQaHistory(accessToken: string, targetId: string): Promise<number> {
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(targetId)}/questions`, {
      method: 'DELETE',
      headers: { Authorization: `Bearer ${accessToken}` },
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    throw new TargetError(
      response.status,
      CLEAR_HISTORY_MESSAGES[response.status] ?? CLEAR_HISTORY_FALLBACK,
    )
  }
  const body = await response.json().catch(() => null)
  return typeof body?.cleared === 'number' ? body.cleared : 0
}

// --- Markdown export (S3-018) ---------------------------------------------
// The export needs the bearer token, so it can't be a plain link. Fetch it, then hand
// the browser a temporary object URL to save under the server-chosen filename.

const EXPORT_MESSAGES: Record<number, string> = {
  401: 'Your session has expired. Please sign in again.',
  404: "This analysis doesn't exist or you don't have access to it.",
}
const EXPORT_FALLBACK = 'Unable to export this analysis right now. Please try again.'
const EXPORT_DEFAULT_NAME = 'reviewlens-analysis.md'

// Pull the filename out of `attachment; filename="name.md"`, keeping only safe characters.
export function attachmentFilename(header: string | null, fallback: string): string {
  const match = header?.match(/filename="?([^";]+)"?/i)
  const name = match?.[1].trim().replace(/[^\w.-]/g, '')
  return name || fallback
}

export async function exportAnalysisMarkdown(
  accessToken: string,
  targetId: string,
): Promise<{ filename: string; blob: Blob }> {
  return downloadAnalysisExport(accessToken, targetId, 'markdown')
}

export async function exportAnalysisCsv(
  accessToken: string,
  targetId: string,
): Promise<{ filename: string; blob: Blob }> {
  return downloadAnalysisExport(accessToken, targetId, 'csv')
}

async function downloadAnalysisExport(
  accessToken: string,
  targetId: string,
  kind: 'markdown' | 'csv',
): Promise<{ filename: string; blob: Blob }> {
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(targetId)}/exports/${kind}`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) {
    throw new TargetError(response.status, EXPORT_MESSAGES[response.status] ?? EXPORT_FALLBACK)
  }
  return {
    filename: attachmentFilename(
      response.headers.get('Content-Disposition'),
      kind === 'csv' ? 'reviewlens-reviews.csv' : EXPORT_DEFAULT_NAME,
    ),
    blob: await response.blob(),
  }
}
