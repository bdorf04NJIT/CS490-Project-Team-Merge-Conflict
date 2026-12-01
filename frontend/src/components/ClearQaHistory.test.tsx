// @vitest-environment jsdom
// S3-008: clear an analysis's Q&A history from the Q&A panel, after confirmation.
import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ReviewQa from './ReviewQa'

const HISTORY = [
  {
    id: '1',
    question: 'How is the espresso?',
    status: 'answered',
    answer: 'Mostly praised.',
    review_ids: [],
    reviews_considered: 2,
    created_at: '2026-11-30T12:00:00+00:00',
  },
  {
    id: '2',
    question: 'How is the service?',
    status: 'answered',
    answer: 'Often slow.',
    review_ids: [],
    reviews_considered: 2,
    created_at: '2026-11-30T12:01:00+00:00',
  },
]

function reply(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

// GET history returns `history`; DELETE returns `clearReply`; POST answers a question.
function stubBackend(history: unknown[], clearReply = reply(200, { cleared: history.length })) {
  const fetchMock = vi.fn((_url: string, init?: RequestInit) => {
    if (init?.method === 'DELETE') return Promise.resolve(clearReply)
    if (init?.method === 'POST')
      return Promise.resolve(
        reply(200, { status: 'answered', answer: 'Quiet mornings.', review_ids: [], id: '3' }),
      )
    return Promise.resolve(reply(200, { questions: history }))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const deletes = (fetchMock: ReturnType<typeof vi.fn>) =>
  fetchMock.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'DELETE')

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

async function openConfirmation() {
  render(<ReviewQa accessToken="tok" targetId="t1" targetName="Planet Fitness" />)
  await screen.findByText('How is the espresso?')
  await userEvent.click(screen.getByRole('button', { name: 'Clear Q&A history' }))
  return screen.getByRole('alertdialog')
}

test('the confirmation says the analysis, reviews and summary are kept', async () => {
  const fetchMock = stubBackend(HISTORY)
  const dialog = await openConfirmation()

  expect(within(dialog).getByText('Clear Q&A history for “Planet Fitness”?')).toBeTruthy()
  expect(dialog.textContent).toContain('saved reviews and summary are kept')
  // Distinct from deleting the analysis.
  expect(within(dialog).queryByRole('button', { name: /Delete/ })).toBeNull()
  expect(deletes(fetchMock)).toEqual([]) // nothing sent until confirmed
})

test('confirming clears the history from the panel and shows a notice', async () => {
  const fetchMock = stubBackend(HISTORY)
  const dialog = await openConfirmation()

  await userEvent.click(within(dialog).getByRole('button', { name: 'Clear history' }))

  expect(
    await screen.findByText('Q&A history cleared. The saved reviews and summary are unchanged.'),
  ).toBeTruthy()
  expect(screen.queryByText('How is the espresso?')).toBeNull()
  expect(screen.queryByText('How is the service?')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Clear Q&A history' })).toBeNull()
  expect(deletes(fetchMock)).toEqual([
    ['/api/targets/t1/questions', { method: 'DELETE', headers: { Authorization: 'Bearer tok' } }],
  ])
})

test('cancelling keeps the history and sends nothing', async () => {
  const fetchMock = stubBackend(HISTORY)
  const dialog = await openConfirmation()

  await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))

  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(screen.getByText('How is the espresso?')).toBeTruthy()
  expect(deletes(fetchMock)).toEqual([])
})

test('a failed clear shows an error and keeps the history', async () => {
  stubBackend(HISTORY, reply(404, { error: {} }))
  const dialog = await openConfirmation()

  await userEvent.click(within(dialog).getByRole('button', { name: 'Clear history' }))

  expect((await within(dialog).findByRole('alert')).textContent).toContain("doesn't exist")
  expect(screen.getByText('How is the espresso?')).toBeTruthy()
})

test('the control is not offered when there is no history', async () => {
  stubBackend([])
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await screen.findByLabelText('Your question')
  await screen.findByRole('button', { name: 'Ask' })
  expect(screen.queryByRole('button', { name: 'Clear Q&A history' })).toBeNull()
})

test('new questions can be asked after clearing', async () => {
  stubBackend(HISTORY)
  const dialog = await openConfirmation()
  await userEvent.click(within(dialog).getByRole('button', { name: 'Clear history' }))
  await screen.findByText(/Q&A history cleared/)

  await userEvent.type(screen.getByLabelText('Your question'), 'Is it quiet?')
  await userEvent.click(screen.getByRole('button', { name: 'Ask' }))

  expect(await screen.findByText('Quiet mornings.')).toBeTruthy()
  expect(screen.queryByText(/Q&A history cleared/)).toBeNull()
  expect(screen.queryByText('How is the espresso?')).toBeNull()
})

test('a network failure while clearing shows a connection error', async () => {
  const fetchMock = stubBackend(HISTORY)
  fetchMock.mockImplementation((_url: string, init?: RequestInit) =>
    init?.method === 'DELETE'
      ? Promise.reject(new TypeError('Failed to fetch'))
      : Promise.resolve(reply(200, { questions: HISTORY })),
  )
  const dialog = await openConfirmation()

  await userEvent.click(within(dialog).getByRole('button', { name: 'Clear history' }))

  expect((await within(dialog).findByRole('alert')).textContent).toContain('Unable to connect')
  expect(screen.getByText('How is the espresso?')).toBeTruthy()
})
