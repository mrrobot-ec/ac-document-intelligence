"""Sanity-check the hand-written PDF fixtures actually carry an extractable text layer."""
from __future__ import annotations

from tests.features.pipeline.fixture import ATLAS_PDF, empty_pdf, extract_text, make_pdf


def test_atlas_pdf_extracts_expected_text():
    text = extract_text(ATLAS_PDF)
    assert "Atlas Global Opportunities Fund Ltd" in text
    assert "1.24%" in text
    assert "(0.50)%" in text
    assert "1.75%" in text


def test_make_pdf_roundtrips_lines():
    text = extract_text(make_pdf(["Hello World", "Line Two 9.99%"]))
    assert "Hello World" in text
    assert "9.99%" in text


def test_empty_pdf_has_no_text_layer():
    assert extract_text(empty_pdf()).strip() == ""


def test_parentheses_are_escaped():
    # A line full of parens must not corrupt the PDF (escaping check).
    text = extract_text(make_pdf(["(1.24)% (2.50)% ((nested))"]))
    assert "(1.24)%" in text
