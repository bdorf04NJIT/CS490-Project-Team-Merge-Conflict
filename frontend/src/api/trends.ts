// Source-date trends for the active, authenticated review analysis.
import { TargetError } from './targets'

export type TrendExample = {
  id: string
  rating: number
  review_date: string | null
  reviewer_name: string | null
  text: string
}

export type TrendPeriod = {
  period: string
  review_count: number
  rating_sum: number
  average_rating: number | null
  positive_count: number
  neutral_count: number
  negative_count: number
  positive_percent: number | null
  examples: TrendExample[]
}

export type TrendResponse = {
  target_id: string
  total_review_count: number
  dated_review_count: number
  undated_review_count: number
  granularity: 'month'
  periods: TrendPeriod[]
}

const errorFor = (status: number) =>
  status === 401
    ? 'Your session has expired. Please sign in again.'
    : status === 404
      ? "This analysis doesn't exist or you don't have access to it."
      : 'Unable to load review trends right now. Please try again.'

function validResponse(body: unknown): body is TrendResponse {
  const v = body as Partial<TrendResponse> | null
  return !!(
    v &&
    typeof v.target_id === 'string' &&
    Number.isInteger(v.total_review_count) &&
    Number.isInteger(v.dated_review_count) &&
    Number.isInteger(v.undated_review_count) &&
    v.granularity === 'month' &&
    Array.isArray(v.periods) &&
    v.periods.every(
      (p) =>
        !!p &&
        /^\d{4}-\d{2}$/.test(p.period) &&
        Number.isInteger(p.review_count) &&
        typeof p.rating_sum === 'number' &&
        (p.average_rating === null || typeof p.average_rating === 'number') &&
        Number.isInteger(p.positive_count) &&
        Number.isInteger(p.neutral_count) &&
        Number.isInteger(p.negative_count) &&
        (p.positive_percent === null || typeof p.positive_percent === 'number') &&
        Array.isArray(p.examples) &&
        p.examples.every(
          (r) =>
            typeof r.id === 'string' &&
            typeof r.rating === 'number' &&
            typeof r.text === 'string' &&
            (r.review_date === null || typeof r.review_date === 'string') &&
            (r.reviewer_name === null || typeof r.reviewer_name === 'string'),
        ),
    )
  )
}

export async function getReviewTrends(
  accessToken: string,
  targetId: string,
): Promise<TrendResponse> {
  let response: Response
  try {
    response = await fetch(`/api/targets/${encodeURIComponent(targetId)}/trends`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    })
  } catch {
    throw new TargetError(0, 'Unable to connect. Check your connection and try again.')
  }
  if (!response.ok) throw new TargetError(response.status, errorFor(response.status))
  const body: unknown = await response.json().catch(() => null)
  if (!validResponse(body)) throw new TargetError(502, errorFor(502))
  return body
}
