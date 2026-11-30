import { afterEach, expect, test, vi } from 'vitest'
import { askQuestion, getQaHistory, TargetError } from './targets'

function reply(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

const ENTRY = {
  id: '1',
  question: 'How is the coffee?',
  status: 'answered',
  answer: 'Good coffee.',
  review_ids: ['r1'],
  reviews_considered: 2,
  matching_reviews: [
    { id: 'r1', text: 'Good coffee', rating: 5, reviewer_name: null, review_date: null },
  ],
  created_at: '2026-11-30T12:00:00+00:00',
}

afterEach(() => {
  vi.unstubAllGlobals()
})

test('loads the saved history of a target with the bearer token', async () => {
  const fetchMock = vi.fn().mockResolvedValue(reply(200, { questions: [ENTRY] }))
  vi.stubGlobal('fetch', fetchMock)

  await expect(getQaHistory('token', 't 1')).resolves.toEqual([ENTRY])
  expect(fetchMock).toHaveBeenCalledWith('/api/targets/t%201/questions', {
    headers: { Authorization: 'Bearer token' },
  })
})

test('maps a missing or foreign target to the not-found message', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(404)))

  await expect(getQaHistory('token', 't1')).rejects.toMatchObject({
    status: 404,
    message: "This analysis target doesn't exist or you don't have access to it.",
  })
})

test('uses a fallback message for an unexpected status', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(500)))

  await expect(getQaHistory('token', 't1')).rejects.toMatchObject({
    status: 500,
    message: 'Unable to load the question history right now. Please try again.',
  })
})

test('rejects a malformed history body', async () => {
  const withoutQuestion: Partial<typeof ENTRY> = { ...ENTRY }
  delete withoutQuestion.question
  for (const body of [{}, { questions: [withoutQuestion] }, { questions: [{ ...ENTRY, id: 1 }] }]) {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(200, body)))
    await expect(getQaHistory('token', 't1')).rejects.toBeInstanceOf(TargetError)
  }
})

test('reports a connection failure', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')))

  await expect(getQaHistory('token', 't1')).rejects.toMatchObject({
    status: 0,
    message: 'Unable to connect. Check your connection and try again.',
  })
})

test('an answer may carry its saved id and timestamp, but they must be strings', async () => {
  const answer: Partial<typeof ENTRY> = { ...ENTRY }
  delete answer.question
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(200, answer)))
  await expect(askQuestion('token', 't1', 'q')).resolves.toEqual(answer)

  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(200, { ...answer, created_at: 5 })))
  await expect(askQuestion('token', 't1', 'q')).rejects.toBeInstanceOf(TargetError)
})
