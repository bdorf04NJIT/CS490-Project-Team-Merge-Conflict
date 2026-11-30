// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ExportAnalysis from './ExportAnalysis'
import { attachmentFilename } from '../api/targets'

const markdown = new Blob(['# Blue Bottle Mint Plaza\n'], { type: 'text/markdown' })
let clicked: { href: string; download: string }[] = []

function okResponse(disposition: string | null) {
  return {
    ok: true,
    status: 200,
    headers: new Headers(disposition ? { 'Content-Disposition': disposition } : {}),
    blob: async () => markdown,
  }
}

beforeEach(() => {
  clicked = []
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValue(okResponse('attachment; filename="blue-bottle-mint-plaza-analysis.md"')),
  )
  URL.createObjectURL = vi.fn(() => 'blob:export-1')
  URL.revokeObjectURL = vi.fn()
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    clicked.push({ href: this.href, download: this.download })
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function renderButton() {
  render(<ExportAnalysis accessToken="user-token" targetId="target 1" />)
  return screen.getByRole('button', { name: 'Export Markdown' })
}

test('downloads the owned analysis under the server filename', async () => {
  await userEvent.click(renderButton())

  expect(fetch).toHaveBeenCalledWith('/api/targets/target%201/exports/markdown', {
    headers: { Authorization: 'Bearer user-token' },
  })
  expect(URL.createObjectURL).toHaveBeenCalledWith(markdown)
  expect(clicked).toEqual([
    { href: 'blob:export-1', download: 'blue-bottle-mint-plaza-analysis.md' },
  ])
  expect(screen.queryByRole('alert')).toBeNull()
  expect(
    (screen.getByRole('button', { name: 'Export Markdown' }) as HTMLButtonElement).disabled,
  ).toBe(false)
})

test('shows an access error and downloads nothing for a denied analysis', async () => {
  vi.mocked(fetch).mockResolvedValue({ ok: false, status: 404 } as Response)

  await userEvent.click(renderButton())

  expect((await screen.findByRole('alert')).textContent).toBe(
    "This analysis doesn't exist or you don't have access to it.",
  )
  expect(clicked).toEqual([])
  expect(URL.createObjectURL).not.toHaveBeenCalled()
})

test('shows a connection error when the request never arrives', async () => {
  vi.mocked(fetch).mockRejectedValue(new TypeError('network'))

  await userEvent.click(renderButton())

  expect((await screen.findByRole('alert')).textContent).toContain('Unable to connect.')
  expect(clicked).toEqual([])
})

test('falls back to a descriptive name when the header is missing', async () => {
  vi.mocked(fetch).mockResolvedValue(okResponse(null) as unknown as Response)

  await userEvent.click(renderButton())

  expect(clicked[0]?.download).toBe('reviewlens-analysis.md')
})

test('downloads CSV using the owned target endpoint and server filename', async () => {
  vi.mocked(fetch).mockResolvedValue(
    okResponse('attachment; filename="blue-bottle-reviews.csv"') as unknown as Response,
  )
  render(<ExportAnalysis accessToken="user-token" targetId="target 1" kind="csv" />)
  await userEvent.click(screen.getByRole('button', { name: 'Export CSV' }))
  expect(fetch).toHaveBeenCalledWith('/api/targets/target%201/exports/csv', {
    headers: { Authorization: 'Bearer user-token' },
  })
  expect(clicked[0]?.download).toBe('blue-bottle-reviews.csv')
})

test('CSV falls back to a descriptive filename and denies foreign targets', async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(okResponse(null) as unknown as Response)
    .mockResolvedValueOnce({ ok: false, status: 404 } as Response)
  render(<ExportAnalysis accessToken="user-token" targetId="target 1" kind="csv" />)
  await userEvent.click(screen.getByRole('button', { name: 'Export CSV' }))
  expect(clicked[0]?.download).toBe('reviewlens-reviews.csv')
  await userEvent.click(screen.getByRole('button', { name: 'Export CSV' }))
  expect(await screen.findByRole('alert')).toBeTruthy()
  expect(clicked).toHaveLength(1)
})

test('attachmentFilename strips unsafe characters', () => {
  expect(attachmentFilename('attachment; filename="../evil/name.md"', 'x.md')).toBe('..evilname.md')
  expect(attachmentFilename('attachment', 'x.md')).toBe('x.md')
  expect(attachmentFilename(null, 'x.md')).toBe('x.md')
})
