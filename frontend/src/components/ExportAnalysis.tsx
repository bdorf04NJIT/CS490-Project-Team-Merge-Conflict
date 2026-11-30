import { useState } from 'react'
import { exportAnalysisCsv, exportAnalysisMarkdown, TargetError } from '../api/targets'

type Props = {
  accessToken: string
  targetId: string
  kind?: 'markdown' | 'csv'
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  // Revoke after the click has been handled so the download can start.
  setTimeout(() => URL.revokeObjectURL(url), 0)
}

// S3-018: download the saved analysis as a human-readable Markdown file.
export default function ExportAnalysis({ accessToken, targetId, kind = 'markdown' }: Props) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function handleExport() {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const download = kind === 'csv' ? exportAnalysisCsv : exportAnalysisMarkdown
      const { filename, blob } = await download(accessToken, targetId)
      saveBlob(blob, filename)
    } catch (e: unknown) {
      setError(
        e instanceof TargetError
          ? e.message
          : 'Unable to export this analysis right now. Please try again.',
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="relative inline-block">
      <button
        type="button"
        className="inline-flex items-center rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 shadow-xs transition hover:bg-slate-50 focus-visible:ring-3 focus-visible:ring-indigo-500/15 disabled:opacity-60"
        disabled={busy}
        onClick={() => void handleExport()}
      >
        {busy ? 'Exporting...' : kind === 'csv' ? 'Export CSV' : 'Export Markdown'}
      </button>
      {error && (
        <p
          role="alert"
          className="absolute right-0 top-full z-10 mt-2 w-72 max-w-[calc(100vw-2rem)] rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm leading-6 text-red-800 shadow-lg"
        >
          {error}
        </p>
      )}
    </div>
  )
}
