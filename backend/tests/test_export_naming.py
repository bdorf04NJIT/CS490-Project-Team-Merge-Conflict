"""S3-019 / S3-BR-029: exported files are named after their analysis and export type."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.services.export_naming import (
    MAX_SLUG_LENGTH,
    attachment_headers,
    export_filename,
    format_timestamp,
    slugify,
)


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("reviews", "blue-bottle-mint-plaza-reviews.csv"),
        ("analysis", "blue-bottle-mint-plaza-analysis.md"),
    ],
)
def test_filenames_match_ticket_examples(kind, expected):
    assert export_filename("Blue Bottle Mint Plaza", kind) == expected


def test_explicit_extension_overrides_the_default():
    assert export_filename("Blue Bottle", "reviews", "tsv") == "blue-bottle-reviews.tsv"


def test_unknown_kind_without_extension_is_a_programming_error():
    with pytest.raises(KeyError):
        export_filename("Blue Bottle", "mystery")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Blue Bottle — Mint Plaza!", "blue-bottle-mint-plaza"),
        ("  Joe's  Coffee  ", "joe-s-coffee"),
        ("Café Olé", "cafe-ole"),
        ("Ñandú Bäckerei", "nandu-backerei"),
        ("../../etc/passwd", "etc-passwd"),
        ('a"b;c\r\nd', "a-b-c-d"),
        ("カフェ", ""),
        ("", ""),
    ],
)
def test_slugify_keeps_only_safe_ascii_words(name, expected):
    assert slugify(name) == expected


def test_non_latin_name_falls_back_to_a_named_file():
    assert export_filename("カフェ", "reviews") == "reviewlens-reviews.csv"


def test_long_names_are_cut_at_a_word_boundary():
    name = " ".join(["espresso"] * 20)
    slug = slugify(name)
    assert len(slug) <= MAX_SLUG_LENGTH
    assert all(word == "espresso" for word in slug.split("-"))


def test_long_unbroken_name_is_cut_hard():
    assert slugify("x" * 300) == "x" * MAX_SLUG_LENGTH


def test_attachment_headers_name_the_file_and_block_caching():
    assert attachment_headers("blue-bottle-reviews.csv") == {
        "Content-Disposition": 'attachment; filename="blue-bottle-reviews.csv"',
        "Cache-Control": "no-store",
    }


def test_format_timestamp_handles_naive_aware_and_iso_values():
    naive = datetime(2026, 11, 28, 15, 41)
    eastern = datetime(2026, 11, 28, 10, 41, tzinfo=timezone(timedelta(hours=-5)))
    assert format_timestamp(naive) == "2026-11-28 15:41 UTC"
    assert format_timestamp(eastern) == "2026-11-28 15:41 UTC"
    assert format_timestamp(datetime(2026, 11, 28, 15, 41, tzinfo=UTC).isoformat()) == (
        "2026-11-28 15:41 UTC"
    )
