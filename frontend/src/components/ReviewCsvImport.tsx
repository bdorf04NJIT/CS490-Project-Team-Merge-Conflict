import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ChangeEvent } from 'react'
import { skippedSentence } from '../lib/skipReasons'
import { importReviewCsv, previewReviewCsv, REQUIRED_FIELDS } from '../api/reviewImport'
import type { CanonicalField, ColumnMapping, ReviewCsvPreview } from '../api/reviewImport'
import { TargetError } from '../api/targets'
import { useDismissOnOutside } from '../hooks/useDismissOnOutside'

// S4-001: two-step import. Choose a file and preview it (detected columns, a proposed
// mapping and sample rows) without saving, adjust the mapping, then import. onFinished
// runs after any import attempt the server answered, so the workspace can reload the
// persisted ingestion status (a failed import is recorded as a failed run too).
type Props = { accessToken: string; targetId: string; onFinished: () => void }

const UNMAPPED = ''
// The fields a hand-made review CSV actually needs. Review text and rating are required;
// reviewer name and date are optional. The import API accepts other columns (e.g. a source
// id or URL) if present, but we don't ask the user to map them.
const FIELD_LABELS: Record<string, string> = {
  review_text: 'Review text',
  rating: 'Rating',
  reviewer_name: 'Reviewer name',
  review_date: 'Review date',
}
const FIELD_ORDER = Object.keys(FIELD_LABELS) as CanonicalField[]

function isRequired(field: CanonicalField) {
  return (REQUIRED_FIELDS as readonly string[]).includes(field)
}

export default function ReviewCsvImport({ accessToken, targetId, onFinished }: Props) {
  const [file, setFile] = useState<File | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [preview, setPreview] = useState<ReviewCsvPreview | null>(null)
  const [mapping, setMapping] = useState<ColumnMapping>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [summary, setSummary] = useState('')
  const [partial, setPartial] = useState(false)

  // A column is reused if two fields point at it; the import is blocked until it's fixed.
  const reusedColumn = useMemo(() => {
    const used = Object.values(mapping).filter(Boolean)
    return used.length !== new Set(used).size
  }, [mapping])
  const requiredMapped = REQUIRED_FIELDS.every((field) => mapping[field])
  const canImport = Boolean(preview) && requiredMapped && !reusedColumn

  function reset() {
    setPreview(null)
    setMapping({})
    setSummary('')
    setError('')
    setPartial(false)
  }

  // Closing the mapping modal discards the in-progress selection. Blocked while a request
  // is in flight so a close can't race an import.
  const closeModal = useCallback(() => {
    if (busy) return
    setPreview(null)
    setMapping({})
    setError('')
    setFile(null)
    if (fileInputRef.current) fileInputRef.current.value = ''
  }, [busy])

  const modalRef = useDismissOnOutside<HTMLDivElement>(preview !== null, closeModal)

  useEffect(() => {
    if (preview === null) return
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') closeModal()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [preview, closeModal])

  async function previewFile(chosen: File) {
    setError('')
    setSummary('')
    if (chosen.size > 2 * 1024 * 1024) {
      setError('Choose a CSV file smaller than 2 MB.')
      return
    }
    setBusy(true)
    try {
      const result = await previewReviewCsv(accessToken, targetId, chosen)
      setPreview(result)
      // Keep only the fields we expose in the UI, so the submitted mapping matches what
      // the user can see and edit.
      const proposed: ColumnMapping = {}
      for (const field of FIELD_ORDER) {
        const column = result.proposed_mapping[field]
        if (column) proposed[field] = column
      }
      setMapping(proposed)
    } catch (e) {
      setError(e instanceof TargetError ? e.message : 'Unable to preview this CSV right now.')
    } finally {
      setBusy(false)
    }
  }

  // Choosing a file immediately reads it and shows the column mapping; there is no
  // separate "preview" step for the user to discover.
  function onFileChange(event: ChangeEvent<HTMLInputElement>) {
    const chosen = event.target.files?.[0] ?? null
    setFile(chosen)
    reset()
    if (chosen) void previewFile(chosen)
  }

  function setField(field: CanonicalField, columnKey: string) {
    setMapping((prev) => {
      const next = { ...prev }
      if (columnKey === UNMAPPED) delete next[field]
      else next[field] = columnKey
      return next
    })
  }

  async function runImport() {
    if (!file || !canImport) return
    setBusy(true)
    setError('')
    setSummary('')
    try {
      const run = await importReviewCsv(accessToken, targetId, file, mapping)
      setPartial(run.status === 'partial')
      const skipped = skippedSentence(run.skipped_count, run.skip_reasons)
      setSummary(`Imported ${run.imported_count} reviews.${skipped ? ` ${skipped}` : ''}`)
      setPreview(null)
      setFile(null)
      onFinished()
    } catch (e) {
      setError(
        e instanceof TargetError
          ? e.message
          : 'Unable to import reviews right now. Please try again.',
      )
      // The server records a failed run for rejected imports, so reload the persisted
      // status. Skip it when the request never arrived or the session has expired.
      if (e instanceof TargetError && e.status !== 0 && e.status !== 401) onFinished()
    } finally {
      setBusy(false)
    }
  }

  return (
    <section
      aria-label="Import supplied review data"
      className="mt-6 border-t border-slate-200 pt-5"
    >
      <h4 className="font-semibold text-slate-900">Import reviews from a CSV</h4>
      <p className="mt-1 text-sm text-slate-600">
        Upload a UTF-8 CSV of reviews, preview the columns, map them to review fields, then import.
        Only data you provide will be imported.
      </p>

      <div className="mt-3" aria-busy={busy}>
        <label htmlFor="review-csv" className="block text-sm font-medium text-slate-700">
          Review CSV (max 2 MB)
        </label>
        <input
          ref={fileInputRef}
          id="review-csv"
          name="file"
          type="file"
          accept=".csv,text/csv"
          className="sr-only"
          disabled={busy}
          onChange={onFileChange}
        />
        <button
          type="button"
          disabled={busy}
          onClick={() => fileInputRef.current?.click()}
          className="mt-2 w-full rounded-lg bg-indigo-600 px-4 py-3 text-sm font-semibold text-white disabled:opacity-60"
        >
          {busy && !preview ? 'Reading CSV...' : file ? 'Choose a different CSV' : 'Import CSV'}
        </button>
        {file && <p className="mt-2 text-sm text-slate-600">Selected: {file.name}</p>}
      </div>

      {preview && (
        <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-900/50 p-4 sm:items-center">
          <div
            ref={modalRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="csv-map-title"
            aria-busy={busy}
            className="my-8 w-full max-w-2xl rounded-xl bg-white p-6 shadow-xl"
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <h5 id="csv-map-title" className="text-lg font-semibold text-slate-900">
                  Map your columns
                </h5>
                <p className="mt-1 text-sm text-slate-600">
                  {preview.total_count} rows found. Choose which column fills each review field.
                  Review text and rating are required.
                </p>
              </div>
              <button
                type="button"
                onClick={closeModal}
                disabled={busy}
                aria-label="Close"
                className="rounded-lg p-1 text-2xl leading-none text-slate-400 hover:text-slate-700 disabled:opacity-60"
              >
                &times;
              </button>
            </div>

            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              {FIELD_ORDER.map((field) => (
                <div key={field} className="flex flex-col gap-1">
                  <label htmlFor={`map-${field}`} className="text-sm font-medium text-slate-700">
                    {FIELD_LABELS[field]} {isRequired(field) ? '(required)' : '(optional)'}
                  </label>
                  <select
                    id={`map-${field}`}
                    value={mapping[field] ?? UNMAPPED}
                    disabled={busy}
                    onChange={(event) => setField(field, event.target.value)}
                    className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
                  >
                    <option value={UNMAPPED}>Not mapped</option>
                    {preview.columns.map((column) => (
                      <option key={column.key} value={column.key}>
                        {column.header}
                      </option>
                    ))}
                  </select>
                </div>
              ))}
            </div>

            <p className="mt-5 text-sm font-medium text-slate-700">Preview</p>
            <div className="mt-2 max-h-56 overflow-auto rounded-lg border border-slate-200">
              <table className="w-full border-collapse text-left text-sm">
                <caption className="sr-only">Sample rows from the uploaded file</caption>
                <thead className="bg-slate-50">
                  <tr>
                    {preview.columns.map((column) => (
                      <th
                        key={column.key}
                        className="border-b border-slate-200 px-3 py-2 font-medium whitespace-nowrap"
                      >
                        {column.header}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {preview.sample_rows.map((row, index) => (
                    <tr key={index}>
                      {preview.columns.map((column) => (
                        <td
                          key={column.key}
                          className="border-b border-slate-100 px-3 py-2 text-slate-600"
                        >
                          {row[column.key] ?? ''}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {reusedColumn && (
              <p role="alert" className="mt-3 text-sm text-red-800">
                Each CSV column can fill only one review field. Pick a different column.
              </p>
            )}
            {error && (
              <p role="alert" className="mt-3 text-sm text-red-800">
                {error}
              </p>
            )}

            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={closeModal}
                disabled={busy}
                className="rounded-lg border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-60"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={busy || !canImport}
                onClick={() => void runImport()}
                className="rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-60"
              >
                {busy ? 'Importing...' : 'Import reviews'}
              </button>
            </div>
            {!requiredMapped && !reusedColumn && (
              <p className="mt-2 text-right text-sm text-slate-500">
                Choose a column for review text and rating to import.
              </p>
            )}
          </div>
        </div>
      )}

      {summary && (
        <p
          role="status"
          className={`mt-3 text-sm ${partial ? 'text-amber-900' : 'text-green-800'}`}
        >
          {summary}
        </p>
      )}
      {error && !preview && (
        <p role="alert" className="mt-3 text-sm text-red-800">
          {error}
        </p>
      )}
    </section>
  )
}
