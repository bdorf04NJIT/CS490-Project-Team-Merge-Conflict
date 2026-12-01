// @vitest-environment jsdom
// S3-001/S3-002: after a rename, the Switch target list shows the new name without a
// page reload, so the saved-analysis list never shows a stale name.
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import Home from './Home'

const BASE = { platform: 'google_maps', created_at: '2026-11-01T00:00:00+00:00' }
const SUMMARY = {
  review_count: 0,
  average_rating: null,
  rating_distribution: { '5': 0, '4': 0, '3': 0, '2': 0, '1': 0 },
}

function reply(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

let names: Record<'a' | 'b', string>

function target(id: 'a' | 'b') {
  return { ...BASE, id, name: names[id], source_url: `https://maps.app.goo.gl/${id}` }
}

beforeEach(() => {
  names = { a: 'Battery Barn', b: 'Service Shack' }
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      if (url === '/api/targets') {
        return Promise.resolve(reply(200, { targets: [target('a'), target('b')] }))
      }
      const match = /^\/api\/targets\/(a|b)(?:\/(\w+))?$/.exec(url)
      if (!match) return Promise.resolve(reply(404, { error: {} }))
      const id = match[1] as 'a' | 'b'
      switch (match[2]) {
        case undefined:
          if (init?.method === 'PATCH') {
            names[id] = JSON.parse(String(init.body)).name
            return Promise.resolve(reply(200, target(id)))
          }
          return Promise.resolve(reply(200, { ...target(id), latest_ingestion: null }))
        case 'summary':
          return Promise.resolve(reply(200, SUMMARY))
        case 'reviews':
          return Promise.resolve(reply(200, { reviews: [] }))
        case 'questions':
          return Promise.resolve(reply(200, { questions: [] }))
        default:
          return Promise.resolve(reply(404, { error: {} }))
      }
    }),
  )
  window.history.replaceState(null, '', '/targets/a')
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

test('renaming the open analysis updates its name in the Switch target list', async () => {
  render(<Home email="a@example.com" accessToken="tok-a" busy={false} onLogout={() => {}} />)
  const switcher = await screen.findByLabelText('Switch target')
  expect(within(switcher).getByRole('option', { name: 'Battery Barn' })).toBeTruthy()

  await userEvent.click(screen.getByRole('button', { name: 'Rename' }))
  const input = screen.getByLabelText('Analysis name')
  await userEvent.clear(input)
  await userEvent.type(input, 'Battery Barn Newark')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))

  await screen.findByRole('heading', { name: 'Battery Barn Newark' })
  const refreshed = await screen.findByLabelText('Switch target')
  expect(await within(refreshed).findByRole('option', { name: 'Battery Barn Newark' })).toBeTruthy()
  expect(within(refreshed).queryByRole('option', { name: 'Battery Barn' })).toBeNull()
  expect(within(refreshed).getByRole('option', { name: 'Service Shack' })).toBeTruthy()
})
