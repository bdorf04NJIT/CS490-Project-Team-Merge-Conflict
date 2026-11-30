// @vitest-environment jsdom
import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ReviewList from './ReviewList'

const rows = [
  { id: 'a', rating: 1, text: 'One star', review_date: '2026-11-01', reviewer_name: null },
  { id: 'b', rating: 4, text: 'Four stars', review_date: '2026-11-02', reviewer_name: null },
  { id: 'c', rating: 5, text: 'Five stars', review_date: null, reviewer_name: null },
]

function response(reviews: typeof rows) {
  return { ok: true, status: 200, json: async () => ({ reviews }) }
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

test('pending selections, apply, cancel, zero results and clear are consistent', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(rows)))
  render(<ReviewList accessToken="tok" targetId="t1" refreshKey={0} />)
  await screen.findByText('One star')
  await userEvent.selectOptions(screen.getByLabelText('Minimum rating'), '4')
  expect(screen.getByText('One star')).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
  expect(screen.queryByText('One star')).toBeNull()
  expect(screen.getByText('2 of 3 reviews match')).toBeTruthy()
  await userEvent.selectOptions(screen.getByLabelText('Maximum rating'), '1')
  expect(screen.getByRole('button', { name: 'Apply filters' })).toHaveProperty('disabled', true)
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(screen.getByLabelText('Maximum rating')).toHaveProperty('value', '')
  fireEvent.change(screen.getByLabelText('Start date'), { target: { value: '2026-11-03' } })
  await userEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
  expect(screen.getByText('No reviews match the selected filters.')).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: 'Clear all' }))
  expect(screen.getByText('One star')).toBeTruthy()
  expect(screen.getByText('Five stars')).toBeTruthy()
})

test('filters the complete dataset including a match past the first API page', async () => {
  const first = Array.from({ length: 100 }, (_, i) => ({
    ...rows[0],
    id: `r${i}`,
    text: `Review ${i}`,
  }))
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValueOnce(response(first))
      .mockResolvedValueOnce(response([rows[1]])),
  )
  render(<ReviewList accessToken="tok" targetId="t1" refreshKey={0} />)
  await screen.findByRole('heading', { name: 'Saved reviews (101)' })
  await userEvent.selectOptions(screen.getByLabelText('Minimum rating'), '4')
  await userEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
  expect(screen.getByText('Four stars')).toBeTruthy()
  expect(screen.getAllByRole('listitem')).toHaveLength(1)
})

test('switching targets resets filters and never exposes old reviews after denial', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValueOnce(response(rows)).mockResolvedValueOnce({ ok: false, status: 404 }),
  )
  const { rerender } = render(<ReviewList accessToken="tok" targetId="t1" refreshKey={0} />)
  await screen.findByText('One star')
  await userEvent.selectOptions(screen.getByLabelText('Minimum rating'), '4')
  await userEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
  rerender(<ReviewList accessToken="other" targetId="t2" refreshKey={0} />)
  expect(await screen.findByRole('alert')).toBeTruthy()
  expect(screen.queryByText('Four stars')).toBeNull()
  expect(screen.queryByRole('region', { name: 'Review filters' })).toBeNull()
})

test('a permitted target switch resets the applied filter and uses only the new dataset', async () => {
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValueOnce(response(rows))
      .mockResolvedValueOnce(response([{ ...rows[0], id: 'new', text: 'New analysis review' }])),
  )
  const { rerender } = render(<ReviewList accessToken="tok" targetId="t1" refreshKey={0} />)
  await screen.findByText('One star')
  await userEvent.selectOptions(screen.getByLabelText('Minimum rating'), '4')
  await userEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
  rerender(<ReviewList accessToken="tok" targetId="t2" refreshKey={0} />)
  expect(await screen.findByText('New analysis review')).toBeTruthy()
  expect(screen.getByLabelText('Minimum rating')).toHaveProperty('value', '')
  expect(screen.queryByText('Four stars')).toBeNull()
})
