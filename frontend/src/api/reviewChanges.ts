import { TargetError } from './targets'

export type ComparisonWindow = 1 | 3 | 6
export type ChangeStatus = 'ready' | 'insufficient_data' | 'no_dated_reviews'
export type ComparisonStats = {
  start_month: string
  end_month: string
  review_count: number
  average_rating: number | null
  negative_count: number
  negative_share_percent: number | null
}
export type ChangeEvidence = {
  id: string
  window: 'previous' | 'current'
  text: string
  rating: number
  review_date: string | null
  reviewer_name: string | null
}
export type ReviewChangeFinding = {
  kind: 'rating' | 'negative_share' | 'volume'
  direction: 'up' | 'down'
  title: string
  previous_value: number
  current_value: number
  delta: number
  unit: 'stars' | 'percentage_points' | 'percent'
  evidence: ChangeEvidence[]
}
export type ReviewChangesResponse = {
  target_id: string
  window_months: number
  anchor_month: string | null
  dated_review_count: number
  undated_review_count: number
  status: ChangeStatus
  previous: ComparisonStats | null
  current: ComparisonStats | null
  thresholds: {
    minimum_reviews_per_window: number
    rating_delta_stars: number
    negative_share_delta_percentage_points: number
    volume_delta_percent: number
    volume_delta_reviews: number
  }
  findings: ReviewChangeFinding[]
}

const month = (value: unknown): value is string =>
  typeof value === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(value)
const numeric = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value)
const validStats = (s: unknown): s is ComparisonStats => {
  if (!s || typeof s !== 'object') return false
  const v = s as Partial<ComparisonStats>
  return (
    month(v.start_month) &&
    month(v.end_month) &&
    Number.isInteger(v.review_count) &&
    (v.review_count ?? -1) >= 0 &&
    (v.average_rating === null || numeric(v.average_rating)) &&
    Number.isInteger(v.negative_count) &&
    (v.negative_share_percent === null || numeric(v.negative_share_percent))
  )
}
function validResponse(body: unknown): body is ReviewChangesResponse {
  const v = body as Partial<ReviewChangesResponse> | null
  const status = v?.status
  if (!v || !['ready', 'insufficient_data', 'no_dated_reviews'].includes(status ?? '')) return false
  return !!(
    typeof v.target_id === 'string' &&
    [1, 3, 6].includes(v.window_months ?? 0) &&
    (v.anchor_month === null || month(v.anchor_month)) &&
    Number.isInteger(v.dated_review_count) &&
    Number.isInteger(v.undated_review_count) &&
    (v.previous === null || validStats(v.previous)) &&
    (v.current === null || validStats(v.current)) &&
    numeric(v.thresholds?.rating_delta_stars) &&
    numeric(v.thresholds?.negative_share_delta_percentage_points) &&
    numeric(v.thresholds?.volume_delta_percent) &&
    numeric(v.thresholds?.volume_delta_reviews) &&
    numeric(v.thresholds?.minimum_reviews_per_window) &&
    Array.isArray(v.findings) &&
    v.findings.every(
      (f) =>
        !!f &&
        ['rating', 'negative_share', 'volume'].includes(f.kind) &&
        ['up', 'down'].includes(f.direction) &&
        ['stars', 'percentage_points', 'percent'].includes(f.unit) &&
        typeof f.title === 'string' &&
        numeric(f.previous_value) &&
        numeric(f.current_value) &&
        numeric(f.delta) &&
        Array.isArray(f.evidence) &&
        f.evidence.length <= 3 &&
        f.evidence.every(
          (r) =>
            !!r &&
            typeof r.id === 'string' &&
            ['previous', 'current'].includes(r.window) &&
            typeof r.text === 'string' &&
            numeric(r.rating) &&
            (r.review_date === null || typeof r.review_date === 'string') &&
            (r.reviewer_name === null || typeof r.reviewer_name === 'string'),
        ),
    )
  )
}

const messages: Record<number, string> = {
  400: 'Choose a comparison window of 1, 3, or 6 months.',
  401: 'Your session has expired. Please sign in again.',
  404: "This analysis doesn't exist or you don't have access to it.",
}
const fallback = 'Unable to load review changes right now. Please try again.'

export async function getReviewChanges(
  accessToken: string,
  targetId: string,
  windowMonths: ComparisonWindow,
): Promise<ReviewChangesResponse> {
  let response: Response
  try {
    response = await fetch(
      `/api/targets/${encodeURIComponent(targetId)}/trends/changes?window=${windowMonths}`,
      { headers: { Authorization: `Bearer ${accessToken}` } },
    )
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) throw new TargetError(response.status, messages[response.status] ?? fallback)
  const body: unknown = await response.json().catch(() => null)
  if (!validResponse(body)) throw new TargetError(502, fallback)
  return body
}
