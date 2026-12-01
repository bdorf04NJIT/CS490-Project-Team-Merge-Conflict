// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import DeleteAnalysis from './DeleteAnalysis'

const onDeleted = vi.fn()

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({
      ok: true,
      status: 204,
      json: async () => {
        throw new Error('a 204 response has no body')
      },
    }),
  )
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  onDeleted.mockReset()
})

function renderDelete() {
  render(
    <div>
      <button type="button">outside</button>
      <DeleteAnalysis
        accessToken="user-token"
        targetId="target-1"
        targetName="Joe Coffee"
        onDeleted={onDeleted}
      />
    </div>,
  )
}

async function openConfirm() {
  await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
  return screen.getByRole('alertdialog', { name: 'Delete “Joe Coffee”?' })
}

test('asks for confirmation before sending any request', async () => {
  renderDelete()
  const dialog = await openConfirm()
  expect(dialog.getAttribute('aria-describedby')).toBe('delete-analysis-description')
  expect(dialog.textContent).toContain(
    'This permanently removes the analysis and its saved reviews, ingestion history and Q&A history.',
  )
  expect(dialog.textContent).toContain("This can't be undone.")
  expect(dialog.textContent?.toLowerCase()).not.toContain('clear')
  expect(screen.getByRole('button', { name: 'Delete analysis' })).toBeTruthy()
  expect(fetch).not.toHaveBeenCalled()
})

test('focuses Cancel when the confirmation opens', async () => {
  renderDelete()
  await openConfirm()
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Cancel' }))
})

test('Cancel closes the confirmation without deleting', async () => {
  renderDelete()
  await openConfirm()
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(fetch).not.toHaveBeenCalled()
  expect(onDeleted).not.toHaveBeenCalled()
})

test('Escape closes the confirmation without deleting', async () => {
  renderDelete()
  await openConfirm()
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(fetch).not.toHaveBeenCalled()
})

test('clicking outside closes the confirmation without deleting', async () => {
  renderDelete()
  await openConfirm()
  await userEvent.click(screen.getByRole('button', { name: 'outside' }))
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(fetch).not.toHaveBeenCalled()
})

test('clicking the trigger again closes the confirmation', async () => {
  renderDelete()
  await openConfirm()
  await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(fetch).not.toHaveBeenCalled()
})

test('confirming sends DELETE with the bearer token and reports success', async () => {
  renderDelete()
  await openConfirm()
  await userEvent.click(screen.getByRole('button', { name: 'Delete analysis' }))

  expect(fetch).toHaveBeenCalledTimes(1)
  const [url, init] = vi.mocked(fetch).mock.calls[0]
  expect(url).toBe('/api/targets/target-1')
  expect(init?.method).toBe('DELETE')
  expect(init?.headers).toMatchObject({ Authorization: 'Bearer user-token' })
  expect(onDeleted).toHaveBeenCalledTimes(1)
  expect(screen.queryByRole('alertdialog')).toBeNull()
})

test('shows a busy state while deleting and ignores Escape meanwhile', async () => {
  let finish: (response: Response) => void = () => {}
  vi.mocked(fetch).mockReturnValue(
    new Promise<Response>((resolve) => {
      finish = resolve
    }),
  )
  renderDelete()
  await openConfirm()
  await userEvent.click(screen.getByRole('button', { name: 'Delete analysis' }))

  const busy = screen.getByRole('button', { name: 'Deleting…' }) as HTMLButtonElement
  expect(busy.disabled).toBe(true)
  expect((screen.getByRole('button', { name: 'Cancel' }) as HTMLButtonElement).disabled).toBe(true)
  expect(screen.getByRole('alertdialog').getAttribute('aria-busy')).toBe('true')
  await userEvent.keyboard('{Escape}')
  expect(screen.getByRole('alertdialog')).toBeTruthy()
  expect(onDeleted).not.toHaveBeenCalled()

  finish({ ok: true, status: 204 } as Response)
  await vi.waitFor(() => expect(onDeleted).toHaveBeenCalledTimes(1))
})

test('a 404 is shown inline and the confirmation stays open', async () => {
  vi.mocked(fetch).mockResolvedValue({
    ok: false,
    status: 404,
    json: async () => ({ error: { code: 'NOT_FOUND' } }),
  } as Response)
  renderDelete()
  await openConfirm()
  await userEvent.click(screen.getByRole('button', { name: 'Delete analysis' }))

  expect((await screen.findByRole('alert')).textContent).toBe(
    "This analysis doesn't exist or you don't have access to it.",
  )
  expect(screen.getByRole('alertdialog')).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Delete analysis' })).toBeTruthy()
  expect(onDeleted).not.toHaveBeenCalled()
})

test('an expired session is reported', async () => {
  vi.mocked(fetch).mockResolvedValue({ ok: false, status: 401 } as Response)
  renderDelete()
  await openConfirm()
  await userEvent.click(screen.getByRole('button', { name: 'Delete analysis' }))
  expect((await screen.findByRole('alert')).textContent).toBe(
    'Your session has expired. Please sign in again.',
  )
})

test('an unexpected server error uses the fallback message', async () => {
  vi.mocked(fetch).mockResolvedValue({ ok: false, status: 500 } as Response)
  renderDelete()
  await openConfirm()
  await userEvent.click(screen.getByRole('button', { name: 'Delete analysis' }))
  expect((await screen.findByRole('alert')).textContent).toBe(
    'Unable to delete this analysis right now. Please try again.',
  )
})

test('a network failure is shown inline and nothing is reported as deleted', async () => {
  vi.mocked(fetch).mockRejectedValue(new TypeError('Failed to fetch'))
  renderDelete()
  await openConfirm()
  await userEvent.click(screen.getByRole('button', { name: 'Delete analysis' }))

  expect((await screen.findByRole('alert')).textContent).toBe(
    'Unable to connect. Check your connection and try again.',
  )
  expect(screen.getByRole('alertdialog')).toBeTruthy()
  expect(onDeleted).not.toHaveBeenCalled()
})

test('closing after an error clears it', async () => {
  vi.mocked(fetch).mockResolvedValue({ ok: false, status: 500 } as Response)
  renderDelete()
  await openConfirm()
  await userEvent.click(screen.getByRole('button', { name: 'Delete analysis' }))
  await screen.findByRole('alert')
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  await openConfirm()
  expect(screen.queryByRole('alert')).toBeNull()
})
