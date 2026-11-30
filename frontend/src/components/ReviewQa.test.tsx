// @vitest-environment jsdom
import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ReviewQa from './ReviewQa'

function reply(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

// S3-007: the form loads saved history (GET) on mount. Answer only the question POST
// with `answer`; the history GET returns `history` (empty by default).
function askFetch(answer: Response | Error, history: unknown[] = []) {
  return vi.fn((_url: string, init?: RequestInit) => {
    if (init?.method !== 'POST') return Promise.resolve(reply(200, { questions: history }))
    return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer)
  })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

async function ask(question: string) {
  const textarea = screen.getByLabelText('Your question')
  await userEvent.type(textarea, question)
  await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
}

test('submits the question to the target and shows the answer with evidence count', async () => {
  const body = {
    status: 'answered',
    answer: 'Slow service is the top complaint.',
    review_ids: ['a', 'b'],
    reviews_considered: 50,
  }
  const fetchMock = askFetch(reply(200, body))
  vi.stubGlobal('fetch', fetchMock)
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('What complaints appear most frequently?')

  expect(await screen.findByText('Slow service is the top complaint.')).toBeTruthy()
  expect(screen.getByText('2 of 50 reviews mention this.')).toBeTruthy()
  expect(fetchMock).toHaveBeenCalledWith('/api/targets/t1/questions', {
    method: 'POST',
    headers: { Authorization: 'Bearer tok', 'Content-Type': 'application/json' },
    body: JSON.stringify({ question: 'What complaints appear most frequently?' }),
  })
})

test('does not submit a blank question', async () => {
  const fetchMock = askFetch(reply(200, {}))
  vi.stubGlobal('fetch', fetchMock)
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  expect(screen.getByRole('button', { name: 'Ask' })).toHaveProperty('disabled', true)
  await userEvent.type(screen.getByLabelText('Your question'), '   ')
  expect(screen.getByRole('button', { name: 'Ask' })).toHaveProperty('disabled', true)
  // S3-007: the only request is the saved-history load; no question is sent.
  expect(fetchMock).toHaveBeenCalledTimes(1)
  expect(fetchMock).toHaveBeenCalledWith('/api/targets/t1/questions', {
    headers: { Authorization: 'Bearer tok' },
  })
})

test('shows an out-of-scope answer without an evidence count', async () => {
  const body = {
    status: 'out_of_scope',
    answer: 'I can only answer questions about these reviews.',
    review_ids: [],
  }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask("What's the weather today?")

  expect(await screen.findByText('I can only answer questions about these reviews.')).toBeTruthy()
  expect(screen.queryByText(/Based on/)).toBeNull()
})

test('shows a generic denial for another user or unknown target', async () => {
  const body = { error: { code: 'NOT_FOUND', message: 'internal detail' } }
  vi.stubGlobal('fetch', askFetch(reply(404, body)))
  render(<ReviewQa accessToken="tok" targetId="someone-elses" />)

  await ask('Anything?')

  const alert = await screen.findByRole('alert')
  expect(alert.textContent).toContain("don't have access")
  expect(alert.textContent).not.toContain('internal detail')
})

test('rejects a malformed answer body', async () => {
  vi.stubGlobal('fetch', askFetch(reply(200, { answer: 42 })))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('Anything?')

  expect((await screen.findByRole('alert')).textContent).toContain('Unable to answer that')
})

test('reports a network failure', async () => {
  vi.stubGlobal('fetch', askFetch(new TypeError('offline')))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('Anything?')

  expect((await screen.findByRole('alert')).textContent).toContain('Unable to connect')
})

// S2-011: the evidence line says how many reviews support the answer out of how many
// were read, so a small count isn't mistaken for "only a few reviews were checked".
test.each([
  [['a'], 1, '1 of 1 review mentions this.'],
  [['a'], 12, '1 of 12 reviews mentions this.'],
  [['a', 'b', 'c'], 12, '3 of 12 reviews mention this.'],
])('evidence line for %j of %i reviews', async (reviewIds, considered, expected) => {
  const body = {
    status: 'answered',
    answer: 'Answer.',
    review_ids: reviewIds,
    reviews_considered: considered,
  }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('Anything?')

  expect(await screen.findByText(expected)).toBeTruthy()
})

test('falls back to the cited count when the total is missing', async () => {
  const body = { status: 'answered', answer: 'Answer.', review_ids: ['a', 'b'] }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('Anything?')

  expect(await screen.findByText('Based on 2 reviews.')).toBeTruthy()
})

test('shows an answer with no valid citations without an evidence line', async () => {
  const body = {
    status: 'answered',
    answer: 'Service is slow.',
    review_ids: [],
    reviews_considered: 50,
  }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('What do customers complain about?')

  expect(await screen.findByText('Service is slow.')).toBeTruthy()
  expect(screen.queryByText(/mention|Based on/)).toBeNull()
})

test('rejects an answer with an invalid reviews_considered', async () => {
  const body = { status: 'answered', answer: 'A.', review_ids: [], reviews_considered: 'many' }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('Anything?')

  expect((await screen.findByRole('alert')).textContent).toContain('Unable to answer that')
})

// S2-012: a question the reviews don't cover is answered plainly and labeled, with no
// evidence line, so it can't be read as a supported answer.
test('labels an insufficient-evidence answer and shows no evidence line', async () => {
  const body = {
    status: 'insufficient_evidence',
    answer: 'The reviews do not mention the parking lot.',
    review_ids: [],
    reviews_considered: 5,
  }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('Do customers think the parking lot is safe at night?')

  expect(await screen.findByText('The reviews do not mention the parking lot.')).toBeTruthy()
  expect(screen.getByText('Not covered by these reviews')).toBeTruthy()
  expect(screen.queryByText(/mention this|Based on/)).toBeNull()
})

test('does not label a supported answer as not covered', async () => {
  const body = {
    status: 'answered',
    answer: 'Reviewers love the chicken. The reviews do not mention parking.',
    review_ids: ['food-1'],
    reviews_considered: 5,
  }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('How is the food, and is parking easy to find?')

  expect(await screen.findByText('1 of 5 reviews mentions this.')).toBeTruthy()
  expect(screen.queryByText('Not covered by these reviews')).toBeNull()
})

// --- S3-014: view the reviews an answer is based on ------------------------------------

const MATCHING = [
  {
    id: 'a',
    text: 'We waited 40 minutes.',
    rating: 2,
    reviewer_name: 'Ana',
    review_date: '2026-10-01T00:00:00Z',
  },
  { id: 'b', text: 'Service was so slow.', rating: 1, reviewer_name: null, review_date: null },
]

test('lets the user open the reviews an answer is based on', async () => {
  const body = {
    status: 'answered',
    answer: 'Slow service is the top complaint.',
    review_ids: ['a', 'b'],
    reviews_considered: 50,
    matching_reviews: MATCHING,
  }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('What do people complain about?')

  const toggle = await screen.findByRole('button', { name: 'View the 2 matching reviews' })
  expect(toggle.getAttribute('aria-expanded')).toBe('false')
  expect(screen.queryByRole('region', { name: 'Reviews this answer is based on (2)' })).toBeNull()
  expect(
    within(screen.getByRole('region', { name: 'Supporting evidence' })).getByText(
      'We waited 40 minutes.',
    ),
  ).toBeTruthy()

  await userEvent.click(toggle)

  expect(toggle.getAttribute('aria-expanded')).toBe('true')
  const panel = screen.getByRole('region', { name: 'Reviews this answer is based on (2)' })
  expect(panel.textContent).toContain('We waited 40 minutes.')
  expect(panel.textContent).toContain('Ana')
  expect(panel.textContent).toContain('2026-10-01')
  expect(panel.textContent).toContain('Service was so slow.')
  expect(within(panel).getByRole('img', { name: '2 out of 5 stars' })).toBeTruthy()
  // Clearly distinguished from the complete review dataset.
  expect(panel.textContent).toContain('out of the 50 it read')
  expect(panel.textContent).toContain('This is not the complete review dataset')

  await userEvent.click(screen.getByRole('button', { name: 'Hide matching reviews' }))
  expect(screen.queryByRole('region', { name: 'Reviews this answer is based on (2)' })).toBeNull()
  expect(
    within(screen.getByRole('region', { name: 'Supporting evidence' })).getByText(
      'We waited 40 minutes.',
    ),
  ).toBeTruthy()
})

test('uses singular wording for one matching review', async () => {
  const body = {
    status: 'answered',
    answer: 'One reviewer mentions the wait.',
    review_ids: ['a'],
    reviews_considered: 3,
    matching_reviews: [MATCHING[0]],
  }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('Wait times?')

  await userEvent.click(await screen.findByRole('button', { name: 'View the 1 matching review' }))
  expect(screen.getByRole('region', { name: 'Reviews this answer is based on (1)' })).toBeTruthy()
})

test.each([
  ['insufficient_evidence', 'The reviews do not mention parking.'],
  ['out_of_scope', 'I can only answer questions about these reviews.'],
])('offers no matching reviews for a %s answer', async (status, answer) => {
  const body = { status, answer, review_ids: [], matching_reviews: [] }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('Parking?')

  expect(await screen.findByText(answer)).toBeTruthy()
  expect(screen.queryByRole('button', { name: /matching review/ })).toBeNull()
  expect(screen.queryByRole('region', { name: 'Supporting evidence' })).toBeNull()
})

test('offers no matching reviews when the backend sends none', async () => {
  const body = { status: 'answered', answer: 'Slow.', review_ids: ['a'], reviews_considered: 5 }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('Service?')

  expect(await screen.findByText('Slow.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: /matching review/ })).toBeNull()
  expect(screen.queryByRole('region', { name: 'Supporting evidence' })).toBeNull()
})

test('rejects an answer with malformed matching reviews', async () => {
  const body = {
    status: 'answered',
    answer: 'Slow.',
    review_ids: ['a'],
    matching_reviews: [{ id: 'a', text: 'Slow.' }],
  }
  vi.stubGlobal('fetch', askFetch(reply(200, body)))
  render(<ReviewQa accessToken="tok" targetId="t1" />)

  await ask('Service?')

  expect((await screen.findByRole('alert')).textContent).toContain('Unable to answer')
})
