// S4-001: two-step supplied-CSV import. The user previews an uploaded file (detected
// columns, a proposed mapping and sample rows) without saving, then imports the same file
// with a confirmed { canonical_field: column_key } mapping. Both requests send the file as
// multipart form data and carry the bearer token, so neither can be a plain link.

import { TargetError } from './targets'
import type { IngestionRequest } from './targets'

// The canonical review fields a column can fill. review_text and rating are required.
export const CANONICAL_FIELDS = [
  'review_text',
  'rating',
  'reviewer_name',
  'review_date',
  'source_review_id',
  'review_url',
  'source_name',
] as const
export type CanonicalField = (typeof CANONICAL_FIELDS)[number]
export const REQUIRED_FIELDS: readonly CanonicalField[] = ['review_text', 'rating']

export type DetectedColumn = { header: string; key: string; matched_field: CanonicalField | null }
export type ReviewCsvPreview = {
  total_count: number
  columns: DetectedColumn[]
  proposed_mapping: Partial<Record<CanonicalField, string>>
  missing_required: CanonicalField[]
  sample_rows: Record<string, string>[]
}
export type ColumnMapping = Partial<Record<CanonicalField, string>>

// The run on a confirmed import is the same shape the ingestion endpoints return.
export type ImportRun = Pick<
  IngestionRequest,
  'status' | 'imported_count' | 'skipped_count' | 'skip_reasons'
> & { status: string }

const PREVIEW_MESSAGES: Record<number, string> = {
  401: 'Your session has expired. Please sign in again.',
  404: 'This target does not exist or you do not have access.',
  422: 'The CSV could not be read. Check that it is a UTF-8 file with column headers.',
}
const PREVIEW_FALLBACK = 'Unable to preview this CSV right now. Please try again.'

const IMPORT_MESSAGES: Record<number, string> = {
  400: 'Choose a column for review text and rating before importing.',
  401: 'Your session has expired. Please sign in again.',
  404: 'This target does not exist or you do not have access.',
  422: 'The CSV did not contain usable reviews. Check its columns, review text, and ratings.',
}
const IMPORT_FALLBACK = 'Unable to import reviews right now. Please try again.'

function isPreview(body: unknown): body is ReviewCsvPreview {
  const p = body as Partial<ReviewCsvPreview> | null
  return (
    typeof p?.total_count === 'number' &&
    Array.isArray(p.columns) &&
    p.columns.every((c) => typeof c?.header === 'string' && typeof c?.key === 'string') &&
    typeof p.proposed_mapping === 'object' &&
    p.proposed_mapping !== null &&
    Array.isArray(p.missing_required) &&
    Array.isArray(p.sample_rows)
  )
}

export async function previewReviewCsv(
  accessToken: string,
  targetId: string,
  file: File,
): Promise<ReviewCsvPreview> {
  const body = new FormData()
  body.append('file', file)
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(targetId)}/ingestions/preview`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${accessToken}` },
      body,
    })
  } catch {
    throw new TargetError(0, 'Unable to connect to the review import service.')
  }
  if (!response.ok) {
    throw new TargetError(response.status, PREVIEW_MESSAGES[response.status] ?? PREVIEW_FALLBACK)
  }
  const data: unknown = await response.json()
  if (!isPreview(data)) throw new TargetError(response.status, PREVIEW_FALLBACK)
  return data
}

export async function importReviewCsv(
  accessToken: string,
  targetId: string,
  file: File,
  mapping?: ColumnMapping,
): Promise<ImportRun> {
  const body = new FormData()
  body.append('file', file)
  if (mapping) body.append('mapping', JSON.stringify(mapping))
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(targetId)}/ingestions/import`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${accessToken}` },
      body,
    })
  } catch {
    throw new TargetError(0, 'Unable to connect to the review import service.')
  }
  if (!response.ok) {
    throw new TargetError(response.status, IMPORT_MESSAGES[response.status] ?? IMPORT_FALLBACK)
  }
  const data: { run?: ImportRun } = await response.json()
  if (!data?.run || typeof data.run.status !== 'string')
    throw new TargetError(response.status, IMPORT_FALLBACK)
  return data.run
}
