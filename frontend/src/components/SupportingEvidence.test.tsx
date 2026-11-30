// @vitest-environment jsdom
import { afterEach, expect, test } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import SupportingEvidence from './SupportingEvidence'
import type { Review } from '../api/targets'

afterEach(cleanup)

function reviews(count: number): Review[] {
  return Array.from({ length: count }, (_, i) => ({
    id: `review-${i}`,
    text: `Saved excerpt ${i}`,
    rating: 4,
    reviewer_name: i === 0 ? 'Ana' : null,
    review_date: i === 0 ? '2026-11-25T00:00:00Z' : null,
  }))
}

test('renders no evidence when there are no cited records', () => {
  render(<SupportingEvidence reviews={[]} />)
  expect(screen.queryByRole('region', { name: 'Supporting evidence' })).toBeNull()
})

test.each([1, 2, 5, 8])('shows up to five actual excerpts for %i citations', (count) => {
  render(<SupportingEvidence reviews={reviews(count)} />)
  const region = within(screen.getByRole('region', { name: 'Supporting evidence' }))
  expect(region.getAllByRole('listitem')).toHaveLength(Math.min(count, 5))
  expect(region.getByText('Saved excerpt 0')).toBeTruthy()
  expect(region.getByText('Ana')).toBeTruthy()
  expect(region.getByText('2026-11-25')).toBeTruthy()
  expect(region.queryByText('Saved excerpt 5')).toBeNull()
  expect(
    region.getAllByRole('listitem').map((item) => item.querySelector('blockquote')?.textContent),
  ).toEqual(reviews(Math.min(count, 5)).map((review) => review.text))
})

test('clearly truncates long quotes rather than generating new text', () => {
  render(<SupportingEvidence reviews={[{ ...reviews(1)[0], text: 'a'.repeat(350) }]} />)
  expect(screen.getByText(`${'a'.repeat(300)}…`)).toBeTruthy()
})
