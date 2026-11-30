"""Export the entire owned current review dataset as CSV (S3-017)."""

import csv
import io

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Review
from .export_naming import export_filename
from .targets import find_owned_target

FIELDS = (
    "rating",
    "text",
    "review_date",
    "reviewer_name",
    "source_review_id",
    "review_url",
    "source_name",
)


def csv_cell(value):
    """Keep missing values blank and prevent untrusted spreadsheet formulas."""
    if value is None:
        return ""
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n"))
        or value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
    ):
        return "'" + value
    return value


def export_reviews_csv(engine, *, owner_id, target_id):
    with Session(engine) as session:
        target = find_owned_target(session, owner_id=owner_id, target_id=target_id)
        filename = export_filename(target.name, "reviews")
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(FIELDS)
        reviews = session.scalars(
            select(Review)
            .where(Review.target_id == target.id)
            .order_by(Review.created_at.desc(), Review.id.desc())
        )
        for review in reviews:
            writer.writerow(csv_cell(getattr(review, field)) for field in FIELDS)
    return filename, output.getvalue()
