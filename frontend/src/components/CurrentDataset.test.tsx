// @vitest-environment jsdom
// S3-010: after a refresh, the summary names the current dataset and the refresh result
// reports reviews updated from the source.
import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ReviewSummary from './ReviewSummary'
import TargetWorkspace from '../pages/TargetWorkspace'

const SUMMARY = {
  target_id: 't1',
  review_count: 58,
  average_rating: 3.1,
  rating_distribution: { '1': 10, '2': 8, '3': 12, '4': 14, '5': 14 },
  latest_ingestion: { status: 'succeeded' },
}

function reply(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

test.each([
  [1, 'every unique review collected across 1 successful ingestion.'],
  [3, 'every unique review collected across 3 successful ingestions.'],
])('the summary describes the current dataset after %i ingestion(s)', async (runs, text) => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(reply(200, { ...SUMMARY, successful_run_count: runs })),
  )
  render(<ReviewSummary accessToken="tok" targetId="t1" refreshKey={0} />)

  const note = await screen.findByText(/^Current dataset:/)
  expect(note.textContent).toContain(text)
  expect(note.textContent).toContain('Refreshing adds new reviews and never removes saved ones.')
})

test('the note is omitted when the backend does not report ingestions', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(200, SUMMARY)))
  render(<ReviewSummary accessToken="tok" targetId="t1" refreshKey={0} />)

  await screen.findByText('Reviews ingested')
  expect(screen.queryByText(/^Current dataset:/)).toBeNull()
})

test('a refresh reports saved reviews updated from the source', async () => {
  const target = {
    id: 't1',
    name: 'Planet Fitness',
    platform: 'google_maps',
    source_url: 'https://www.google.com/maps/place/planet',
    created_at: '2026-11-01T00:00:00+00:00',
    latest_ingestion: { status: 'succeeded' },
    review_count: 58,
  }
  const refreshed = {
    target_id: 't1',
    status: 'accepted',
    run_status: 'succeeded',
    imported_count: 2,
    skipped_count: 0,
    skip_reasons: {},
    already_saved_count: 48,
    updated_count: 3,
    review_count: 60,
  }
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) =>
      Promise.resolve(
        init?.method === 'POST'
          ? reply(202, refreshed)
          : url === '/api/targets/t1'
            ? reply(200, target)
            : reply(500),
      ),
    ),
  )
  render(<TargetWorkspace accessToken="tok" targetId="t1" onBack={() => {}} />)

  await userEvent.click(await screen.findByRole('button', { name: 'Refresh reviews' }))

  expect(
    await screen.findByText(
      'Refresh complete. Added 2 new reviews. 48 reviews were already saved. 3 saved reviews were updated with changes from the source. Current dataset: 60 reviews.',
    ),
  ).toBeTruthy()
})
