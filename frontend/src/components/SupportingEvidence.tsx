import type { Review } from '../api/targets'
import Stars from './Stars'

// The API has already validated these persisted records against the answer's citations.
export default function SupportingEvidence({ reviews }: { reviews: Review[] }) {
  if (!reviews.length) return null

  return (
    <section aria-label="Supporting evidence" className="mt-3 space-y-2">
      <h6 className="font-medium text-slate-800">Supporting evidence</h6>
      <p className="text-xs text-slate-600">Representative excerpts from cited saved reviews.</p>
      <ul className="space-y-2">
        {reviews.slice(0, 5).map((review) => (
          <li key={review.id} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
            <div className="flex flex-wrap items-center gap-x-2 text-xs text-slate-500">
              <Stars rating={review.rating} />
              {review.reviewer_name && <span>{review.reviewer_name}</span>}
              {review.review_date && <span>{review.review_date.slice(0, 10)}</span>}
            </div>
            <blockquote className="mt-1 break-words whitespace-pre-wrap text-slate-700">
              {review.text.length > 300 ? `${review.text.slice(0, 300)}…` : review.text}
            </blockquote>
          </li>
        ))}
      </ul>
    </section>
  )
}
