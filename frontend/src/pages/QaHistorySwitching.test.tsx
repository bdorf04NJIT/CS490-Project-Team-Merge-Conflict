// @vitest-environment jsdom
// S3-007: the visible Q&A history always belongs to the active analysis. Switching
// replaces it with the newly selected analysis's history, and a late history response
// for the previous analysis is never shown.
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import Home from './Home'

const BASE = { platform: 'google_maps', created_at: '2026-11-01T00:00:00+00:00' }
const A = { ...BASE, id: 'a', name: 'Battery Barn', source_url: 'https://maps.app.goo.gl/a' }
const B = { ...BASE, id: 'b', name: 'Service Shack', source_url: 'https://maps.app.goo.gl/b' }
const SUMMARY = {
  review_count: 3,
  average_rating: 4,
  rating_distribution: { '5': 1, '4': 1, '3': 1, '2': 0, '1': 0 },
}

function saved(id: string, question: string, answer: string) {
  return {
    id,
    question,
    status: 'answered',
    answer,
    review_ids: [],
    reviews_considered: 3,
    matching_reviews: [],
    created_at: '2026-11-30T12:00:00+00:00',
  }
}

const HISTORY = {
  a: [
    saved('1', 'BATTERY Q1: how long does a charge last?', 'BATTERY A1: about a week.'),
    saved('3', 'BATTERY Q2: does it overheat?', 'BATTERY A2: no reports of overheating.'),
  ],
  b: [saved('2', 'SERVICE Q1: are the staff helpful?', 'SERVICE A1: staff are friendly.')],
}

function reply(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

let fetchMock: ReturnType<typeof vi.fn>
// When set, history requests for that target wait until the test releases them.
let holdHistory: { id: 'a' | 'b'; release?: () => void } | null = null

beforeEach(() => {
  holdHistory = null
  fetchMock = vi.fn((url: string, init?: RequestInit) => {
    if (url === '/api/targets') return Promise.resolve(reply(200, { targets: [A, B] }))
    const match = /^\/api\/targets\/(a|b)(?:\/(\w+))?$/.exec(url)
    if (!match) return Promise.resolve(reply(404, { error: {} }))
    const id = match[1] as 'a' | 'b'
    const target = id === 'a' ? A : B
    switch (match[2]) {
      case undefined:
        return Promise.resolve(reply(200, { ...target, latest_ingestion: { status: 'succeeded' } }))
      case 'summary':
        return Promise.resolve(reply(200, SUMMARY))
      case 'reviews':
        return Promise.resolve(reply(200, { reviews: [] }))
      case 'questions': {
        const history = () => reply(200, { questions: HISTORY[id] })
        if (init?.method === 'POST') return Promise.resolve(reply(500, { error: {} }))
        if (holdHistory?.id === id) {
          const hold = holdHistory
          holdHistory = null
          return new Promise<Response>((resolve) => {
            hold.release = () => resolve(history())
          })
        }
        return Promise.resolve(history())
      }
      default:
        return Promise.resolve(reply(404, { error: {} }))
    }
  })
  vi.stubGlobal('fetch', fetchMock)
  window.history.replaceState(null, '', '/targets/a')
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

function renderHome() {
  render(<Home email="a@example.com" accessToken="tok-a" busy={false} onLogout={() => {}} />)
}

function visibleQuestions() {
  const list = screen.queryByRole('list', { name: 'Questions and answers' })
  if (!list) return []
  return within(list)
    .getAllByRole('heading', { level: 5 })
    .map((heading) => heading.textContent)
}

async function switchTo(id: 'a' | 'b', name: string) {
  await userEvent.selectOptions(await screen.findByLabelText('Switch target'), id)
  await screen.findByRole('heading', { name })
}

test('A -> B shows only B history, and A -> B -> A restores A history', async () => {
  renderHome()
  await screen.findByRole('heading', { name: 'Battery Barn' })
  expect(await screen.findByText('BATTERY A2: no reports of overheating.')).toBeTruthy()
  expect(visibleQuestions()).toEqual(HISTORY.a.map((item) => item.question))

  await switchTo('b', 'Service Shack')
  expect(await screen.findByText('SERVICE A1: staff are friendly.')).toBeTruthy()
  expect(visibleQuestions()).toEqual(HISTORY.b.map((item) => item.question))
  expect(screen.queryByText(/BATTERY/)).toBeNull()

  await switchTo('a', 'Battery Barn')
  expect(await screen.findByText('BATTERY A1: about a week.')).toBeTruthy()
  expect(visibleQuestions()).toEqual(HISTORY.a.map((item) => item.question))
  expect(screen.queryByText(/SERVICE/)).toBeNull()

  const historyCalls = fetchMock.mock.calls
    .filter(([url, init]) => String(url).endsWith('/questions') && !init?.method)
    .map(([url]) => url)
  expect(historyCalls).toEqual([
    '/api/targets/a/questions',
    '/api/targets/b/questions',
    '/api/targets/a/questions',
  ])
})

test('a late history response for A that arrives after switching to B is not shown', async () => {
  const held: { id: 'a' | 'b'; release?: () => void } = { id: 'a' }
  holdHistory = held
  renderHome()
  await screen.findByRole('heading', { name: 'Battery Barn' })
  await waitFor(() => expect(held.release).toBeDefined())
  expect(screen.getByText('Loading earlier questions...')).toBeTruthy()

  await switchTo('b', 'Service Shack')
  expect(await screen.findByText('SERVICE A1: staff are friendly.')).toBeTruthy()

  await act(async () => held.release!())

  expect(screen.queryByText(/BATTERY/)).toBeNull()
  expect(visibleQuestions()).toEqual(HISTORY.b.map((item) => item.question))
})
