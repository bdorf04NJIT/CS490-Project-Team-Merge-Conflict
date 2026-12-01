import { useEffect, useState } from 'react'
import { getReviewTrends } from '../api/trends'
import type { TrendPeriod, TrendResponse } from '../api/trends'
import { TargetError } from '../api/targets'

type Props = { accessToken: string; targetId: string; refreshKey: number; targetName: string }
type WindowSize = '3' | '6' | '12' | 'all'

function monthLabel(value: string) {
  return new Intl.DateTimeFormat('en-US', {
    month: 'short',
    year: '2-digit',
    timeZone: 'UTC',
  }).format(new Date(`${value}-01T12:00:00Z`))
}

const chartHeight = 232
const top = 22
const bottom = 186
const left = 46
const right = 20

function chartGeometry(rows: TrendPeriod[]) {
  const width = Math.max(690, left + right + rows.length * 54)
  const plotWidth = width - left - right
  const x = (index: number) => left + (index + 0.5) * (plotWidth / Math.max(1, rows.length))
  return { width, plotWidth, x }
}

function showMonthLabel(index: number, total: number) {
  // Full source dates remain available in tooltips and the accessible data table.
  // Fewer ticks avoid unreadable text at mobile and tablet widths.
  return total <= 6 || index % 2 === 0 || index === total - 1
}

function RatingChart({ periods }: { periods: TrendPeriod[] }) {
  const { width, x } = chartGeometry(periods)
  const y = (rating: number) => bottom - ((rating - 1) / 4) * (bottom - top)
  // Draw each continuous series independently. A null month breaks the line.
  // This is a pure render calculation: no mutable state or cross-render side effects.
  const path = periods
    .map((period, index) => {
      if (period.average_rating === null) return ''
      const command = periods[index - 1]?.average_rating != null ? 'L' : 'M'
      return `${command} ${x(index).toFixed(1)} ${y(period.average_rating).toFixed(1)}`
    })
    .filter(Boolean)
    .join(' ')

  return (
    <div className="max-w-full overflow-x-auto pb-1">
      <svg
        viewBox={`0 0 ${width} ${chartHeight}`}
        style={periods.length > 18 ? { minWidth: width } : undefined}
        className="w-full min-w-[620px] md:min-w-0"
        role="img"
        aria-label="Average star rating by review month, on a scale of one to five"
      >
        {[1, 2, 3, 4, 5].map((rating) => (
          <g key={rating}>
            <line x1={left} x2={width - right} y1={y(rating)} y2={y(rating)} stroke="#E2E8F0" />
            <text x={left - 12} y={y(rating) + 4} fontSize="11" fill="#64748B" textAnchor="end">
              {rating}
            </text>
          </g>
        ))}
        <path d={path} fill="none" stroke="#4F46E5" strokeWidth="3" strokeLinecap="round" />
        {periods.map((p, index) => (
          <g key={p.period}>
            {p.average_rating !== null && (
              <circle
                cx={x(index)}
                cy={y(p.average_rating)}
                r="6"
                fill="#4F46E5"
                stroke="white"
                strokeWidth="2"
              >
                <title>{`${monthLabel(p.period)}: ${p.average_rating} stars from ${p.review_count} reviews`}</title>
              </circle>
            )}
            {showMonthLabel(index, periods.length) && (
              <text x={x(index)} y="213" textAnchor="middle" fontSize="11" fill="#64748B">
                {monthLabel(p.period)}
              </text>
            )}
          </g>
        ))}
      </svg>
    </div>
  )
}

function VolumeChart({ periods }: { periods: TrendPeriod[] }) {
  const { width, plotWidth, x } = chartGeometry(periods)
  const maxCount = Math.max(1, ...periods.map((p) => p.review_count))
  const barWidth = Math.max(14, (plotWidth / Math.max(periods.length, 1)) * 0.57)
  return (
    <div className="max-w-full overflow-x-auto pb-1">
      <svg
        viewBox={`0 0 ${width} ${chartHeight}`}
        style={periods.length > 18 ? { minWidth: width } : undefined}
        className="w-full min-w-[620px] md:min-w-0"
        role="img"
        aria-label="Number of saved reviews by source review month"
      >
        {[0, 0.5, 1].map((ratio) => {
          const y = bottom - ratio * (bottom - top)
          return (
            <g key={ratio}>
              <line x1={left} x2={width - right} y1={y} y2={y} stroke="#E2E8F0" />
              <text x={left - 12} y={y + 4} fontSize="11" fill="#64748B" textAnchor="end">
                {Math.round(maxCount * ratio)}
              </text>
            </g>
          )
        })}
        {periods.map((p, index) => {
          const height = (p.review_count / maxCount) * (bottom - top)
          return (
            <g key={p.period}>
              <rect
                x={x(index) - barWidth / 2}
                y={bottom - height}
                width={barWidth}
                height={height}
                fill="#0D9488"
                rx="4"
              >
                <title>{`${monthLabel(p.period)}: ${p.review_count} reviews`}</title>
              </rect>
              {showMonthLabel(index, periods.length) && (
                <text x={x(index)} y="213" textAnchor="middle" fontSize="11" fill="#64748B">
                  {monthLabel(p.period)}
                </text>
              )}
            </g>
          )
        })}
      </svg>
    </div>
  )
}

function ReviewTrendsForContext({ accessToken, targetId, targetName }: Props) {
  const [data, setData] = useState<TrendResponse | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [windowSize, setWindowSize] = useState<WindowSize>('12')
  const [selectedMonth, setSelectedMonth] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    getReviewTrends(accessToken, targetId)
      .then((value) => {
        if (!cancelled) setData(value)
      })
      .catch((caught: unknown) => {
        if (!cancelled)
          setError(caught instanceof TargetError ? caught.message : 'Unable to load review trends.')
      })
    return () => {
      cancelled = true
    }
  }, [accessToken, targetId, retry])

  const heading = (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h4 id="trends-heading" className="text-lg font-semibold text-slate-900">
          Review trends over time
        </h4>
        <p className="mt-1 text-sm text-slate-600">For {targetName} · grouped by review date</p>
      </div>
    </div>
  )

  if (error) {
    return (
      <section
        className="mt-8 rounded-xl border border-slate-200 bg-white p-5"
        aria-labelledby="trends-heading"
      >
        {heading}
        <p role="alert" className="mt-3 text-sm text-red-700">
          {error}
        </p>
        <button
          type="button"
          className="mt-2 text-sm font-semibold text-indigo-600 hover:underline"
          onClick={() => {
            setData(null)
            setError('')
            setRetry((value) => value + 1)
          }}
        >
          Retry trends
        </button>
      </section>
    )
  }
  if (data === null) {
    return (
      <section
        className="mt-8 rounded-xl border border-slate-200 bg-white p-5"
        aria-labelledby="trends-heading"
      >
        {heading}
        <p role="status" className="mt-3 text-sm text-slate-500">
          Loading review trends...
        </p>
      </section>
    )
  }
  if (data.dated_review_count === 0) {
    return (
      <section
        className="mt-8 rounded-xl border border-slate-200 bg-white p-5"
        aria-labelledby="trends-heading"
      >
        {heading}
        <p className="mt-3 text-sm text-slate-600">
          No dated reviews are available yet. Import reviews with ISO dates such as 2026-05-14 to
          display historical trends.
        </p>
        {data.undated_review_count > 0 && (
          <p className="mt-2 text-xs text-slate-500">
            {data.undated_review_count} reviews were excluded because their source dates are missing
            or not in ISO format.
          </p>
        )}
      </section>
    )
  }

  const periods = windowSize === 'all' ? data.periods : data.periods.slice(-Number(windowSize))
  const count = periods.reduce((sum, p) => sum + p.review_count, 0)
  const ratingSum = periods.reduce((sum, p) => sum + p.rating_sum, 0)
  const positive = periods.reduce((sum, p) => sum + p.positive_count, 0)
  const negative = periods.reduce((sum, p) => sum + p.negative_count, 0)
  const neutral = periods.reduce((sum, p) => sum + p.neutral_count, 0)
  const selected =
    periods.find((p) => p.period === selectedMonth) ??
    [...periods].reverse().find((p) => p.review_count > 0) ??
    null

  return (
    <section
      className="mt-8 rounded-xl border border-slate-200 bg-white p-4 shadow-xs sm:p-6"
      aria-labelledby="trends-heading"
    >
      <div className="flex flex-wrap items-end justify-between gap-4">
        {heading}
        <div className="flex items-center gap-2">
          <label className="text-sm font-medium text-slate-700" htmlFor="trends-time-window">
            Period
          </label>
          <select
            id="trends-time-window"
            value={windowSize}
            onChange={(event) => {
              setWindowSize(event.target.value as WindowSize)
              setSelectedMonth(null)
            }}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 focus:border-indigo-500 focus:outline-none"
          >
            <option value="3">Last 3 months in data</option>
            <option value="6">Last 6 months in data</option>
            <option value="12">Last 12 months in data</option>
            <option value="all">All dated reviews</option>
          </select>
        </div>
      </div>
      <p className="mt-3 text-xs leading-5 text-slate-500">
        Based only on the {data.total_review_count} reviews saved in this analysis, not the
        business&apos;s complete Google Maps history. Months are based on review timestamps, not
        ingestion dates. Missing or relative dates are excluded.
      </p>
      <div className="mt-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
        {[
          ['Dated reviews', String(count)],
          ['Average stars', count ? `${(ratingSum / count).toFixed(2)} / 5` : '—'],
          ['Positive (4–5★)', count ? `${Math.round((positive / count) * 100)}%` : '—'],
          ['Without usable date', String(data.undated_review_count)],
        ].map(([label, value]) => (
          <div key={label} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
            <p className="text-xs text-slate-600">{label}</p>
            <p className="mt-1 text-xl font-semibold text-slate-900">{value}</p>
          </div>
        ))}
      </div>
      <div className="mt-5 grid min-w-0 gap-5 2xl:grid-cols-2">
        <div className="min-w-0 rounded-lg border border-slate-200 p-3">
          <h5 className="text-sm font-semibold text-slate-800">Monthly average rating</h5>
          <p className="text-xs text-slate-500">Source-date average · 1–5 stars</p>
          <RatingChart periods={periods} />
        </div>
        <div className="min-w-0 rounded-lg border border-slate-200 p-3">
          <h5 className="text-sm font-semibold text-slate-800">Reviews per month</h5>
          <p className="text-xs text-slate-500">Count of saved reviews with dates</p>
          <VolumeChart periods={periods} />
        </div>
      </div>
      <div className="mt-5 rounded-lg border border-slate-200 p-4">
        <h5 className="text-sm font-semibold text-slate-800">
          Rating breakdown in selected period
        </h5>
        <div
          className="mt-3 flex h-3 overflow-hidden rounded-full bg-slate-100"
          role="img"
          aria-label={`${positive} positive, ${neutral} neutral, ${negative} negative reviews`}
        >
          {count > 0 && (
            <>
              <span style={{ width: `${(positive / count) * 100}%` }} className="bg-teal-500" />
              <span style={{ width: `${(neutral / count) * 100}%` }} className="bg-amber-400" />
              <span style={{ width: `${(negative / count) * 100}%` }} className="bg-rose-400" />
            </>
          )}
        </div>
        <p className="mt-2 text-xs text-slate-600">
          <span className="font-medium text-teal-700">4–5★ positive: {positive}</span>
          {' · '}
          <span className="font-medium text-amber-700">3 to under 4★ neutral: {neutral}</span>
          {' · '}
          <span className="font-medium text-rose-700">Below 3★ negative: {negative}</span>
        </p>
        <p className="mt-1 text-xs text-slate-500">
          These are rating categories, not AI sentiment predictions.
        </p>
      </div>
      <div className="mt-6">
        <h5 className="text-sm font-semibold text-slate-800">Explore reviews by month</h5>
        <p className="mt-1 text-xs text-slate-500">
          Choose a month to inspect saved review excerpts.
        </p>
        <div className="mt-3 flex flex-wrap gap-2" aria-label="Select review month">
          {periods.map((p) => (
            <button
              type="button"
              key={p.period}
              aria-pressed={selected?.period === p.period}
              onClick={() => setSelectedMonth(p.period)}
              className={`rounded-lg border px-3 py-2 text-xs font-medium transition focus:outline-2 focus:outline-offset-2 focus:outline-indigo-600 ${
                selected?.period === p.period
                  ? 'border-indigo-600 bg-indigo-50 text-indigo-800'
                  : 'border-slate-200 bg-white text-slate-600 hover:border-indigo-300'
              }`}
            >
              {monthLabel(p.period)} <span className="text-slate-400">({p.review_count})</span>
            </button>
          ))}
        </div>
        {selected && (
          <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h6 className="font-semibold text-slate-900">
                {monthLabel(selected.period)} reviews
              </h6>
              <p className="text-sm text-slate-600">
                {selected.review_count} reviews ·{' '}
                {selected.average_rating === null
                  ? 'No rating'
                  : `${selected.average_rating.toFixed(2)} / 5 stars`}
              </p>
            </div>
            {selected.examples.length === 0 ? (
              <p className="mt-2 text-sm text-slate-500">
                No saved reviews have dates in this month.
              </p>
            ) : (
              <>
                <ul className="mt-3 space-y-2">
                  {selected.examples.map((review) => (
                    <li key={review.id} className="rounded-lg border border-slate-200 bg-white p-3">
                      <p className="text-xs text-slate-600">
                        {review.rating}★ · {review.review_date?.slice(0, 10) ?? selected.period}
                        {review.reviewer_name ? ` · ${review.reviewer_name}` : ''}
                      </p>
                      <p className="mt-1 text-sm leading-6 break-words text-slate-800">
                        {review.text}
                      </p>
                    </li>
                  ))}
                </ul>
                {selected.review_count > selected.examples.length && (
                  <p className="mt-2 text-xs text-slate-600">
                    Showing {selected.examples.length} examples. Use the review browser above with
                    date filters for the complete set.
                  </p>
                )}
              </>
            )}
          </div>
        )}
      </div>
      <details className="mt-5 text-sm">
        <summary className="cursor-pointer font-medium text-indigo-700">
          View monthly data table
        </summary>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-slate-600">
                <th scope="col" className="p-2">
                  Month
                </th>
                <th scope="col" className="p-2">
                  Reviews
                </th>
                <th scope="col" className="p-2">
                  Average
                </th>
                <th scope="col" className="p-2">
                  Positive
                </th>
              </tr>
            </thead>
            <tbody>
              {periods.map((p) => (
                <tr key={p.period} className="border-b border-slate-100">
                  <td className="p-2">{monthLabel(p.period)}</td>
                  <td className="p-2">{p.review_count}</td>
                  <td className="p-2">
                    {p.average_rating === null ? '—' : p.average_rating.toFixed(2)}
                  </td>
                  <td className="p-2">
                    {p.positive_percent === null ? '—' : `${p.positive_percent}%`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  )
}

export default function ReviewTrends(props: Props) {
  return (
    <ReviewTrendsForContext
      key={JSON.stringify([props.targetId, props.accessToken, props.refreshKey])}
      {...props}
    />
  )
}
