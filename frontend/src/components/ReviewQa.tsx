import { useEffect, useId, useState } from 'react'
import type { FormEvent } from 'react'
import { askQuestion, getQaHistory, TargetError } from '../api/targets'
import type { QaAnswer } from '../api/targets'
import ClearQaHistory from './ClearQaHistory'
import MatchingReviews from './MatchingReviews'
import SupportingEvidence from './SupportingEvidence'

type Props = { accessToken: string; targetId: string; targetName?: string }

/** One question and ReviewLens's reply, restored from history or asked just now. */
type QaItem = QaAnswer & { question: string; key: string }

type HistoryLoad =
  | { status: 'loading' }
  | { status: 'ready'; items: QaItem[] }
  | { status: 'error'; message: string }

const HISTORY_FALLBACK = 'Unable to load the question history right now. Please try again.'

// S2-011: say how many reviews support the answer out of how many were read, so
// "2 reviews" isn't mistaken for "only 2 reviews were looked at".
function evidenceLine({ review_ids, reviews_considered }: QaAnswer): string {
  const cited = review_ids.length
  if (reviews_considered === undefined || reviews_considered < cited) {
    return `Based on ${cited} ${cited === 1 ? 'review' : 'reviews'}.`
  }
  return `${cited} of ${reviews_considered} ${reviews_considered === 1 ? 'review' : 'reviews'} ${cited === 1 ? 'mentions' : 'mention'} this.`
}

// S2-009: a question-and-answer interaction for the active AnalysisTarget. The active
// target stays clear because this lives inside the target workspace, which already
// displays the target name and platform above it.
// S3-007: the analysis's saved Q&A history (S3-006) is restored oldest first when the
// workspace opens, and each new answer is appended after it.
// S2-019: isolate each target/session's pending requests and display state. Keying by
// target and token means a switch starts a fresh instance, so the new analysis's history
// replaces the old one and late updates from the previous instance are dropped.
export default function ReviewQa({ accessToken, targetId, targetName }: Props) {
  return (
    <ReviewQaForContext
      key={JSON.stringify([targetId, accessToken])}
      accessToken={accessToken}
      targetId={targetId}
      targetName={targetName}
    />
  )
}

function ReviewQaForContext({ accessToken, targetId, targetName }: Props) {
  const [question, setQuestion] = useState('')
  const [asking, setAsking] = useState(false)
  const [asked, setAsked] = useState<QaItem[]>([])
  const [error, setError] = useState('')
  const [history, setHistory] = useState<HistoryLoad>({ status: 'loading' })
  const [retry, setRetry] = useState(0)
  // S3-008: confirmation shown after the history is cleared.
  const [notice, setNotice] = useState('')

  useEffect(() => {
    // Ignore a response that arrives after this target/session is gone or retried.
    let cancelled = false
    getQaHistory(accessToken, targetId)
      .then((entries) => {
        if (cancelled) return
        const items = entries.map((entry) => ({ ...entry, key: `saved-${entry.id}` }))
        setHistory({ status: 'ready', items })
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setHistory({
          status: 'error',
          message: reason instanceof TargetError ? reason.message : HISTORY_FALLBACK,
        })
      })
    return () => {
      cancelled = true
    }
  }, [accessToken, targetId, retry])

  function retryHistory() {
    setHistory({ status: 'loading' })
    setRetry((value) => value + 1)
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const trimmed = question.trim()
    if (!trimmed || asking) return
    setError('')
    setNotice('')
    setAsking(true)
    try {
      const result = await askQuestion(accessToken, targetId, trimmed)
      setAsked((items) => [
        ...items,
        {
          ...result,
          question: trimmed,
          key: result.id ? `saved-${result.id}` : `new-${items.length}`,
        },
      ])
      setQuestion('')
    } catch (e: unknown) {
      setError(
        e instanceof TargetError ? e.message : 'Unable to answer that right now. Please try again.',
      )
    } finally {
      setAsking(false)
    }
  }

  // A question asked while the history was loading may also come back in that history;
  // show it once, in the position the server saved it.
  const restored = history.status === 'ready' ? history.items : []
  const restoredKeys = new Set(restored.map((item) => item.key))
  const newItems = asked.filter((item) => !restoredKeys.has(item.key))
  const items = [...restored, ...newItems]
  const newestKey = newItems.length > 0 ? newItems[newItems.length - 1].key : undefined

  return (
    <section aria-labelledby="qa-heading" className="mt-6 border-t border-slate-200 pt-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 id="qa-heading" className="font-semibold text-slate-900">
          Ask about these reviews
        </h4>
        {/* S3-008: only offered when there is saved history and no question in flight. */}
        {history.status === 'ready' && items.length > 0 && !asking && (
          <ClearQaHistory
            accessToken={accessToken}
            targetId={targetId}
            targetName={targetName}
            onCleared={() => {
              setHistory({ status: 'ready', items: [] })
              setAsked([])
              setNotice('Q&A history cleared. The saved reviews and summary are unchanged.')
            }}
          />
        )}
      </div>
      <p id="qa-help" className="mt-1 text-sm text-slate-600">
        Ask a natural-language question. ReviewLens answers only from the reviews ingested for{' '}
        {targetName ? (
          <span className="font-medium text-slate-900">{targetName}</span>
        ) : (
          'this target'
        )}
        .
      </p>

      {history.status === 'loading' && (
        <p className="mt-3 text-sm text-slate-500">Loading earlier questions...</p>
      )}
      {history.status === 'error' && (
        <div className="mt-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm leading-6 text-red-800">
          <p role="alert">{history.message}</p>
          <button
            type="button"
            onClick={retryHistory}
            className="mt-1 font-medium text-indigo-600 hover:underline"
          >
            Retry loading earlier questions
          </button>
        </div>
      )}

      {notice && (
        <p role="status" className="mt-3 text-sm text-slate-600">
          {notice}
        </p>
      )}

      {items.length > 0 && (
        <ol aria-label="Questions and answers" className="list-none">
          {items.map((item) => (
            <li key={item.key}>
              <QaEntryView entry={item} announce={!asking && item.key === newestKey} />
            </li>
          ))}
        </ol>
      )}

      <form className="mt-3" onSubmit={(event) => void submit(event)}>
        <label htmlFor="qa-question" className="block text-sm font-medium text-slate-700">
          Your question
        </label>
        <textarea
          id="qa-question"
          name="question"
          rows={3}
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          disabled={asking}
          aria-describedby="qa-help"
          placeholder="e.g. What complaints appear most frequently?"
          className="mt-2 block w-full resize-y rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-200 focus:outline-none disabled:opacity-60"
        />
        <button
          type="submit"
          disabled={asking || question.trim() === ''}
          className="mt-3 w-full rounded-lg bg-indigo-600 px-4 py-3 text-sm font-semibold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-60"
        >
          {asking ? 'Asking ReviewLens...' : 'Ask'}
        </button>
      </form>

      {asking && (
        <p role="status" className="mt-3 text-sm text-slate-500">
          ReviewLens is reading the reviews...
        </p>
      )}

      {!asking && error && (
        <p
          role="alert"
          className="mt-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm leading-6 text-red-800"
        >
          {error}
        </p>
      )}
    </section>
  )
}

const askedFormat = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short' })

/** When the question was saved, so restored history shows it came from earlier. */
function AskedAt({ value }: { value?: string }) {
  if (!value) return null
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return null
  return (
    <time dateTime={value} className="text-xs text-slate-500">
      Asked {askedFormat.format(date)}
    </time>
  )
}

/**
 * One question with ReviewLens's reply. Only the answer just received is announced
 * (`announce`); restored history is read on demand, not all at once.
 */
function QaEntryView({ entry, announce }: { entry: QaItem; announce: boolean }) {
  const headingId = useId()
  return (
    <article
      aria-labelledby={headingId}
      className="mt-4 rounded-lg border border-slate-200 p-4 text-sm"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-xs font-medium text-slate-500">You asked</p>
        <AskedAt value={entry.created_at} />
      </div>
      <h5 id={headingId} className="mt-1 font-medium whitespace-pre-wrap text-slate-900">
        {entry.question}
      </h5>
      <p className="mt-3 font-medium text-slate-700">ReviewLens answer</p>
      {/* S2-012: make it clear the reviews don't cover this, so the missing evidence
          line isn't mistaken for a bug or read as a "no". */}
      {entry.status === 'insufficient_evidence' && (
        <p className="mt-2 inline-block rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-800">
          Not covered by these reviews
        </p>
      )}
      {/* S2-015: a scope refusal (another business, another platform, or unrelated
          to these reviews) must not read like an analysis of the reviews. */}
      {entry.status === 'out_of_scope' && (
        <p className="mt-2 inline-block rounded-full border border-slate-300 bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
          Outside the scope of these reviews
        </p>
      )}
      <p
        role={announce ? 'status' : undefined}
        className="mt-2 leading-6 whitespace-pre-wrap text-slate-900"
      >
        {entry.answer}
      </p>
      {entry.status === 'answered' && entry.review_ids.length > 0 && (
        <p className="mt-3 text-xs text-slate-500">{evidenceLine(entry)}</p>
      )}
      {entry.status === 'answered' && entry.matching_reviews?.length ? (
        <>
          <SupportingEvidence reviews={entry.matching_reviews} />
          <MatchingReviews
            reviews={entry.matching_reviews}
            reviewsConsidered={entry.reviews_considered}
          />
        </>
      ) : null}
    </article>
  )
}
