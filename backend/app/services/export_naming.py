"""Shared naming and metadata helpers for every ReviewLens export (S3-019, S3-BR-029).

Exported files must be recognisable outside ReviewLens, so each one is named after its
analysis and export type (``blue-bottle-mint-plaza-reviews.csv``,
``blue-bottle-mint-plaza-analysis.md``) instead of a generic ``export.csv``. Every export
route should build its filename and download headers here, so all export types follow the
same rules.
"""

import re
import unicodedata
from datetime import UTC, datetime

# Longest slug kept from the analysis name; the whole filename stays well under OS limits.
MAX_SLUG_LENGTH = 80
FALLBACK_SLUG = "reviewlens"

# Export types and their file extensions. A new export type should be added here.
EXPORT_KINDS = {
    "analysis": "md",
    "reviews": "csv",
}


def slugify(name):
    """Lowercase ASCII words joined by hyphens, e.g. ``Café Olé!`` -> ``cafe-ole``.

    Accented letters are transliterated rather than dropped. Long names are cut at a word
    boundary where possible, so a name is never cut off partway through a word.
    """
    ascii_name = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    if len(slug) > MAX_SLUG_LENGTH:
        cut = slug[: MAX_SLUG_LENGTH + 1]
        # Prefer the last hyphen (a word boundary); one long unbroken word is cut hard.
        slug = cut.rsplit("-", 1)[0] if "-" in cut else slug[:MAX_SLUG_LENGTH]
        slug = slug.strip("-")
    return slug


def export_filename(name, kind, extension=None):
    """Build a descriptive download name such as ``blue-bottle-mint-plaza-analysis.md``.

    A name with no usable Latin characters (e.g. ``カフェ``) falls back to
    ``reviewlens-<kind>.<ext>``, so the file still says what it holds.
    """
    if extension is None:
        extension = EXPORT_KINDS[kind]
    return f"{slugify(name) or FALLBACK_SLUG}-{kind}.{extension}"


def attachment_headers(filename):
    """Download headers shared by every export response."""
    return {
        # Filenames come from export_filename: only [a-z0-9.-], so no quoting is needed.
        "Content-Disposition": f'attachment; filename="{filename}"',
        # Exports hold private review data; browsers and proxies must not cache them.
        "Cache-Control": "no-store",
    }


def as_utc(value):
    """Return ``value`` as an aware UTC datetime. SQLite drops tzinfo; models write UTC."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def format_timestamp(value):
    """Human-readable UTC timestamp for export content, e.g. ``2026-11-28 15:41 UTC``."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return as_utc(value).strftime("%Y-%m-%d %H:%M UTC")
