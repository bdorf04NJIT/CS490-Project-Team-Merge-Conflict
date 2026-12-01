import { useEffect, useState } from 'react'
import { getReviewChanges } from '../api/reviewChanges'
import type {
  ComparisonStats,
  ComparisonWindow,
  ReviewChangeFinding,
  ReviewChangesResponse,
} from '../api/reviewChanges'
import { TargetError } from '../api/targets'

type Props = { accessToken: string; targetId: string; refreshKey: number; targetName: string }
type Result = { requestKey: string; data: ReviewChangesResponse | null; error: string }

function periodLabel(start: string, end: string) {
  const fmt = (month: string) =>
    new Intl.DateTimeFormat('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' }).format(
      new Date(`${month}-01T12:00:00Z`),
    )
  return start === end ? fmt(start) : `${fmt(start)} – ${fmt(end)}`
}

function StatsCard({ label, stats }: { label: string; stats: ComparisonStats }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
      <p className="text-xs font-semibold text-slate-700">{label}</p>
      <p className="mt-1 text-xs text-slate-600">
        {periodLabel(stats.start_month, stats.end_month)}
      </p>
      <dl className="mt-3 grid grid-cols-3 gap-2">
        <div>
          <dt className="text-xs text-slate-600">Reviews</dt>
          <dd className="font-semibold text-slate-900">{stats.review_count}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Avg. stars</dt>
          <dd className="font-semibold text-slate-900">
            {stats.average_rating === null ? '—' : stats.average_rating.toFixed(2)}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Low-star share</dt>
          <dd className="font-semibold text-slate-900">
            {stats.negative_share_percent === null
              ? '—'
              : `${stats.negative_share_percent.toFixed(1)}%`}
          </dd>
        </div>
      </dl>
    </div>
  )
}

function valueLabel(value: number, kind: ReviewChangeFinding['kind']) {
  if (kind === 'rating') return `${value.toFixed(2)} stars`
  if (kind === 'negative_share') return `${value.toFixed(1)}%`
  return `${value} reviews`
}

function ChangeCard({ finding }: { finding: ReviewChangeFinding }) {
  const deltaLabel =
    finding.kind === 'rating'
      ? `${Math.abs(finding.delta).toFixed(2)} stars`
      : finding.kind === 'negative_share'
        ? `${Math.abs(finding.delta).toFixed(1)} percentage points`
        : `${Math.abs(finding.delta).toFixed(1)}%`
  return (
    <li className="rounded-lg border border-slate-200 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h5 className="font-semibold text-slate-900">{finding.title}</h5>
        <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-800">
          {finding.direction === 'up' ? '↑' : '↓'} {deltaLabel}
        </span>
      </div>
      <p className="mt-2 text-sm text-slate-700">
        {valueLabel(finding.previous_value, finding.kind)} previously →{' '}
        {valueLabel(finding.current_value, finding.kind)} recently.
      </p>
      {finding.evidence.length > 0 && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer font-medium text-indigo-700 focus:outline-2 focus:outline-offset-2 focus:outline-indigo-600">
            View {finding.evidence.length} supporting saved reviews
          </summary>
          <p className="mt-2 text-xs text-slate-600">
            Examples illustrate this comparison; they do not establish the cause of the change.
          </p>
          <ul className="mt-2 space-y-2">
            {finding.evidence.map((review) => (
              <li key={review.id} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                <p className="text-xs text-slate-600">
                  {review.window === 'current' ? 'Recent window' : 'Previous window'} ·{' '}
                  {review.rating}★ · {review.review_date?.slice(0, 10) ?? 'Unknown date'}
                  {review.reviewer_name ? ` · ${review.reviewer_name}` : ''}
                </p>
                <p className="mt-1 break-words text-slate-800">{review.text}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  )
}

function DetectionForContext({ accessToken, targetId, targetName }: Props) {
  const [windowMonths, setWindowMonths] = useState<ComparisonWindow>(3)
  const [retry, setRetry] = useState(0)
  const [result, setResult] = useState<Result | null>(null)
  const requestKey = `${targetId}:${windowMonths}:${retry}`

  useEffect(() => {
    let cancelled = false
    getReviewChanges(accessToken, targetId, windowMonths)
      .then((data) => {
        if (!cancelled) setResult({ requestKey, data, error: '' })
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setResult({
            requestKey,
            data: null,
            error:
              error instanceof TargetError
                ? error.message
                : 'Unable to load review changes right now.',
          })
        }
      })
    return () => {
      cancelled = true
    }
  }, [accessToken, targetId, requestKey, windowMonths])

  const data = result?.requestKey === requestKey ? result.data : null
  const loading = result === null || result.requestKey !== requestKey
  return (
    <section
      aria-labelledby="review-changes-heading"
      className="mt-8 rounded-xl border border-slate-200 p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h4 id="review-changes-heading" className="font-semibold text-slate-900">
            Automatic review change detection
          </h4>
          <p className="mt-1 text-xs text-slate-600">
            For {targetName} · review dates, not ingestion dates
          </p>
        </div>
        <label className="flex items-center gap-2 text-sm text-slate-700">
          Compare windows
          <select
            aria-label="Comparison window"
            value={windowMonths}
            onChange={(event) => setWindowMonths(Number(event.target.value) as ComparisonWindow)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:outline-2 focus:outline-offset-2 focus:outline-indigo-600"
          >
            <option value={1}>1 month each</option>
            <option value={3}>3 months each</option>
            <option value={6}>6 months each</option>
          </select>
        </label>
      </div>
      <p className="mt-3 text-xs leading-5 text-slate-600">
        Detects meaningful changes within this analysis&apos;s collected review sample, not the
        business&apos;s historical platform-wide rating. Rules-based signals are not statistical
        significance tests, AI sentiment, or explanations of causation.
      </p>
      {loading ? (
        <p className="mt-4 text-sm text-slate-500" role="status">
          Comparing review periods...
        </p>
      ) : !data ? (
        <div className="mt-4" role="alert">
          <p className="text-sm text-red-700">
            {result?.error ?? 'Unable to load review changes.'}
          </p>
          <button
            type="button"
            className="mt-2 text-sm font-medium text-indigo-700 hover:underline"
            onClick={() => setRetry((n) => n + 1)}
          >
            Retry change detection
          </button>
        </div>
      ) : data.status === 'no_dated_reviews' ? (
        <p className="mt-4 text-sm text-slate-600">
          No usable dated reviews are available for comparison. {data.undated_review_count} saved
          reviews have missing or unparseable dates.
        </p>
      ) : (
        <>
          <div className="mt-4 grid gap-3 md:grid-cols-2">
            {data.previous && <StatsCard label="Previous window" stats={data.previous} />}
            {data.current && <StatsCard label="Recent window" stats={data.current} />}
          </div>
          {data.status === 'insufficient_data' ? (
            <p className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
              Insufficient comparable reviews. At least {data.thresholds.minimum_reviews_per_window}{' '}
              dated reviews are needed in each window before signals can be reported.
            </p>
          ) : data.findings.length === 0 ? (
            <p className="mt-4 rounded-lg bg-slate-50 p-3 text-sm text-slate-700">
              No meaningful changes crossed the configured thresholds in these periods.
            </p>
          ) : (
            <>
              <h5 className="mt-5 font-semibold text-slate-900">
                Detected changes ({data.findings.length})
              </h5>
              <ul className="mt-3 space-y-3">
                {data.findings.map((finding) => (
                  <ChangeCard key={finding.kind} finding={finding} />
                ))}
              </ul>
            </>
          )}
          <p className="mt-4 text-xs leading-5 text-slate-600">
            Signals: rating shift ≥{data.thresholds.rating_delta_stars} stars; low-star share shift
            ≥{data.thresholds.negative_share_delta_percentage_points} percentage points; review
            volume shift ≥{data.thresholds.volume_delta_percent}% and ≥
            {data.thresholds.volume_delta_reviews} reviews.{' '}
            {data.undated_review_count > 0 &&
              `${data.undated_review_count} undated reviews were excluded. `}
            Evidence is limited to three actual saved reviews per finding.
          </p>
        </>
      )}
    </section>
  )
}

// A session or target change remounts the entire request state, preventing any
// late response from another analysis from leaking into the newly selected view.
export default function ReviewChangeDetection(props: Props) {
  return (
    <DetectionForContext
      key={JSON.stringify([props.targetId, props.accessToken, props.refreshKey])}
      {...props}
    />
  )
}
