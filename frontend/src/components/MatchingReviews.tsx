import { useId, useState } from 'react'
import type { Review } from '../api/targets'
import Stars from './Stars'

type Props = { reviews: Review[]; reviewsConsidered?: number }

// S3-014: let the user inspect every review a grounded answer cites. The set is only
// the reviews behind this answer, so the panel is labeled and styled to stay distinct
// from the complete "Saved reviews" list in the workspace.
export default function MatchingReviews({ reviews, reviewsConsidered }: Props) {
  const [open, setOpen] = useState(false)
  const panelId = useId()
  const headingId = useId()
  const count = reviews.length
  const noun = count === 1 ? 'review' : 'reviews'
  const outOf =
    reviewsConsidered !== undefined && reviewsConsidered >= count
      ? ` out of the ${reviewsConsidered} it read`
      : ''

  return (
    <div className="mt-3">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((value) => !value)}
        className="text-sm font-medium text-indigo-600 hover:underline"
      >
        {open ? `Hide matching ${noun}` : `View the ${count} matching ${noun}`}
      </button>
      {open && (
        <section
          id={panelId}
          aria-labelledby={headingId}
          className="mt-2 rounded-lg border border-indigo-200 bg-indigo-50/50 p-3"
        >
          <h6 id={headingId} className="text-sm font-medium text-slate-800">
            Reviews this answer is based on ({count})
          </h6>
          <p className="mt-1 text-xs text-slate-600">
            Only the {noun} ReviewLens cited for this answer{outOf}. This is not the complete review
            dataset; see Saved reviews for every review.
          </p>
          <ul className="mt-3 space-y-2">
            {reviews.map((review) => (
              <li
                key={review.id}
                className="rounded-md border border-slate-200 bg-white p-3 text-sm"
              >
                <div className="flex flex-wrap items-center gap-x-2 text-xs text-slate-500">
                  <Stars rating={review.rating} />
                  {review.reviewer_name && <span>{review.reviewer_name}</span>}
                  {review.review_date && <span>{review.review_date.slice(0, 10)}</span>}
                </div>
                <p className="mt-1 break-words text-slate-700">{review.text}</p>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}
