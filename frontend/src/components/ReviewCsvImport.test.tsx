// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ReviewCsvImport from './ReviewCsvImport'

function reply(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

const PREVIEW = {
  total_count: 2,
  columns: [
    { header: 'Review', key: 'review', matched_field: 'review_text' },
    { header: 'Stars', key: 'stars', matched_field: 'rating' },
    { header: 'Who', key: 'who', matched_field: null },
  ],
  proposed_mapping: { review_text: 'review', rating: 'stars' },
  missing_required: [],
  sample_rows: [{ review: 'Great coffee', stars: '5', who: 'Alice' }],
}

function sampleFile() {
  return new File(['Review,Stars,Who\nGreat coffee,5,Alice\n'], 'reviews.csv', {
    type: 'text/csv',
  })
}

async function choosePreview(previewBody: unknown = PREVIEW, status = 200) {
  const fetchMock = vi.fn().mockResolvedValueOnce(reply(status, previewBody))
  vi.stubGlobal('fetch', fetchMock)
  const onFinished = vi.fn()
  render(<ReviewCsvImport accessToken="tok" targetId="t1" onFinished={onFinished} />)
  // Choosing a file runs the preview automatically; no separate button click is needed.
  await userEvent.upload(screen.getByLabelText(/Review CSV/), sampleFile())
  return { fetchMock, onFinished }
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('ReviewCsvImport preview', () => {
  it('shows the mapping in a modal dialog after a file is chosen', async () => {
    await choosePreview()
    const dialog = await screen.findByRole('dialog')
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    // The mapping controls live inside the dialog.
    expect(within(dialog).getByLabelText(/review text/i)).toBeTruthy()
    expect(within(dialog).getByRole('button', { name: 'Import reviews' })).toBeTruthy()
  })

  it('closes the modal with Cancel without importing', async () => {
    const { fetchMock } = await choosePreview()
    await screen.findByRole('dialog')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    // Only the preview request was made; nothing was imported.
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('shows detected columns, the auto-matched field, and a sample row', async () => {
    await choosePreview()
    const table = await screen.findByRole('table')
    expect(within(table).getByText('Review')).toBeTruthy()
    expect(within(table).getByText('Great coffee')).toBeTruthy()
    // review_text is auto-mapped to the Review column.
    const textSelect = screen.getByLabelText(/review text/i) as HTMLSelectElement
    expect(textSelect.value).toBe('review')
  })

  it('enables Import reviews once review text and rating are mapped', async () => {
    await choosePreview()
    const importButton = await screen.findByRole('button', { name: 'Import reviews' })
    expect(importButton.hasAttribute('disabled')).toBe(false)
  })

  it('keeps Import reviews disabled when a required field is unmapped', async () => {
    await choosePreview({
      ...PREVIEW,
      columns: [
        { header: 'Review', key: 'review', matched_field: 'review_text' },
        { header: 'Who', key: 'who', matched_field: null },
      ],
      proposed_mapping: { review_text: 'review' },
      missing_required: ['rating'],
    })
    const importButton = await screen.findByRole('button', { name: 'Import reviews' })
    expect(importButton.hasAttribute('disabled')).toBe(true)
  })

  it('shows an error when the preview request fails', async () => {
    await choosePreview({}, 404)
    expect((await screen.findByRole('alert')).textContent).toMatch(/does not exist|access/i)
  })
})

describe('ReviewCsvImport import', () => {
  it('imports with the confirmed mapping and confirms success in green', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, PREVIEW))
      .mockResolvedValueOnce(
        reply(201, { run: { status: 'succeeded', imported_count: 2, skipped_count: 0 } }),
      )
    vi.stubGlobal('fetch', fetchMock)
    const onFinished = vi.fn()
    render(<ReviewCsvImport accessToken="tok" targetId="t1" onFinished={onFinished} />)
    await userEvent.upload(screen.getByLabelText(/Review CSV/), sampleFile())
    await userEvent.click(await screen.findByRole('button', { name: 'Import reviews' }))

    const notice = await screen.findByRole('status')
    expect(notice.textContent).toBe('Imported 2 reviews.')
    expect(notice.className).toContain('text-green-800')
    expect(onFinished).toHaveBeenCalledOnce()
    // The second call is the import, carrying the mapping.
    const importForm = fetchMock.mock.calls[1][1].body as FormData
    expect(importForm.get('mapping')).toBe(
      JSON.stringify({ review_text: 'review', rating: 'stars' }),
    )
  })

  it('shows a partial import in amber', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, PREVIEW))
      .mockResolvedValueOnce(
        reply(201, {
          run: {
            status: 'partial',
            imported_count: 2,
            skipped_count: 1,
            skip_reasons: { invalid_rating: 1 },
          },
        }),
      )
    vi.stubGlobal('fetch', fetchMock)
    render(<ReviewCsvImport accessToken="tok" targetId="t1" onFinished={vi.fn()} />)
    await userEvent.upload(screen.getByLabelText(/Review CSV/), sampleFile())
    await userEvent.click(await screen.findByRole('button', { name: 'Import reviews' }))

    const notice = await screen.findByRole('status')
    expect(notice.textContent).toContain('Imported 2 reviews.')
    expect(notice.textContent).toContain('missing or invalid rating')
    expect(notice.className).toContain('text-amber-900')
  })

  it('refreshes the workspace after a rejected import', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, PREVIEW))
      .mockResolvedValueOnce(reply(422))
    vi.stubGlobal('fetch', fetchMock)
    const onFinished = vi.fn()
    render(<ReviewCsvImport accessToken="tok" targetId="t1" onFinished={onFinished} />)
    await userEvent.upload(screen.getByLabelText(/Review CSV/), sampleFile())
    await userEvent.click(await screen.findByRole('button', { name: 'Import reviews' }))

    expect((await screen.findByRole('alert')).textContent).toMatch(/usable/i)
    expect(onFinished).toHaveBeenCalledOnce()
  })

  it('rejects reusing one column for two fields', async () => {
    await choosePreview()
    // Point reviewer name at the same column as review text.
    const reviewerSelect = await screen.findByLabelText(/reviewer name/i)
    await userEvent.selectOptions(reviewerSelect, 'review')
    const importButton = screen.getByRole('button', { name: 'Import reviews' })
    expect(importButton.hasAttribute('disabled')).toBe(true)
    expect(screen.getByRole('alert').textContent).toMatch(/one review field|only one/i)
  })
})
