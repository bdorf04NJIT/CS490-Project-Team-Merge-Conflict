// @vitest-environment jsdom
// S3-007: reopening an analysis restores its saved Q&A history, oldest first, and new
// answers are appended after it.
import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ReviewQa from './ReviewQa'

function reply(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

function entry(id: string, question: string, answer: string, extra: object = {}) {
  return {
    id,
    question,
    status: 'answered',
    answer,
    review_ids: [],
    reviews_considered: 4,
    matching_reviews: [],
    created_at: '2026-11-30T12:00:00+00:00',
    ...extra,
  }
}

const HISTORY = [
  entry('1', 'FIRST: how long does the battery last?', 'FIRST ANSWER: about a week.'),
  entry('2', 'SECOND: is the charger included?', 'SECOND ANSWER: the reviews do not say.', {
    status: 'insufficient_evidence',
  }),
  entry('3', 'THIRD: what is the weather?', 'THIRD ANSWER: I only answer about reviews.', {
    status: 'out_of_scope',
  }),
]

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function backend(history: () => Promise<Response>, answer?: () => Promise<Response>) {
  const fetchMock = vi.fn((_url: string, init?: RequestInit) =>
    init?.method === 'POST' && answer ? answer() : history(),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function historyList() {
  return screen.getByRole('list', { name: 'Questions and answers' })
}

function entryHeadings() {
  return within(historyList())
    .getAllByRole('heading', { level: 5 })
    .map((heading) => heading.textContent)
}

async function ask(question: string) {
  await userEvent.type(screen.getByLabelText('Your question'), question)
  await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
}

test('restores saved questions and answers in the order they were asked', async () => {
  const fetchMock = backend(() => Promise.resolve(reply(200, { questions: HISTORY })))
  render(<ReviewQa accessToken="tok" targetId="t1" targetName="Battery Barn" />)

  expect(screen.getByText('Loading earlier questions...')).toBeTruthy()
  expect(await screen.findByText('FIRST ANSWER: about a week.')).toBeTruthy()
  expect(screen.queryByText('Loading earlier questions...')).toBeNull()
  expect(fetchMock).toHaveBeenCalledWith('/api/targets/t1/questions', {
    headers: { Authorization: 'Bearer tok' },
  })

  expect(entryHeadings()).toEqual(HISTORY.map((item) => item.question))
  const items = within(historyList()).getAllByRole('listitem')
  expect(items.map((item) => within(item).getByRole('article').textContent)).toEqual([
    expect.stringContaining('FIRST ANSWER'),
    expect.stringContaining('SECOND ANSWER'),
    expect.stringContaining('THIRD ANSWER'),
  ])
  // Each restored reply keeps its status label.
  expect(within(items[1]).getByText('Not covered by these reviews')).toBeTruthy()
  expect(within(items[2]).getByText('Outside the scope of these reviews')).toBeTruthy()
  // Each entry is labelled by its own question.
  expect(screen.getByRole('article', { name: HISTORY[1].question })).toBeTruthy()
  // Restored entries are not announced as new answers.
  expect(screen.queryByRole('status')).toBeNull()
})

test('an empty history shows only the question form', async () => {
  const fetchMock = backend(() => Promise.resolve(reply(200, { questions: [] })))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await waitFor(() => expect(screen.queryByText('Loading earlier questions...')).toBeNull())
  expect(fetchMock).toHaveBeenCalledTimes(1)
  expect(screen.queryByRole('list', { name: 'Questions and answers' })).toBeNull()
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByLabelText('Your question')).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Ask' })).toBeTruthy()
})

test('a new answer is appended after the restored history', async () => {
  backend(
    () => Promise.resolve(reply(200, { questions: HISTORY })),
    () =>
      Promise.resolve(
        reply(200, {
          id: '4',
          created_at: '2026-11-30T12:05:00+00:00',
          status: 'answered',
          answer: 'FOURTH ANSWER: the screen is bright.',
          review_ids: [],
          reviews_considered: 4,
        }),
      ),
  )
  render(<ReviewQa accessToken="tok" targetId="t1" />)
  await screen.findByText('THIRD ANSWER: I only answer about reviews.')

  await ask('FOURTH: how is the screen?')

  const announced = await screen.findByRole('status')
  expect(announced.textContent).toBe('FOURTH ANSWER: the screen is bright.')
  expect(entryHeadings()).toEqual([
    ...HISTORY.map((item) => item.question),
    'FOURTH: how is the screen?',
  ])
  // The form is ready for the next question.
  expect((screen.getByLabelText('Your question') as HTMLTextAreaElement).value).toBe('')
})

test('a question answered while history is loading appears once, in saved order', async () => {
  let finishHistory: (response: Response) => void = () => {}
  const pending = new Promise<Response>((resolve) => {
    finishHistory = resolve
  })
  const newEntry = entry('4', 'FOURTH: how is the screen?', 'FOURTH ANSWER: bright.')
  backend(
    () => pending,
    () => Promise.resolve(reply(200, newEntry)),
  )
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('FOURTH: how is the screen?')
  expect(await screen.findByText('FOURTH ANSWER: bright.')).toBeTruthy()

  finishHistory(reply(200, { questions: [...HISTORY, newEntry] }))
  await screen.findByText('FIRST ANSWER: about a week.')
  expect(entryHeadings()).toEqual([...HISTORY, newEntry].map((item) => item.question))
})

test('a history load failure shows an alert, can be retried, and still allows asking', async () => {
  let historyOk = false
  backend(
    () =>
      Promise.resolve(
        historyOk
          ? reply(200, { questions: HISTORY })
          : reply(500, { error: { message: 'internal detail' } }),
      ),
    () =>
      Promise.resolve(
        reply(200, {
          status: 'answered',
          answer: 'NEW ANSWER while history failed.',
          review_ids: [],
          reviews_considered: 4,
        }),
      ),
  )
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  const alert = await screen.findByRole('alert')
  expect(alert.textContent).toContain('Unable to load')
  expect(alert.textContent).not.toContain('internal detail')

  await ask('NEW: is it still usable?')
  expect(await screen.findByText('NEW ANSWER while history failed.')).toBeTruthy()

  historyOk = true
  await userEvent.click(screen.getByRole('button', { name: 'Retry loading earlier questions' }))
  expect(await screen.findByText('FIRST ANSWER: about a week.')).toBeTruthy()
  expect(screen.queryByRole('alert')).toBeNull()
  expect(entryHeadings()).toEqual([
    ...HISTORY.map((item) => item.question),
    'NEW: is it still usable?',
  ])
})

test('a restored answer shows its supporting evidence and matching reviews', async () => {
  const reviews = [
    { id: 'r1', text: 'Battery lasts a week.', rating: 5, reviewer_name: 'Ana', review_date: null },
    { id: 'r2', text: 'Charge holds for days.', rating: 4, reviewer_name: null, review_date: null },
  ]
  const restored = entry('1', 'How is the battery?', 'Reviewers praise the battery.', {
    review_ids: ['r1', 'r2'],
    reviews_considered: 10,
    matching_reviews: reviews,
  })
  backend(() => Promise.resolve(reply(200, { questions: [restored] })))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  expect(await screen.findByText('2 of 10 reviews mention this.')).toBeTruthy()
  const evidence = screen.getByRole('region', { name: 'Supporting evidence' })
  expect(within(evidence).getByText('Battery lasts a week.')).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: 'View the 2 matching reviews' }))
  const panel = screen.getByRole('region', { name: 'Reviews this answer is based on (2)' })
  expect(panel.textContent).toContain('Charge holds for days.')
})

test('each restored entry shows when it was asked', async () => {
  const dated = [
    entry('1', 'DATED: how long does the battery last?', 'DATED ANSWER.'),
    entry('2', 'NO DATE: is the charger included?', 'NO DATE ANSWER.', {
      created_at: 'not a date',
    }),
  ]
  backend(() => Promise.resolve(reply(200, { questions: dated })))
  render(<ReviewQa accessToken="tok" targetId="t1" targetName="Battery Barn" />)
  await screen.findByText('DATED ANSWER.')

  const [first, second] = within(historyList()).getAllByRole('article')
  const asked = first.querySelector('time')
  expect(asked?.getAttribute('dateTime')).toBe('2026-11-30T12:00:00+00:00')
  expect(asked?.textContent).toMatch(/^Asked Nov 30, 2026/)
  // An unreadable timestamp is left out rather than shown as "Invalid Date".
  expect(second.querySelector('time')).toBeNull()
  expect(second.textContent).not.toContain('Invalid')
})
