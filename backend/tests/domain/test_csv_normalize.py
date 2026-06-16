from __future__ import annotations

import pytest

from app.domain.csv_normalize import (
    CellParse,
    DateFormatGuess,
    UnitGuess,
    detect_date_format,
    detect_unit_scale,
    duplicate_months,
    missing_months,
    parse_cell,
    parse_month_header,
)


# ── parse_cell: Excel artifacts, separators, signs ────────────────────────────
@pytest.mark.parametrize(
    ("raw", "value", "fixes"),
    [
        ("0.0123", 0.0123, []),
        ('="0.0123"', 0.0123, ["excel_wrapper"]),
        ("1,234.5", 1234.5, ["thousands_separator"]),
        ("1.234,5", 1234.5, ["decimal_comma"]),
        ("(2.5)", -2.5, ["paren_negative"]),
        (" 1.2% ", 1.2, ["percent_sign"]),   # % stripped; scaling is column-level
        # Regression (R3-F1): a parenthesised-negative PERCENT must strip "%" first, then negate
        # via the paren branch — not silently drop to None. Value stays raw (column-level scaling
        # later turns -1.24 into -0.0124). Order of fixes: percent stripped before parens.
        ("(1.24)%", -1.24, ["percent_sign", "paren_negative"]),
        ("(50)%", -50.0, ["percent_sign", "paren_negative"]),
        ("", None, ["empty"]),
        ("n/a", None, ["empty"]),
        ("abc", None, ["non_numeric"]),
        # float() accepts these; a return cell must be finite → rejected as non_numeric so
        # inf can't overflow Numeric(14,8) and NaN can't persist + corrupt downstream metrics.
        ("inf", None, ["non_numeric"]),
        ("-inf", None, ["non_numeric"]),
        ("Infinity", None, ["non_numeric"]),
        ("1e400", None, ["non_numeric"]),                  # overflows float() to +inf
        ("nan%", None, ["percent_sign", "non_numeric"]),   # % strips first, then nan rejected
    ],
)
def test_parse_cell(raw: str, value: float | None, fixes: list[str]) -> None:
    got = parse_cell(raw)
    assert got == CellParse(value=value, fixes=fixes, raw=raw)


# ── unit scale: column-level magnitude test ─────────────────────────────────
def test_unit_scale_decimal() -> None:
    vals = [0.01, -0.02, 0.015, 0.9]
    assert detect_unit_scale(vals, header="Return") == UnitGuess("decimal", 1.0, ambiguous=False)


def test_unit_scale_percent() -> None:
    vals = [1.2, -3.5, 2.8, 12.0]
    g = detect_unit_scale(vals, header="Monthly Return")
    assert g.unit == "percent" and g.factor == pytest.approx(0.01)


def test_unit_scale_bps() -> None:
    vals = [120.0, -350.0, 280.0, 410.0]
    g = detect_unit_scale(vals, header="Return (bps)")
    assert g.unit == "bps" and g.factor == pytest.approx(0.0001)


def test_unit_scale_header_tiebreak_marks_unambiguous() -> None:
    # p95 in the 1..1.5 overlap zone: magnitudes alone can't tell — header settles it
    vals = [1.1, 1.2, 1.3, 1.4]
    g = detect_unit_scale(vals, header="Return %")
    assert g.unit == "percent" and g.ambiguous is False


def test_unit_scale_overlap_without_header_hint_is_ambiguous() -> None:
    vals = [1.1, 1.2, 1.3, 1.4]
    g = detect_unit_scale(vals, header="Jan 2024")
    assert g.ambiguous is True


# ── date format: column-level proof (any first token > 12) ───────────────────
def test_date_format_proved_mmdd() -> None:
    g = detect_date_format(["01/31/2024", "02/29/2024", "12/31/2024"])
    assert g == DateFormatGuess("MDY", ambiguous=False)


def test_date_format_proved_dmy() -> None:
    g = detect_date_format(["31/01/2024", "29/02/2024"])
    assert g == DateFormatGuess("DMY", ambiguous=False)


def test_date_format_truly_ambiguous() -> None:
    g = detect_date_format(["01/02/2024", "03/04/2024"])
    assert g.ambiguous is True


def test_date_format_mixed_proofs_is_ambiguous() -> None:
    # one value proves MDY (13/…  impossible) while another proves DMY → contradictory
    g = detect_date_format(["01/13/2024", "13/01/2024"])
    assert g.ambiguous is True


# ── month headers (wide format) ───────────────────────────────────────────────
@pytest.mark.parametrize(
    ("header", "month"),
    [
        ("2024-01", "2024-01"),
        ("Jan 2024", "2024-01"),
        ("January 2024", "2024-01"),
        ("01/2024", "2024-01"),
        ("2024/01", "2024-01"),
        ("Fund Name", None),
        ("Mgmt Fee %", None),
    ],
)
def test_parse_month_header(header: str, month: str | None) -> None:
    assert parse_month_header(header) == month


# ── series gap checks ─────────────────────────────────────────────────────────
def test_missing_months_lists_gaps() -> None:
    months = ["2024-01", "2024-02", "2024-04", "2024-07"]
    assert missing_months(months) == ["2024-03", "2024-05", "2024-06"]


def test_missing_months_none_when_contiguous() -> None:
    assert missing_months(["2024-01", "2024-02", "2024-03"]) == []


def test_duplicate_months_detected() -> None:
    assert duplicate_months(["2024-01", "2024-02", "2024-01"]) == ["2024-01"]


# ── branch-coverage micro-tests (100% gate) ───────────────────────────────────
def test_unit_scale_empty_is_ambiguous_decimal() -> None:
    # no parseable magnitudes → cannot infer; abstain (line 70 empty branch)
    assert detect_unit_scale([], header="Return") == UnitGuess("decimal", 1.0, ambiguous=True)


def test_unit_scale_all_none_is_ambiguous() -> None:
    # values present but all None are filtered out → same empty branch
    assert detect_unit_scale([None, None], header="x") == UnitGuess(  # type: ignore[list-item]
        "decimal", 1.0, ambiguous=True
    )


def test_date_format_ignores_non_date_tokens() -> None:
    # a token that doesn't match the d/d/y shape is skipped (line 89-90 continue),
    # the remaining value still proves DMY
    g = detect_date_format(["", "Total", "31/01/2024"])
    assert g == DateFormatGuess("DMY", ambiguous=False)


def test_missing_months_year_rollover() -> None:
    # spans a December→January boundary → exercises _iter_months mo==13 reset (line 123)
    assert missing_months(["2024-11", "2025-02"]) == ["2024-12", "2025-01"]


def test_missing_months_empty() -> None:
    assert missing_months([]) == []  # line 128-129 empty branch


def test_parse_month_header_dash_year_month_out_of_range() -> None:
    assert parse_month_header("2024-13") is None  # line 104 range guard False


def test_parse_month_header_slash_month_out_of_range() -> None:
    assert parse_month_header("13/2024") is None  # line 107 range guard False


def test_parse_month_header_unknown_month_word() -> None:
    assert parse_month_header("zzz 2024") is None  # line 110 dict-membership False


def test_parse_cell_excel_wrapper_unquoted() -> None:
    # ="0123" without inner quotes still unwraps via the optional-quote regex
    assert parse_cell('="0123"') == CellParse(value=123.0, fixes=["excel_wrapper"], raw='="0123"')


def test_parse_cell_combined_paren_thousands() -> None:
    # paren-negative + thousands separator both recorded, in order
    assert parse_cell("(1,000.5)") == CellParse(
        value=-1000.5, fixes=["paren_negative", "thousands_separator"], raw="(1,000.5)"
    )


def test_duplicate_months_repeated_dupe_listed_once() -> None:
    # a month appearing 3× is reported a single time (dedup guard in duplicate_months)
    assert duplicate_months(["2024-01", "2024-01", "2024-01"]) == ["2024-01"]
