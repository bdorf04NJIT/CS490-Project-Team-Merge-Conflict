import { useCallback, useEffect, useState } from 'react'
import { deleteTarget, TargetError } from '../api/targets'
import { useDismissOnOutside } from '../hooks/useDismissOnOutside'

type Props = {
  accessToken: string
  targetId: string
  targetName: string
  // Called after the analysis is permanently deleted, so the caller can leave the
  // workspace and refresh its analysis list.
  onDeleted: () => void
}

// S3-005: permanently delete an analysis. Deleting is irreversible, so the trigger only
// opens a confirmation; nothing is sent until the user confirms "Delete analysis".
// This removes the whole analysis, which is different from clearing its Q&A history.
export default function DeleteAnalysis({ accessToken, targetId, targetName, onDeleted }: Props) {
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const close = useCallback(() => {
    if (busy) return
    setConfirming(false)
    setError('')
  }, [busy])

  const containerRef = useDismissOnOutside<HTMLDivElement>(confirming, close)

  useEffect(() => {
    if (!confirming) return
    function handleKey(event: KeyboardEvent) {
      if (event.key === 'Escape') close()
    }
    document.addEventListener('keydown', handleKey)
    return () => document.removeEventListener('keydown', handleKey)
  }, [confirming, close])

  async function confirm() {
    setError('')
    setBusy(true)
    try {
      await deleteTarget(accessToken, targetId)
      setBusy(false)
      setConfirming(false)
      onDeleted()
    } catch (e) {
      setError(
        e instanceof TargetError
          ? e.message
          : 'Unable to delete this analysis right now. Please try again.',
      )
      setBusy(false)
    }
  }

  return (
    <div className="relative inline-block" ref={containerRef}>
      <button
        type="button"
        className="inline-flex items-center rounded-lg border border-red-300 bg-white px-3 py-1.5 text-sm font-medium text-red-700 shadow-xs transition hover:bg-red-50 focus-visible:ring-3 focus-visible:ring-red-500/15"
        aria-expanded={confirming}
        aria-haspopup="dialog"
        onClick={() => (confirming ? close() : setConfirming(true))}
      >
        Delete
      </button>
      {confirming && (
        <div
          role="alertdialog"
          aria-labelledby="delete-analysis-title"
          aria-describedby="delete-analysis-description"
          aria-busy={busy}
          className="absolute right-0 top-full z-10 mt-2 w-80 max-w-[calc(100vw-2rem)] rounded-lg border border-red-200 bg-white p-3 shadow-lg"
        >
          <p id="delete-analysis-title" className="text-sm font-semibold text-slate-900">
            Delete &ldquo;{targetName}&rdquo;?
          </p>
          <p id="delete-analysis-description" className="mt-1.5 text-sm text-slate-600">
            This permanently removes the analysis and its saved reviews, ingestion history and
            Q&amp;A history. This can&apos;t be undone.
          </p>

          {error && (
            <p
              role="alert"
              className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm leading-6 text-red-800"
            >
              {error}
            </p>
          )}

          <div className="mt-3 flex gap-2">
            <button
              type="button"
              onClick={close}
              disabled={busy}
              autoFocus
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-60"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => void confirm()}
              disabled={busy}
              className="rounded-lg bg-red-600 px-3 py-1.5 text-sm font-semibold text-white shadow-xs transition hover:bg-red-700 active:bg-red-800 disabled:opacity-60"
            >
              {busy ? 'Deleting…' : 'Delete analysis'}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
