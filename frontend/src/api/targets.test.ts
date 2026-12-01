import { afterEach, describe, expect, it, vi } from 'vitest'
import { createTarget } from './targets'

function reply(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('createTarget', () => {
  it('sends name, platform and source_url for a Google Maps analysis', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(reply(201, { id: 't1', kind: 'google_maps', source_url: 'https://x' }))
    vi.stubGlobal('fetch', fetchMock)
    await createTarget('tok', { name: 'Joe', sourceUrl: 'https://www.google.com/maps/place/Joe' })
    const body = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))
    expect(body).toEqual({
      name: 'Joe',
      platform: 'google_maps',
      source_url: 'https://www.google.com/maps/place/Joe',
    })
  })

  it('sends only name and kind for an imported analysis, with no source_url', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(reply(201, { id: 't2', kind: 'imported', source_url: null }))
    vi.stubGlobal('fetch', fetchMock)
    await createTarget('tok', { name: 'My CSV', kind: 'imported' })
    const body = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))
    expect(body).toEqual({ name: 'My CSV', kind: 'imported' })
    expect('source_url' in body).toBe(false)
  })
})
