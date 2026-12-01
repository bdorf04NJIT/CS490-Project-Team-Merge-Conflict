import { afterEach, describe, expect, it, vi } from 'vitest'
import { importReviewCsv, previewReviewCsv } from './reviewImport'
import { TargetError } from './targets'

function reply(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

const file = new File(['Review,Stars\nGreat,5\n'], 'reviews.csv', { type: 'text/csv' })

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('previewReviewCsv', () => {
  it('returns the detected columns, proposed mapping and sample rows', async () => {
    const body = {
      total_count: 1,
      columns: [{ header: 'Review', key: 'review', matched_field: 'review_text' }],
      proposed_mapping: { review_text: 'review' },
      missing_required: ['rating'],
      sample_rows: [{ review: 'Great' }],
    }
    const fetchMock = vi.fn().mockResolvedValue(reply(200, body))
    vi.stubGlobal('fetch', fetchMock)
    const result = await previewReviewCsv('tok', 't1', file)
    expect(result.columns[0].matched_field).toBe('review_text')
    expect(result.missing_required).toEqual(['rating'])
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/targets/t1/ingestions/preview')
    expect((init as RequestInit).body).toBeInstanceOf(FormData)
  })

  it('throws a TargetError with the 404 message', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(404)))
    await expect(previewReviewCsv('tok', 't1', file)).rejects.toBeInstanceOf(TargetError)
  })

  it('throws a mapped message for an unreadable file', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(422)))
    await expect(previewReviewCsv('tok', 't1', file)).rejects.toThrow(/columns|usable|read/i)
  })
})

describe('importReviewCsv', () => {
  it('sends the file and the mapping as JSON in the form body', async () => {
    const run = { status: 'succeeded', imported_count: 1, skipped_count: 0 }
    const fetchMock = vi.fn().mockResolvedValue(reply(201, { run }))
    vi.stubGlobal('fetch', fetchMock)
    const result = await importReviewCsv('tok', 't1', file, {
      review_text: 'review',
      rating: 'stars',
    })
    expect(result.imported_count).toBe(1)
    const form = (fetchMock.mock.calls[0][1] as RequestInit).body as FormData
    expect(form.get('mapping')).toBe(JSON.stringify({ review_text: 'review', rating: 'stars' }))
  })

  it('omits the mapping field when none is given', async () => {
    const run = { status: 'succeeded', imported_count: 1, skipped_count: 0 }
    const fetchMock = vi.fn().mockResolvedValue(reply(201, { run }))
    vi.stubGlobal('fetch', fetchMock)
    await importReviewCsv('tok', 't1', file)
    const form = (fetchMock.mock.calls[0][1] as RequestInit).body as FormData
    expect(form.get('mapping')).toBeNull()
  })

  it('throws a TargetError on a rejected import', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(422)))
    await expect(importReviewCsv('tok', 't1', file)).rejects.toBeInstanceOf(TargetError)
  })
})
