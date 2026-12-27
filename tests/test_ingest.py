"""Book ids (work directory and output file name) from source file names."""

import unicodedata
from pathlib import Path

import pytest

from pdf2epub.ingest import book_id_for


def _id(tmp_path: Path, name: str) -> str:
    pdf = tmp_path / name
    pdf.write_bytes(b"%PDF-")
    return book_id_for(pdf)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Моя книга.pdf", "моя-книга"),
        ("红楼梦.pdf", "红楼梦"),
        ("كتاب الصلاة.pdf", "كتاب-الصلاة"),
        ("हिन्दी किताब.pdf", "हिन्दी-किताब"),  # vowel signs are marks, not letters: they stay in the word
        ("Café Été.pdf", "café-été"),
    ],
)
def test_book_id_keeps_non_ascii_names(tmp_path, name, expected):
    assert _id(tmp_path, name) == expected


def test_book_id_is_the_same_for_composed_and_decomposed_names(tmp_path):
    """macOS may hand over a decomposed name ('й' as two characters)."""
    name = "Чайка é.pdf"
    ids = {_id(tmp_path, unicodedata.normalize(form, name)) for form in ("NFC", "NFD")}
    assert ids == {"чайка-é"}


@pytest.mark.parametrize(
    ("name", "expected"),
    [("My Book (2025).pdf", "my-book-2025"), ("snake_case__name.pdf", "snake-case-name"), ("!!!.pdf", "book")],
)
def test_book_id_of_ascii_names_is_unchanged(tmp_path, name, expected):
    assert _id(tmp_path, name) == expected
