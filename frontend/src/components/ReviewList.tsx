import { useEffect, useState } from 'react'
import { listReviews, TargetError } from '../api/targets'
import type { Review } from '../api/targets'
import Stars from './Stars'
import ReviewFilters from './ReviewFilters'
import { EMPTY_FILTERS, filterReviews, hasFilters } from '../lib/reviewFilters'
import type { ReviewFilters as Filters } from '../lib/reviewFilters'

type Props = { accessToken: string; targetId: string; refreshKey: number }
type Result = { reviews: Review[]; error: string }

const PREVIEW = 5
const PAGE_LIMIT = 100

// Remount the browsing state for every target/session/refresh context.
export default function ReviewList(props: Props) {
  return (
    <ReviewListForContext
      key={JSON.stringify([props.targetId, props.accessToken, props.refreshKey])}
      {...props}
    />
  )
}

function ReviewListForContext({ accessToken, targetId }: Props) {
  const [result, setResult] = useState<Result | null>(null)
  const [visible, setVisible] = useState(PREVIEW)
  const [attempt, setAttempt] = useState(0)
  const [applied, setApplied] = useState<Filters>(EMPTY_FILTERS)

  useEffect(() => {
    let cancelled = false
    async function load() {
      try {
        const reviews: Review[] = []
        const seen = new Set<string>()
        for (let offset = 0; ; offset += PAGE_LIMIT) {
          const page = await listReviews(accessToken, targetId, offset)
          if (cancelled) return
          for (const review of page) {
            if (seen.has(review.id)) {
              throw new Error('The review dataset changed while loading.')
            }
            seen.add(review.id)
            reviews.push(review)
          }
          if (page.length < PAGE_LIMIT) break
        }
        if (!cancelled) setResult({ reviews, error: '' })
      } catch (e: unknown) {
        if (!cancelled) {
          const error = e instanceof TargetError ? e.message : 'Unable to load reviews right now.'
          setResult({ reviews: [], error })
        }
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [accessToken, targetId, attempt])

  if (result === null) {
    return (
      <p role="status" className="mt-6 text-sm text-slate-500">
        Loading reviews...
      </p>
    )
  }
  if (result.error) {
    return (
      <div className="mt-6">
        <p role="alert" className="text-sm text-red-700">
          {result.error}
        </p>
        <button
          type="button"
          className="mt-2 text-sm font-medium text-indigo-600 hover:underline"
          onClick={() => {
            setResult(null)
            setAttempt((value) => value + 1)
          }}
        >
          Retry reviews
        </button>
      </div>
    )
  }

  const reviews = filterReviews(result.reviews, applied)
  const count = reviews.length
  const shown = reviews.slice(0, visible)

  return (
    <section aria-labelledby="reviews-heading" className="mt-6">
      <h4 id="reviews-heading" className="font-semibold text-slate-900">
        Saved reviews ({count})
      </h4>
      <ReviewFilters
        applied={applied}
        onApply={(filters) => {
          setApplied(filters)
          setVisible(PREVIEW)
        }}
      />
      {hasFilters(applied) && (
        <p className="mt-2 text-sm text-slate-600">
          {count} of {result.reviews.length} reviews match
        </p>
      )}
      {reviews.length === 0 ? (
        <p className="mt-1 text-sm text-slate-500">
          {hasFilters(applied)
            ? 'No reviews match the selected filters.'
            : 'No reviews have been saved yet.'}
        </p>
      ) : (
        <>
          <ul className="mt-3 space-y-3">
            {shown.map((review) => (
              <li key={review.id} className="rounded-lg border border-slate-200 p-3 text-sm">
                <div className="flex flex-wrap items-center gap-x-2 text-xs text-slate-500">
                  <Stars rating={review.rating} />
                  {review.reviewer_name && <span>{review.reviewer_name}</span>}
                  {review.review_date && <span>{review.review_date.slice(0, 10)}</span>}
                </div>
                <p className="mt-1 break-words text-slate-700">{review.text}</p>
              </li>
            ))}
          </ul>
          {reviews.length > PREVIEW && (
            <div className="mt-2 flex flex-wrap items-center gap-3">
              {visible < count && (
                <button
                  type="button"
                  className="text-sm font-medium text-indigo-600 hover:underline"
                  onClick={() =>
                    setVisible((value) => (value === PREVIEW ? PAGE_LIMIT : value + PAGE_LIMIT))
                  }
                >
                  {visible === PREVIEW
                    ? count > PAGE_LIMIT
                      ? `Browse all ${count}`
                      : `Show all ${count}`
                    : 'Load more reviews'}
                </button>
              )}
              {visible > PREVIEW && (
                <button
                  type="button"
                  className="text-sm font-medium text-indigo-600 hover:underline"
                  onClick={() => setVisible(PREVIEW)}
                >
                  Show fewer
                </button>
              )}
              {visible > PREVIEW && (
                <p className="text-xs text-slate-500">
                  Showing {shown.length} of {count} reviews
                </p>
              )}
            </div>
          )}
        </>
      )}
    </section>
  )
}
