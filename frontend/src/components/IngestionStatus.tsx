import type { IngestionState } from '../api/targets'
import { skippedSentence } from '../lib/skipReasons'

// `reviewCount` is the size of the current saved dataset, when the caller knows it.
type Props = { ingestion: IngestionState | null; reviewCount?: number }

// Ingestion runs synchronously, so a persisted run is always finished: it either
// succeeded, partially succeeded (some records skipped) or failed.
const STATES: Record<string, { label: string; tone: string }> = {
  succeeded: {
    label: 'Last ingestion succeeded',
    tone: 'border-green-200 bg-green-50 text-green-800',
  },
  partial: {
    label: 'Last ingestion partially succeeded',
    tone: 'border-amber-200 bg-amber-50 text-amber-900',
  },
  failed: {
    label: 'Last ingestion failed',
    tone: 'border-red-200 bg-red-50 text-red-800',
  },
}
const UNKNOWN_TONE = 'border-slate-200 bg-slate-50 text-slate-700'

const timeFormat = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short' })

function count(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null
}

function plural(n: number, word: string) {
  return `${n} ${word}${n === 1 ? '' : 's'}`
}

function details(ingestion: IngestionState, reviewCount?: number): string | null {
  const imported = count(ingestion.imported_count)
  const skipped = count(ingestion.skipped_count)
  const total = count(ingestion.total_count)
  // Records the backend rejected are never part of the dataset; say so explicitly.
  const skippedNote = skippedSentence(skipped, ingestion.skip_reasons, total)
  if (ingestion.status === 'failed') {
    // The backend only stores safe, user-facing failure messages.
    const reason = ingestion.message?.trim()
    // S3-012: a failed refresh never replaces saved reviews, so reassure the user that
    // the last successful dataset is still the one in use.
    const kept = count(reviewCount)
    const preserved = kept
      ? `Your previously saved ${plural(kept, 'review')} ${kept === 1 ? 'is' : 'are'} unchanged and still current.`
      : null
    return [reason, skippedNote, 'No reviews were added by this attempt.', preserved]
      .filter(Boolean)
      .join(' ')
  }
  if (imported === null) return null
  // imported_count excludes reviews that were already saved by an earlier run.
  const added = `Added ${plural(imported, 'new review')}.`
  return skippedNote ? `${added} ${skippedNote}` : added
}

function completedAt(value: unknown) {
  if (typeof value !== 'string') return null
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return null
  return (
    <time dateTime={value} className="block text-xs opacity-80">
      Finished {timeFormat.format(date)}
    </time>
  )
}

// Shows the result of the target's most recent persisted ingestion run. It reflects
// stored run state rather than guessing from whether any reviews exist.
export default function IngestionStatus({ ingestion, reviewCount }: Props) {
  if (!ingestion) {
    return (
      <p className="mt-0.5 text-slate-600">
        No reviews have been ingested yet. Start ingestion to add reviews.
      </p>
    )
  }
  const known = STATES[ingestion.status]
  const text = details(ingestion, reviewCount)
  return (
    <div
      data-status={ingestion.status}
      className={`mt-1 rounded-lg border px-4 py-3 leading-6 ${known?.tone ?? UNKNOWN_TONE}`}
    >
      <p className="font-semibold">{known?.label ?? `Last ingestion: ${ingestion.status}`}</p>
      {text && <p>{text}</p>}
      {completedAt(ingestion.completed_at)}
    </div>
  )
}
