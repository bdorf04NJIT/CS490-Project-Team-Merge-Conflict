// @vitest-environment jsdom
import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ReviewChangeDetection from './ReviewChangeDetection'

function response(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

const previous = {
  start_month: '2026-01',
  end_month: '2026-03',
  review_count: 20,
  average_rating: 4.5,
  negative_count: 2,
  negative_share_percent: 10,
}
const current = {
  start_month: '2026-04',
  end_month: '2026-06',
  review_count: 30,
  average_rating: 3.2,
  negative_count: 9,
  negative_share_percent: 30,
}
const evidence = [
  {
    id: 'rev-2',
    window: 'current',
    rating: 2,
    review_date: '2026-06-02',
    reviewer_name: 'Customer B',
    text: 'The wait was too long.',
  },
  {
    id: 'rev-1',
    window: 'previous',
    rating: 5,
    review_date: '2026-02-02',
    reviewer_name: 'Customer A',
    text: 'Very fast service.',
  },
]
const data = {
  target_id: 'owned',
  window_months: 3,
  anchor_month: '2026-06',
  dated_review_count: 50,
  undated_review_count: 1,
  status: 'ready',
  previous,
  current,
  thresholds: {
    minimum_reviews_per_window: 5,
    rating_delta_stars: 0.5,
    negative_share_delta_percentage_points: 15,
    volume_delta_percent: 50,
    volume_delta_reviews: 5,
  },
  findings: [
    {
      kind: 'rating',
      direction: 'down',
      title: 'Average rating decreased',
      previous_value: 4.5,
      current_value: 3.2,
      delta: -1.3,
      unit: 'stars',
      evidence,
    },
  ],
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function mount(targetId = 'owned', accessToken = 'token') {
  return render(
    <ReviewChangeDetection
      accessToken={accessToken}
      targetId={targetId}
      refreshKey={0}
      targetName="Sample cafe"
    />,
  )
}

test('shows real comparison values and expandable saved evidence', async () => {
  const fetchMock = vi.fn().mockResolvedValue(response(200, data))
  vi.stubGlobal('fetch', fetchMock)
  mount()
  expect(await screen.findByText('Detected changes (1)')).toBeTruthy()
  expect(screen.getByText('Average rating decreased')).toBeTruthy()
  expect(screen.getByText(/4.50 stars previously/)).toBeTruthy()
  expect(fetchMock).toHaveBeenCalledWith('/api/targets/owned/trends/changes?window=3', {
    headers: { Authorization: 'Bearer token' },
  })
  await userEvent.click(screen.getByText('View 2 supporting saved reviews'))
  expect(screen.getByText('The wait was too long.')).toBeTruthy()
  expect(screen.getByText('Very fast service.')).toBeTruthy()
  expect(screen.getByText(/do not establish the cause/i)).toBeTruthy()
})

test('changing comparison window reloads server aggregates', async () => {
  const mock = vi.fn().mockResolvedValue(response(200, data))
  vi.stubGlobal('fetch', mock)
  mount()
  await screen.findByText('Detected changes (1)')
  await userEvent.selectOptions(screen.getByLabelText('Comparison window'), '1')
  expect(mock).toHaveBeenCalledWith('/api/targets/owned/trends/changes?window=1', {
    headers: { Authorization: 'Bearer token' },
  })
})

test('sparse windows suppress all findings and explain minimum samples', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(
      response(200, {
        ...data,
        status: 'insufficient_data',
        current: { ...current, review_count: 2 },
        findings: [],
      }),
    ),
  )
  mount()
  expect(await screen.findByText(/Insufficient comparable reviews/)).toBeTruthy()
  expect(screen.queryByText('Average rating decreased')).toBeNull()
})

test('no change and no date states are not misleading', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(200, { ...data, findings: [] })))
  const rendered = mount()
  expect(await screen.findByText(/No meaningful changes crossed/)).toBeTruthy()
  rendered.unmount()
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(
      response(200, {
        ...data,
        anchor_month: null,
        status: 'no_dated_reviews',
        previous: null,
        current: null,
        findings: [],
      }),
    ),
  )
  mount()
  expect(await screen.findByText(/No usable dated reviews/)).toBeTruthy()
})

test('denied requests never display secret server messages', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(404, { error: { message: 'SECRET' } })))
  mount()
  const alert = await screen.findByRole('alert')
  expect(alert.textContent).toContain("don't have access")
  expect(alert.textContent).not.toContain('SECRET')
})

test('retries when network fails without leaking errors', async () => {
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockRejectedValueOnce(new TypeError('offline'))
      .mockResolvedValueOnce(response(200, data)),
  )
  mount()
  expect(await screen.findByRole('alert')).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: 'Retry change detection' }))
  expect(await screen.findByText('Average rating decreased')).toBeTruthy()
})

test('target switch ignores late response and changes request token', async () => {
  let finish!: (r: Response) => void
  const pending = new Promise<Response>((resolve) => {
    finish = resolve
  })
  const fetchMock = vi
    .fn()
    .mockReturnValueOnce(pending)
    .mockResolvedValueOnce(
      response(200, {
        ...data,
        target_id: 'new',
        findings: [],
      }),
    )
  vi.stubGlobal('fetch', fetchMock)
  const { rerender } = mount('old', 'token1')
  rerender(
    <ReviewChangeDetection accessToken="token2" targetId="new" refreshKey={0} targetName="New" />,
  )
  expect(await screen.findByText(/No meaningful changes crossed/)).toBeTruthy()
  finish(response(200, data))
  await pending
  expect(screen.queryByText('Average rating decreased')).toBeNull()
  expect(fetchMock).toHaveBeenCalledWith('/api/targets/new/trends/changes?window=3', {
    headers: { Authorization: 'Bearer token2' },
  })
})

test('malformed response produces safe error and refuses unsupported evidence', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(
      response(200, {
        ...data,
        findings: [{ ...data.findings[0], evidence: [...evidence, ...evidence] }],
      }),
    ),
  )
  mount()
  expect((await screen.findByRole('alert')).textContent).toContain('Unable to load review changes')
  expect(screen.queryByText('Average rating decreased')).toBeNull()
})

test('invalid comparison window is shown as a safe validation error', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(response(400, { error: { message: 'Private backend detail' } })),
  )
  mount()
  const alert = await screen.findByRole('alert')
  expect(alert.textContent).toContain('Choose a comparison window')
  expect(alert.textContent).not.toContain('Private backend detail')
})
