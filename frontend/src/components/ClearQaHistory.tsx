import { useCallback, useEffect, useState } from 'react'
import { clearQaHistory, TargetError } from '../api/targets'
import { useDismissOnOutside } from '../hooks/useDismissOnOutside'

type Props = {
  accessToken: string
  targetId: string
  targetName?: string
  // Called with the number of cleared entries once the history is gone on the server.
  onCleared: (count: number) => void
}

// S3-008: clear an analysis's saved Q&A history. It can't be undone, so the trigger only
// opens a confirmation; nothing is sent until the user confirms. It follows the Delete
// analysis pattern (S3-005) but is worded and styled so the two can't be confused:
// clearing keeps the analysis, its source, saved reviews and summary.
export default function ClearQaHistory({ accessToken, targetId, targetName, onCleared }: Props) {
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
      const count = await clearQaHistory(accessToken, targetId)
      setBusy(false)
      setConfirming(false)
      onCleared(count)
    } catch (e) {
      setError(
        e instanceof TargetError
          ? e.message
          : 'Unable to clear the question history right now. Please try again.',
      )
      setBusy(false)
    }
  }

  return (
    <div className="relative inline-block" ref={containerRef}>
      <button
        type="button"
        className="inline-flex items-center rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 shadow-xs transition hover:bg-slate-50 focus-visible:ring-3 focus-visible:ring-indigo-500/15"
        aria-expanded={confirming}
        aria-haspopup="dialog"
        onClick={() => (confirming ? close() : setConfirming(true))}
      >
        Clear Q&amp;A history
      </button>
      {confirming && (
        <div
          role="alertdialog"
          aria-labelledby="clear-history-title"
          aria-describedby="clear-history-description"
          aria-busy={busy}
          className="absolute right-0 top-full z-10 mt-2 w-80 max-w-[calc(100vw-2rem)] rounded-lg border border-slate-200 bg-white p-3 shadow-lg"
        >
          <p id="clear-history-title" className="text-sm font-semibold text-slate-900">
            Clear Q&amp;A history{targetName ? ` for “${targetName}”` : ''}?
          </p>
          <p id="clear-history-description" className="mt-1.5 text-sm text-slate-600">
            This removes the saved questions and answers for this analysis. The analysis, its
            source, saved reviews and summary are kept. This can&apos;t be undone.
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
              className="rounded-lg bg-slate-800 px-3 py-1.5 text-sm font-semibold text-white shadow-xs transition hover:bg-slate-900 disabled:opacity-60"
            >
              {busy ? 'Clearing…' : 'Clear history'}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
