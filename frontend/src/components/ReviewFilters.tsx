import { useState } from 'react'
import { EMPTY_FILTERS, hasFilters } from '../lib/reviewFilters'
import type { ReviewFilters as Filters } from '../lib/reviewFilters'

type Props = { applied: Filters; onApply: (filters: Filters) => void }

export default function ReviewFilters({ applied, onApply }: Props) {
  const [pending, setPending] = useState(applied)
  const invalid = Boolean(
    (pending.minRating &&
      pending.maxRating &&
      Number(pending.minRating) > Number(pending.maxRating)) ||
    (pending.startDate && pending.endDate && pending.startDate > pending.endDate),
  )
  const fieldClass = 'mt-1 block w-full rounded-md border border-slate-300 p-2 text-sm'
  const actionClass = 'rounded-md border border-slate-300 px-3 py-1.5 text-sm font-medium'
  function update(key: keyof Filters, value: string) {
    setPending((previous) => ({ ...previous, [key]: value }))
  }

  return (
    <section aria-label="Review filters" className="mt-3 rounded-lg border border-slate-200 p-3">
      <div className="grid grid-cols-2 gap-3">
        {(['minRating', 'maxRating'] as const).map((key) => (
          <label key={key} className="text-sm text-slate-700">
            {key === 'minRating' ? 'Minimum rating' : 'Maximum rating'}
            <select
              className={fieldClass}
              value={pending[key]}
              onChange={(e) => update(key, e.target.value)}
            >
              <option value="">Any rating</option>
              {[1, 2, 3, 4, 5].map((rating) => (
                <option key={rating} value={rating}>
                  {rating}
                </option>
              ))}
            </select>
          </label>
        ))}
        {(['startDate', 'endDate'] as const).map((key) => (
          <label key={key} className="text-sm text-slate-700">
            {key === 'startDate' ? 'Start date' : 'End date'}
            <input
              type="date"
              className={fieldClass}
              value={pending[key]}
              onChange={(e) => update(key, e.target.value)}
            />
          </label>
        ))}
      </div>
      <p className="mt-2 text-xs text-slate-500">
        Date filters exclude reviews without a usable source date.
      </p>
      {invalid && (
        <p role="alert" className="mt-2 text-sm text-red-700">
          Enter a valid rating and date range.
        </p>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          className={`${actionClass} disabled:opacity-50`}
          disabled={invalid}
          onClick={() => onApply(pending)}
        >
          Apply filters
        </button>
        <button type="button" className={actionClass} onClick={() => setPending(applied)}>
          Cancel
        </button>
        <button
          type="button"
          className={actionClass}
          onClick={() => {
            setPending(EMPTY_FILTERS)
            onApply(EMPTY_FILTERS)
          }}
        >
          Clear all
        </button>
      </div>
      {hasFilters(applied) && (
        <p role="status" className="mt-2 text-xs font-medium text-indigo-700">
          Active filters: {applied.minRating || 'Any'}–{applied.maxRating || 'Any'} stars;{' '}
          {applied.startDate || 'Any start'} to {applied.endDate || 'Any end'}.
        </p>
      )}
    </section>
  )
}
