// @vitest-environment jsdom
// S3-005: deleting the open analysis returns the user to their list without it.
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import Home from './Home'

const BASE = { platform: 'google_maps', created_at: '2026-11-01T00:00:00+00:00' }
const A = { ...BASE, id: 'a', name: 'Battery Barn', source_url: 'https://maps.app.goo.gl/a' }
const B = { ...BASE, id: 'b', name: 'Service Shack', source_url: 'https://maps.app.goo.gl/b' }

function reply(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

// A tiny in-memory backend: DELETE really removes the target from later list responses.
function fakeBackend(fetchMock: ReturnType<typeof vi.fn>, deleteStatus = 204) {
  let targets = [A, B]
  fetchMock.mockImplementation((url: string, init?: RequestInit) => {
    if (url === '/api/targets') return Promise.resolve(reply(200, { targets }))
    const id = /^\/api\/targets\/([^/]+)$/.exec(url)?.[1]
    const target = targets.find((t) => t.id === id)
    if (!target) return Promise.resolve(reply(404, { error: {} }))
    if (init?.method === 'DELETE') {
      if (deleteStatus === 204) targets = targets.filter((t) => t.id !== id)
      return Promise.resolve(reply(deleteStatus))
    }
    // No ingestion yet keeps the workspace to its header and details.
    return Promise.resolve(reply(200, { ...target, latest_ingestion: null }))
  })
}

let fetchMock: ReturnType<typeof vi.fn>

beforeEach(() => {
  fetchMock = vi.fn()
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

async function deleteOpenAnalysis() {
  await screen.findByRole('heading', { name: 'Battery Barn' })
  await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
  await userEvent.click(screen.getByRole('button', { name: 'Delete analysis' }))
}

test('after deleting, the app returns to the list without the deleted analysis', async () => {
  fakeBackend(fetchMock)
  renderHome()
  await deleteOpenAnalysis()

  await waitFor(() => expect(window.location.pathname).toBe('/'))
  expect((await screen.findByRole('status')).textContent).toBe('Deleted “Battery Barn”.')
  expect(await screen.findByText('Service Shack')).toBeTruthy()
  expect(screen.queryByText('Battery Barn')).toBeNull()
  expect(fetchMock).toHaveBeenCalledWith(
    '/api/targets/a',
    expect.objectContaining({ method: 'DELETE' }),
  )
})

test('opening another analysis clears the deleted notice', async () => {
  fakeBackend(fetchMock)
  renderHome()
  await deleteOpenAnalysis()
  await screen.findByText('Deleted “Battery Barn”.')

  await userEvent.click(await screen.findByText('Service Shack'))
  await screen.findByRole('heading', { name: 'Service Shack' })
  await userEvent.click(screen.getByRole('button', { name: /Back to your targets/ }))
  await screen.findByText('Service Shack')
  expect(screen.queryByText('Deleted “Battery Barn”.')).toBeNull()
})

test('a failed delete keeps the user in the workspace', async () => {
  fakeBackend(fetchMock, 500)
  renderHome()
  await deleteOpenAnalysis()

  expect((await screen.findByRole('alert')).textContent).toBe(
    'Unable to delete this analysis right now. Please try again.',
  )
  expect(window.location.pathname).toBe('/targets/a')
  expect(screen.getByRole('heading', { name: 'Battery Barn' })).toBeTruthy()
})
