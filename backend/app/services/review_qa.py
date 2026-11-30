"""Connects the Q&A interface to the system prompt (S2-013) and Gemini.

This is the wiring between the existing prompt builder and the model: take a question
for an owned target, read that target's persisted reviews (via the existing owner-scoped
query), build the system prompt, send prompt + reviews + question to Gemini, and return
the model's parsed {status, answer, review_ids} reply.

Review-context architecture (S2-010)
-------------------------------------
Context for a question is built from the *persisted* reviews of the *one* target named
in the request URL, scoped to the *authenticated* owner. The team's explicit choice of
retrieval strategy is: **supply the target's reviews directly, bounded by a cap** — no
relevance ranking, RAG, or vector search. For this product the per-target dataset is
small (Google Maps review sets, ingested with a bounded page count), so sending the
dataset as-is is simpler, deterministic, and avoids extra infrastructure and failure
modes. It is a defensible fit for the dataset size rather than a placeholder.

Because the context is sent to an external model, it must be bounded in two ways:

- ``MAX_REVIEWS`` caps how many reviews are selected (newest first, via
  ``qa_context_reviews``). A stable order makes the selection reproducible.
- ``MAX_CONTEXT_CHARS`` caps the total characters of review text placed in the prompt.
  A handful of very long reviews can blow the model's input budget even under the row
  cap, so ``_reviews_block`` stops adding reviews once the budget would be exceeded.

These limits are fixed code constants, not configuration: the bound is required for the
Q&A path to stay within model token limits and keep calls fast and affordable, so it
must not depend on a deployment remembering to set an env var. When a target has more
reviews or longer text than the budget allows, the most recent reviews that fit are used
and the rest are omitted; the answer is therefore based on a recent, bounded sample
rather than the entire history. (The ``answer_question`` parameters exist so tests can
exercise the bounds directly; production always uses these constants.)

Why newest-first (and its tradeoff)
    The ordering only matters when a target exceeds the cap; below it, every review is
    included and order is irrelevant. For these datasets that is the expected case, so
    the cap is a rare-case safety fallback rather than a routine filter. When it does
    trigger, keeping the newest reviews favors the current state of a business and
    matches the order already used by the review-listing endpoint. The known cost is
    that dropping the oldest reviews weakens time/trend questions ("has it improved over
    time?", "what did early customers say?") and can skew sentiment toward a recent
    period. Alternatives considered and rejected for now: a representative/random sample
    across the time range (better for general-sentiment questions, worse reproducibility),
    rating-stratified selection (guarantees both praise and complaints survive the cap,
    more complexity), and oldest-first (better for history, worse for "current state").
    If targets routinely exceed the cap, revisit this choice or raise the cap.

Scoping (S2-010 guarantees) is unchanged and enforced two ways: ``find_owned_target``
rejects a missing/foreign target with NotFound, and ``qa_context_reviews`` carries the
``owner_id``/``target_id`` filter in the SQL itself. There is no server-side "active
target" state, so a previously selected target cannot leak into a later question — the
target is read only from this request's URL on every call.

Matching reviews (S3-014)
-------------------------
With the context strategy above there is no separate retrieval or ranking layer, so the
"larger set of reviews relevant to an answer" is the set the model cites in its
structured reply. After ``_parse_reply`` drops invented or out-of-context ids, each
remaining id is resolved to the persisted Review row that was actually sent to the model
and returned in ``matching_reviews`` (citation order). The records come from the same
owner- and target-scoped query as the context, never from the model's text, so the UI
can show real review text, rating, reviewer and date without trusting anything the model
wrote. ``reviews_considered`` stays the size of the context, so the UI can say "N of M"
and keep this set visibly separate from the complete review dataset.

Q&A history (S3-006)
--------------------
Once a reply is fully built and validated, it is saved as a ``QaEntry`` on the target
(see ``qa_history``): the question as validated by ``_question``, status, answer, cited
review ids (not review text), ``reviews_considered``, and a timestamp. All three reply
statuses are saved. Validation errors, a missing/foreign target, an empty dataset, and
model failures (QaUnavailable) raise before saving, so they leave no history. Saving
uses a new short session after the model call; no session is held while Gemini runs.
The returned reply also carries the saved entry's ``id`` and ``created_at``.
"""

import json
from html import escape

from sqlalchemy.orm import Session

from ..errors import QaUnavailable, ValidationError
from .qa_history import record_answer, review_record
from .qa_prompt import ANSWERED, RESPONSE_STATUSES, build_system_prompt
from .review_summary import qa_context_reviews
from .targets import find_owned_target

# Fixed bounds on the review context sent to the Q&A model (S2-010). Kept as code
# constants, not configuration, so the limit always applies regardless of environment.
# Chosen to stay comfortably within the fallback models' input limits while covering a
# typical target's dataset.
#
# Two limits because they bound different axes:
#   MAX_REVIEWS       caps the *count* of reviews (protects the query and the common case
#                     as a target accumulates reviews; applied newest-first).
#   MAX_CONTEXT_CHARS caps the *size* of the prompt. 200 short reviews are tiny, but 200
#                     long ones can still exceed the model's input budget, so this is the
#                     backstop. It is a character count used as a cheap proxy for tokens
#                     (~4 chars/token for English) and is intentionally conservative, to
#                     avoid running the model's tokenizer in the request path.
# An oversized request would return HTTP 400 from Gemini, which the adapter treats as
# non-retryable and surfaces as QaUnavailable -- a dead end for the user. These bounds
# make that impossible rather than merely documenting that it can happen.
MAX_REVIEWS = 200
MAX_CONTEXT_CHARS = 120_000


# S2-016: the request body may carry only the question. Which target to read comes from
# the URL and whose reviews come from the verified token, so a client-supplied target_id,
# owner_id, or review/context field is refused outright instead of silently ignored.
ALLOWED_QUESTION_FIELDS = {"question"}


def _question(payload):
    if isinstance(payload, dict) and not set(payload) <= ALLOWED_QUESTION_FIELDS:
        raise ValidationError(
            "Send only a question. The target comes from the page and the reviews from your "
            "own account."
        )
    text = payload.get("question") if isinstance(payload, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise ValidationError(
            "Ask a question about these reviews.", fields={"question": "required"}
        )
    return text.strip()


def _reviews_block(reviews, *, max_chars=None):
    """Render reviews as an XML-ish block, bounded by an optional character budget.

    Returns ``(block, sent_ids)``: the block text and the ids of the reviews actually
    placed in it, in order. The ids are what the model's citations are checked against.

    Reviews arrive newest-first. When ``max_chars`` is set, reviews are added until the
    next one would push the accumulated review text over the budget, keeping the most
    recent reviews that fit. The budget counts review text so the cap is about model
    input size; the first review is always included so the block is never empty.
    """
    lines = ["<reviews>"]
    sent_ids = []
    used_chars = 0
    for index, review in enumerate(reviews):
        text = escape((review.text or "").strip())
        if max_chars is not None and index > 0 and used_chars + len(text) > max_chars:
            break
        used_chars += len(text)
        sent_ids.append(str(review.id))
        lines.append(
            f'  <review id="{escape(str(review.id), quote=True)}" rating="{review.rating}">{text}</review>'
        )
    lines.append("</reviews>")
    return "\n".join(lines), sent_ids


def _parse_reply(reply, sent_ids):
    """Check the model's reply before it reaches the user (S2-011).

    The answer must stay tied to the reviews we actually supplied, so the model's
    output is not trusted as-is:

    - ``status`` must be one of the prompt's statuses and ``answer`` must be non-empty
      text. Anything else means the model didn't follow the format, which is surfaced
      as a transient failure (503) rather than shown to the user.
    - ``review_ids`` keeps only ids that were in the supplied <reviews> block, as
      strings, without duplicates, in the model's order. Ids the model invented (or
      reviews dropped by the context budget) are removed so they can't be shown as
      evidence. Only an "answered" reply cites reviews: an out-of-scope decline has
      nothing to cite, and an insufficient-evidence reply (S2-012) means no review covers
      the question, so any ids it lists are dropped rather than shown as support.

    If an "answered" reply cites no valid reviews, the answer is still returned with an
    empty ``review_ids``; the UI then shows the answer without an evidence count.
    """
    try:
        data = json.loads(reply)
    except (ValueError, TypeError) as exc:
        raise QaUnavailable() from exc
    if not isinstance(data, dict):
        raise QaUnavailable()

    status = data.get("status")
    answer = data.get("answer")
    if status not in RESPONSE_STATUSES or not isinstance(answer, str) or not answer.strip():
        raise QaUnavailable()

    cited = data.get("review_ids")
    allowed = set(sent_ids)
    review_ids = []
    if status == ANSWERED and isinstance(cited, list):
        for raw in cited:
            if isinstance(raw, (str, int)) and not isinstance(raw, bool):
                review_id = str(raw).strip()
                if review_id in allowed and review_id not in review_ids:
                    review_ids.append(review_id)

    return {
        "status": status,
        "answer": answer.strip(),
        "review_ids": review_ids,
        "reviews_considered": len(sent_ids),
    }


def answer_question(
    engine,
    gemini,
    *,
    owner_id,
    target_id,
    payload,
    max_reviews=MAX_REVIEWS,
    max_context_chars=MAX_CONTEXT_CHARS,
):
    """Answer one question about an owned target's reviews using the prompt + Gemini.

    ``max_reviews`` and ``max_context_chars`` bound the review context supplied to the
    model (see the module docstring for the rationale and the architectural decision).
    """
    question = _question(payload)

    with Session(engine) as session:
        # Reuse the existing ownership check: a missing or foreign target raises NotFound.
        target = find_owned_target(session, owner_id=owner_id, target_id=target_id)
        name, platform = target.name, target.platform
        # Owner+target-scoped, newest-first, capped at max_reviews. Ownership lives in
        # the query, so the cap cannot widen access to another target's reviews.
        reviews = session.scalars(
            qa_context_reviews(owner_id=owner_id, target_id=target_id, limit=max_reviews)
        ).all()

    if not reviews:
        raise ValidationError("This target has no reviews to answer from yet.")

    system_prompt = build_system_prompt(target_name=name, platform=platform)
    reviews_block, sent_ids = _reviews_block(reviews, max_chars=max_context_chars)
    user_content = f"Question: {question}\n\n{reviews_block}"

    reply = gemini.answer(system_prompt=system_prompt, user_content=user_content)

    # The prompt instructs the model to return only a JSON object with these fields.
    # _parse_reply rejects malformed replies (503) and keeps only citations of reviews
    # that were actually supplied.
    result = _parse_reply(reply, sent_ids)

    # S3-014: resolve the validated citations to the persisted rows that were sent, so
    # the user can inspect the full set of reviews this answer is based on.
    by_id = {str(review.id): review for review in reviews}
    result["matching_reviews"] = [review_record(by_id[rid]) for rid in result["review_ids"]]

    # S3-006: save the reply as part of the analysis in a new short session; the read
    # session above was closed before the model call so no connection is held while
    # waiting on Gemini.
    result.update(
        record_answer(
            engine, owner_id=owner_id, target_id=target_id, question=question, result=result
        )
    )
    return result
