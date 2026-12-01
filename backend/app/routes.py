from flask import Blueprint, Response, current_app, g, jsonify, request

from .auth import require_auth
from .services.analysis_export import export_analysis_markdown
from .services.export_naming import attachment_headers
from .services.ingestion import (
    import_supplied_reviews,
    preview_supplied_reviews,
    start_ingestion,
)
from .services.qa_history import clear_history, list_history
from .services.review_changes import calculate_review_changes
from .services.review_export import export_reviews_csv
from .services.review_qa import answer_question
from .services.review_storage import list_reviews
from .services.review_summary import summarize_reviews
from .services.review_trends import calculate_review_trends
from .services.targets import (
    create_target,
    delete_target,
    get_target,
    list_targets,
    save_as_target,
    update_target,
)

bp = Blueprint("api", __name__, url_prefix="/api")


@bp.get("/health")
def health():
    return jsonify(status="ok")


@bp.get("/me")
@require_auth
def me():
    return jsonify(user_id=g.user_id)


@bp.post("/targets")
@require_auth
def post_target():
    target = create_target(
        current_app.extensions["database"],
        owner_id=g.user_id,
        payload=request.get_json(silent=True),
    )
    return jsonify(target), 201


@bp.get("/targets")
@require_auth
def get_targets():
    # Ownership comes only from the verified token. Query params are never read.
    targets = list_targets(current_app.extensions["database"], owner_id=g.user_id)
    return jsonify(targets=targets)


@bp.get("/targets/<target_id>")
@require_auth
def get_one_target(target_id):
    # The URL id only says which target is requested; ownership is checked in the query.
    target = get_target(current_app.extensions["database"], owner_id=g.user_id, target_id=target_id)
    return jsonify(target)


@bp.patch("/targets/<target_id>")
@require_auth
def patch_target(target_id):
    # Ownership is enforced inside update_target; the URL id alone grants nothing.
    target = update_target(
        current_app.extensions["database"],
        owner_id=g.user_id,
        target_id=target_id,
        payload=request.get_json(silent=True),
    )
    return jsonify(target)


@bp.delete("/targets/<target_id>")
@require_auth
def delete_one_target(target_id):
    # S3-005: permanent delete of an owned analysis and its saved data. Ownership is
    # enforced inside delete_target; the URL id alone grants nothing, and a non-owner
    # gets the same 404 as a missing id.
    delete_target(current_app.extensions["database"], owner_id=g.user_id, target_id=target_id)
    return "", 204


@bp.post("/targets/<target_id>/copies")
@require_auth
def post_target_copy(target_id):
    # S3-003 Save As: create a separate analysis from an owned source. Ownership is
    # enforced inside save_as_target; a non-owner gets the same 404 as a missing id.
    payload = request.get_json(silent=True) or {}
    copy = save_as_target(
        current_app.extensions["database"],
        owner_id=g.user_id,
        target_id=target_id,
        name=payload.get("name"),
    )
    return jsonify(copy), 201


@bp.post("/targets/<target_id>/ingestions")
@require_auth
def post_ingestion(target_id):
    # Ownership, body, and source checks all run before the review source is called.
    result = start_ingestion(
        current_app.extensions["database"],
        current_app.extensions["review_source"],
        owner_id=g.user_id,
        target_id=target_id,
        payload=request.get_json(silent=True),
    )
    return jsonify(result), 202


@bp.post("/targets/<target_id>/ingestions/preview")
@require_auth
def post_ingestion_preview(target_id):
    # S4-001: describe an uploaded CSV without saving. Ownership is verified before the
    # upload bytes are read, just like the import endpoint.
    result = preview_supplied_reviews(
        current_app.extensions["database"],
        owner_id=g.user_id,
        target_id=target_id,
        upload=lambda: request.files.get("file"),
    )
    return jsonify(result), 200


@bp.post("/targets/<target_id>/ingestions/import")
@require_auth
def post_ingestion_import(target_id):
    # The import service verifies target ownership BEFORE it reads upload bytes.
    # S4-001: an optional JSON `mapping` form field renames the user's columns onto the
    # canonical review fields. Without it, the blind-upload behavior is unchanged.
    result = import_supplied_reviews(
        current_app.extensions["database"],
        owner_id=g.user_id,
        target_id=target_id,
        upload=lambda: request.files.get("file"),
        mapping=_mapping_arg(request.form.get("mapping")),
    )
    return jsonify(run=result), 201


def _mapping_arg(raw):
    if raw is None:
        return None
    import json

    from .errors import ValidationError

    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        raise ValidationError("The column mapping is not valid JSON.") from None
    if not isinstance(value, dict):
        raise ValidationError("The column mapping must be an object.")
    return value


@bp.get("/targets/<target_id>/reviews")
@require_auth
def get_target_reviews(target_id):
    try:
        offset = int(request.args.get("offset", "0"))
    except ValueError:
        from .errors import ValidationError

        raise ValidationError("Invalid review offset.") from None
    if offset < 0 or offset > 100000:
        from .errors import ValidationError

        raise ValidationError("Invalid review offset.")
    rows = list_reviews(
        current_app.extensions["database"],
        owner_id=g.user_id,
        target_id=target_id,
        offset=offset,
    )
    return jsonify(reviews=rows)


@bp.get("/targets/<target_id>/summary")
@require_auth
def get_target_summary(target_id):
    # Computed from persisted reviews only; another user's target returns 404.
    summary = summarize_reviews(
        current_app.extensions["database"], owner_id=g.user_id, target_id=target_id
    )
    return jsonify(summary)


@bp.get("/targets/<target_id>/trends")
@require_auth
def get_target_trends(target_id):
    # Always compute from the authenticated user's persisted, owned review dataset.
    trends = calculate_review_trends(
        current_app.extensions["database"], owner_id=g.user_id, target_id=target_id
    )
    return jsonify(trends)


@bp.get("/targets/<target_id>/trends/changes")
@require_auth
def get_target_review_changes(target_id):
    from .errors import ValidationError

    windows = request.args.getlist("window")
    if len(windows) > 1 or (windows and windows[0] not in {"1", "3", "6"}):
        raise ValidationError("Choose a comparison window of 1, 3, or 6 months.")
    result = calculate_review_changes(
        current_app.extensions["database"],
        owner_id=g.user_id,
        target_id=target_id,
        window_months=int(windows[0]) if windows else 3,
    )
    return jsonify(result)


@bp.post("/targets/<target_id>/questions")
@require_auth
def post_target_question(target_id):
    # Ownership and the review context are enforced inside answer_question.
    result = answer_question(
        current_app.extensions["database"],
        current_app.extensions["gemini"],
        owner_id=g.user_id,
        target_id=target_id,
        payload=request.get_json(silent=True),
    )
    return jsonify(result)


@bp.get("/targets/<target_id>/questions")
@require_auth
def get_target_questions(target_id):
    # S3-006: saved Q&A history, oldest first. Ownership is checked inside list_history;
    # a non-owner gets the same 404 as a missing id.
    history = list_history(
        current_app.extensions["database"], owner_id=g.user_id, target_id=target_id
    )
    return jsonify(questions=history)


@bp.delete("/targets/<target_id>/questions")
@require_auth
def clear_target_questions(target_id):
    # S3-008: clear an analysis's saved Q&A history without deleting the analysis, its
    # reviews, or its summary. Ownership is checked inside clear_history; a non-owner gets
    # the same 404 as a missing id, and nothing is deleted.
    cleared = clear_history(
        current_app.extensions["database"], owner_id=g.user_id, target_id=target_id
    )
    return jsonify(cleared=cleared)


@bp.get("/targets/<target_id>/exports/csv")
@require_auth
def get_target_csv_export(target_id):
    filename, content = export_reviews_csv(
        current_app.extensions["database"], owner_id=g.user_id, target_id=target_id
    )
    return Response(content, mimetype="text/csv", headers=attachment_headers(filename))


@bp.get("/targets/<target_id>/exports/markdown")
@require_auth
def get_target_markdown_export(target_id):
    # S3-018: ownership is checked before anything is rendered; a non-owner gets 404.
    filename, markdown = export_analysis_markdown(
        current_app.extensions["database"], owner_id=g.user_id, target_id=target_id
    )
    return Response(
        markdown,
        mimetype="text/markdown",
        # S3-019: a descriptive name such as blue-bottle-mint-plaza-analysis.md.
        headers=attachment_headers(filename),
    )
