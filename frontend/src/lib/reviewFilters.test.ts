import { expect, test } from 'vitest'
import { EMPTY_FILTERS, filterReviews, hasFilters } from './reviewFilters'
import type { Review } from '../api/targets'
import type { ReviewFilters } from './reviewFilters'

const rows: Review[] = [
  { id: 'a', rating: 1, review_date: '2026-11-01', text: 'a', reviewer_name: null },
  { id: 'b', rating: 2, review_date: '2026-11-02T12:00:00Z', text: 'b', reviewer_name: null },
  { id: 'c', rating: 4, review_date: '2026-11-03', text: 'c', reviewer_name: null },
  { id: 'd', rating: 5, review_date: null, text: 'd', reviewer_name: null },
  { id: 'e', rating: 3, review_date: '2 months ago', text: 'e', reviewer_name: null },
  { id: 'f', rating: 3, review_date: '2026-11-31', text: 'f', reviewer_name: null },
]

const cases: Array<[Partial<ReviewFilters>, string[]]> = [
  [{ minRating: '4' }, ['c', 'd']],
  [{ maxRating: '2' }, ['a', 'b']],
  [{ minRating: '2', maxRating: '4' }, ['b', 'c', 'e', 'f']],
  [{ startDate: '2026-11-01', endDate: '2026-11-02' }, ['a', 'b']],
  [{ minRating: '2', startDate: '2026-11-01', endDate: '2026-11-02' }, ['b']],
  [{ minRating: '5', endDate: '2026-11-03' }, []],
  [{ startDate: '2026-11-03' }, ['c']],
  [{}, ['a', 'b', 'c', 'd', 'e', 'f']],
]

test.each(cases)('filters the complete supplied dataset: %j', (overrides, expected) => {
  expect(filterReviews(rows, { ...EMPTY_FILTERS, ...overrides }).map((row) => row.id)).toEqual(
    expected,
  )
  expect(rows).toHaveLength(6)
})

test('recognizes active filters and clear state', () => {
  expect(hasFilters(EMPTY_FILTERS)).toBe(false)
  expect(hasFilters({ ...EMPTY_FILTERS, maxRating: '2' })).toBe(true)
})
