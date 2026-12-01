import type { Review } from '../api/targets'

export type ReviewFilters = {
  minRating: string
  maxRating: string
  startDate: string
  endDate: string
}

export const EMPTY_FILTERS: ReviewFilters = {
  minRating: '',
  maxRating: '',
  startDate: '',
  endDate: '',
}

export function hasFilters(filters: ReviewFilters): boolean {
  return Object.values(filters).some(Boolean)
}

// Review dates are optional strings from the provider, not a database date column.
// Accept an actual ISO calendar date or timestamp; do not guess relative dates.
function calendarDate(value: string | null): string | null {
  if (!value || !/^\d{4}-\d{2}-\d{2}(?:$|T| )/.test(value)) return null
  const day = value.slice(0, 10)
  const parsed = new Date(`${day}T00:00:00Z`)
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === day ? day : null
}

export function filterReviews(reviews: Review[], filters: ReviewFilters): Review[] {
  return reviews.filter((review) => {
    if (filters.minRating && review.rating < Number(filters.minRating)) return false
    if (filters.maxRating && review.rating > Number(filters.maxRating)) return false
    if (filters.startDate || filters.endDate) {
      const date = calendarDate(review.review_date)
      if (!date) return false
      if (filters.startDate && date < filters.startDate) return false
      if (filters.endDate && date > filters.endDate) return false
    }
    return true
  })
}
