// @vitest-environment jsdom
import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ReviewTrends from './ReviewTrends'

function reply(status: number, body: unknown) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

const period = (month: string, count: number, avg: number | null) => ({
  period: month,
  review_count: count,
  rating_sum: (avg ?? 0) * count,
  average_rating: avg,
  positive_count: avg && avg >= 4 ? count : 0,
  neutral_count: avg && avg >= 3 && avg < 4 ? count : 0,
  negative_count: avg && avg < 3 ? count : 0,
  positive_percent: avg && avg >= 4 ? 100 : count ? 0 : null,
  examples: count
    ? [
        {
          id: `id-${month}`,
          rating: avg ?? 3,
          text: `Review for ${month}`,
          reviewer_name: 'Demo reviewer',
          review_date: `${month}-12`,
        },
      ]
    : [],
})

const trends = {
  target_id: 'target-1',
  total_review_count: 7,
  dated_review_count: 6,
  undated_review_count: 1,
  granularity: 'month',
  periods: [period('2026-01', 2, 3), period('2026-02', 0, null), period('2026-03', 4, 4.5)],
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

test('shows real API aggregates, an empty month, and drill-down review examples', async () => {
  const fetchMock = vi.fn().mockResolvedValue(reply(200, trends))
  vi.stubGlobal('fetch', fetchMock)
  render(
    <ReviewTrends
      accessToken="secret"
      targetId="target-1"
      targetName="Sample Coffee"
      refreshKey={0}
    />,
  )
  expect(await screen.findByRole('heading', { name: 'Review trends over time' })).toBeTruthy()
  expect(screen.getByText(/based only on the 7 reviews/i)).toBeTruthy()
  expect(screen.getByText('Review for 2026-03')).toBeTruthy()
  expect(fetchMock).toHaveBeenCalledWith('/api/targets/target-1/trends', {
    headers: { Authorization: 'Bearer secret' },
  })
  await userEvent.click(screen.getByRole('button', { name: /Feb 26/ }))
  expect(screen.getByText('No saved reviews have dates in this month.')).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: /Jan 26/ }))
  expect(screen.getByText('Review for 2026-01')).toBeTruthy()
  await userEvent.click(screen.getByText('View monthly data table'))
  expect(within(screen.getByRole('table')).getAllByRole('row')).toHaveLength(4)
})

test('handles all-undated data without misleading charts', async () => {
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValue(
        reply(200, { ...trends, dated_review_count: 0, undated_review_count: 7, periods: [] }),
      ),
  )
  render(
    <ReviewTrends accessToken="s" targetId="target-1" targetName="Sample Coffee" refreshKey={0} />,
  )
  expect(await screen.findByText(/No dated reviews are available yet/)).toBeTruthy()
  expect(screen.queryByRole('img', { name: /average star rating/i })).toBeNull()
})

test('never exposes server error content when another user requests the target', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(reply(404, { error: { message: 'Private data' } })),
  )
  render(
    <ReviewTrends
      accessToken="not-owner"
      targetId="target-1"
      targetName="Sample Coffee"
      refreshKey={0}
    />,
  )
  const alert = await screen.findByRole('alert')
  expect(alert.textContent).toContain("don't have access")
  expect(alert.textContent).not.toContain('Private data')
})

test('ignores late response when switching targets and tokens', async () => {
  let resolveOld!: (response: Response) => void
  const previous = new Promise<Response>((resolve) => {
    resolveOld = resolve
  })
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockReturnValueOnce(previous)
      .mockResolvedValueOnce(
        reply(200, {
          ...trends,
          target_id: 'target-2',
          periods: [period('2026-09', 6, 4.5)],
        }),
      ),
  )
  const { rerender } = render(
    <ReviewTrends accessToken="old" targetId="target-1" targetName="Old" refreshKey={0} />,
  )
  rerender(<ReviewTrends accessToken="new" targetId="target-2" targetName="New" refreshKey={0} />)
  expect(await screen.findByText('Review for 2026-09')).toBeTruthy()
  resolveOld(reply(200, trends))
  await previous
  expect(screen.queryByText('Review for 2026-03')).toBeNull()
})

test('retries after a network error', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(reply(200, trends)),
  )
  render(<ReviewTrends accessToken="s" targetId="target-1" targetName="Demo" refreshKey={0} />)
  expect(await screen.findByRole('alert')).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: 'Retry trends' }))
  expect(await screen.findByText('Review for 2026-03')).toBeTruthy()
})

test('period controls work without changing review data and chart headings stay visible', async () => {
  const periods = Array.from({ length: 15 }, (_, i) => {
    const date = new Date(Date.UTC(2025, i, 1)).toISOString().slice(0, 7)
    return period(date, 2, i % 2 ? 4 : 3)
  })
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(
      reply(200, {
        ...trends,
        total_review_count: 30,
        dated_review_count: 30,
        undated_review_count: 0,
        periods,
      }),
    ),
  )
  render(
    <ReviewTrends accessToken="s" targetId="target-1" targetName="Sample Coffee" refreshKey={0} />,
  )
  expect(await screen.findByText('Average stars')).toBeTruthy()
  expect(screen.getByRole('img', { name: /average star rating/i })).toBeTruthy()
  const windowPicker = screen.getByLabelText('Period')
  const user = userEvent.setup()
  await user.selectOptions(windowPicker, '3')
  expect(screen.getByText('Dated reviews').parentElement?.textContent).toContain('6')
  expect(screen.getAllByRole('button', { name: /\w{3} \d{2} \(2\)/ })).toHaveLength(3)
  await user.selectOptions(windowPicker, 'all')
  expect(screen.getByText('Dated reviews').parentElement?.textContent).toContain('30')
})

test('rating chart connects adjacent months but breaks lines at missing months', async () => {
  const withGap = {
    ...trends,
    total_review_count: 6,
    dated_review_count: 6,
    undated_review_count: 0,
    periods: [
      period('2026-01', 2, 3),
      period('2026-02', 2, 4),
      period('2026-03', 0, null),
      period('2026-04', 2, 2),
    ],
  }
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(200, withGap)))
  render(<ReviewTrends accessToken="tok" targetId="target-1" targetName="Example" refreshKey={0} />)

  const chart = await screen.findByRole('img', { name: /average star rating by review month/i })
  const path = chart.querySelector('path')?.getAttribute('d') ?? ''
  expect(path.match(/\bM\b/g)).toHaveLength(2)
  expect(path.match(/\bL\b/g)).toHaveLength(1)
  expect(
    screen.getByRole('img', { name: /number of saved reviews by source review month/i }),
  ).toBeTruthy()
})
