import { useMemo, useState } from 'react'
import type { ChangeEvent, FormEvent } from 'react'
import { skippedSentence } from '../lib/skipReasons'
import { importReviewCsv, previewReviewCsv, REQUIRED_FIELDS } from '../api/reviewImport'
import type { CanonicalField, ColumnMapping, ReviewCsvPreview } from '../api/reviewImport'
import { TargetError } from '../api/targets'

// S4-001: two-step import. Choose a file and preview it (detected columns, a proposed
// mapping and sample rows) without saving, adjust the mapping, then import. onFinished
// runs after any import attempt the server answered, so the workspace can reload the
// persisted ingestion status (a failed import is recorded as a failed run too).
type Props = { accessToken: string; targetId: string; onFinished: () => void }

const UNMAPPED = ''
// Human labels for the canonical fields, in the order shown. Required fields first.
const FIELD_LABELS: Record<CanonicalField, string> = {
  review_text: 'Review text',
  rating: 'Rating',
  reviewer_name: 'Reviewer name',
  review_date: 'Review date',
  source_review_id: 'Source review id',
  review_url: 'Review url',
  source_name: 'Source name',
}
const FIELD_ORDER = Object.keys(FIELD_LABELS) as CanonicalField[]

function isRequired(field: CanonicalField) {
  return (REQUIRED_FIELDS as readonly string[]).includes(field)
}

export default function ReviewCsvImport({ accessToken, targetId, onFinished }: Props) {
  const [file, setFile] = useState<File | null>(null)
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

  function onFileChange(event: ChangeEvent<HTMLInputElement>) {
    const chosen = event.target.files?.[0] ?? null
    setFile(chosen)
    reset()
  }

  async function runPreview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setSummary('')
    if (!file) {
      setError('Choose a genuine Google Maps review CSV file first.')
      return
    }
    if (file.size > 2 * 1024 * 1024) {
      setError('Choose a CSV file smaller than 2 MB.')
      return
    }
    setBusy(true)
    try {
      const result = await previewReviewCsv(accessToken, targetId, file)
      setPreview(result)
      setMapping({ ...result.proposed_mapping })
    } catch (e) {
      setError(e instanceof TargetError ? e.message : 'Unable to preview this CSV right now.')
    } finally {
      setBusy(false)
    }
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
      <h4 className="font-semibold text-slate-900">Or import supplied Google Maps reviews</h4>
      <p className="mt-1 text-sm text-slate-600">
        Upload a genuine UTF-8 CSV export, preview the columns, map them to review fields, then
        import. Only data you provide will be imported.
      </p>

      <form className="mt-3" onSubmit={(event) => void runPreview(event)}>
        <label htmlFor="review-csv" className="block text-sm font-medium text-slate-700">
          Review CSV (max 2 MB)
        </label>
        <input
          id="review-csv"
          name="file"
          type="file"
          accept=".csv,text/csv"
          className="mt-2 block w-full text-sm text-slate-600"
          disabled={busy}
          onChange={onFileChange}
        />
        <button
          type="submit"
          disabled={busy || !file}
          className="mt-3 w-full rounded-lg bg-indigo-600 px-4 py-3 text-sm font-semibold text-white disabled:opacity-60"
        >
          {busy && !preview ? 'Previewing...' : 'Preview import'}
        </button>
      </form>

      {preview && (
        <div className="mt-5" aria-busy={busy}>
          <h5 className="text-sm font-semibold text-slate-900">
            Map your columns ({preview.total_count} rows)
          </h5>
          <p className="mt-1 text-sm text-slate-600">
            Choose which column fills each review field. Review text and rating are required.
          </p>

          <div className="mt-3 grid gap-3">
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

          <div className="mt-4 overflow-x-auto">
            <table className="w-full border-collapse text-left text-sm">
              <caption className="sr-only">Sample rows from the uploaded file</caption>
              <thead>
                <tr>
                  {preview.columns.map((column) => (
                    <th
                      key={column.key}
                      className="border-b border-slate-200 px-2 py-1 font-medium"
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
                        className="border-b border-slate-100 px-2 py-1 text-slate-600"
                      >
                        {row[column.key] ?? ''}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <button
            type="button"
            disabled={busy || !canImport}
            onClick={() => void runImport()}
            className="mt-4 w-full rounded-lg bg-indigo-600 px-4 py-3 text-sm font-semibold text-white disabled:opacity-60"
          >
            {busy ? 'Importing...' : 'Import reviews'}
          </button>
        </div>
      )}

      {reusedColumn && (
        <p role="alert" className="mt-3 text-sm text-red-800">
          Each CSV column can fill only one review field. Pick a different column.
        </p>
      )}
      {summary && (
        <p
          role="status"
          className={`mt-3 text-sm ${partial ? 'text-amber-900' : 'text-green-800'}`}
        >
          {summary}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-3 text-sm text-red-800">
          {error}
        </p>
      )}
    </section>
  )
}
