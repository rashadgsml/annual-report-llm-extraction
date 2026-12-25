"""Tests for the validation checks. Tiny inputs, no database, no LLM."""
from decimal import Decimal as D

import pytest

from fin_extract.schema import Extraction, Figure
from fin_extract.validate import (
    check_balance_identity, check_current_column, check_grounded, check_number_in_quote,
    check_plausible, check_unit_currency, numbers_in, to_decimal, validate_extraction,
)


# ---------- reading numbers in different formats ----------

@pytest.mark.parametrize("text, expected", [
    ("59,657", 59657),        # English thousands
    ("1.234,5", 1234.5),      # German: dot = thousands, comma = decimal
    ("1,234.5", 1234.5),      # English with decimals
    ("(48,515)", -48515),     # brackets mean negative
    ("-251", -251),
    ("–442", -442),           # en-dash used as a minus sign
    ("4,05", D("4.05")),      # two digits after the comma = decimal comma
])
def test_to_decimal_formats(text, expected):
    assert to_decimal(text) == D(str(expected))


def test_numbers_in_finds_every_number_of_a_row():
    assert numbers_in("Sales revenue [7] 59,657 61,444") == [7, 59657, 61444]


# ---------- check 1 and 2 ----------

PAGE = "Statement of Income\nSales revenue  59,657   61,444\nNet income 1,726 1,453"


def test_grounded_ignores_spacing_differences():
    assert check_grounded("Sales revenue 59,657 61,444", PAGE) is None


def test_grounded_rejects_invented_quote():
    assert check_grounded("Sales revenue 59,657 and growing", PAGE) is not None


def test_number_must_be_in_quote():
    assert check_number_in_quote(D(59657), "Sales revenue 59,657 61,444") is None
    assert check_number_in_quote(D(59675), "Sales revenue 59,657 61,444") is not None   # one digit swapped


# ---------- check 3: current-year column ----------

BASF = "Million € in Note 2025 2024 restated\nSales revenue [7] 59,657 61,444\nNet income 1,726 1,453"
BEIERSDORF = "Assets Note Dec. 31, 2024 Dec. 31, 2025\nSales 01  9,850  9,852 "          # OLDER year first!


def test_column_accepts_current_year():
    assert check_current_column(D(59657), "Sales revenue [7] 59,657 61,444", BASF, 2025) is None


def test_column_rejects_prior_year():
    reason = check_current_column(D(61444), "Sales revenue [7] 59,657 61,444", BASF, 2025)
    assert reason is not None and "59657" in reason


def test_column_handles_reversed_column_order():
    assert check_current_column(D(9852), "Sales 01  9,850  9,852", BEIERSDORF, 2025) is None
    assert check_current_column(D(9850), "Sales 01  9,850  9,852", BEIERSDORF, 2025) is not None


def test_column_ignores_percent_change_column():
    page = "Note Dec. 31, 2025 Dec. 31, 2024 Change\nNet sales 36  24,811  23,683  4.8%"
    assert check_current_column(D(24811), "Net sales 36  24,811  23,683  4.8%", page, 2025) is None


def test_column_regression_footnote_is_not_a_header():
    """Bug we hit: a footnote 'as of January 1, 2025 ...' (one year) sat closer to the row than the real header
    (like on the BASF page, where the header was ~1000 characters above the row) and was mistaken for a header."""
    filler = "\n".join(f"Other expense item number {i} {500 + i} {400 + i}" for i in range(25))
    page = (
        "Million € in Note 2025 2024 restated\n" + filler + "\nNet income 1,726 1,453\n"
        "a Classified as discontinued as of January 1, 2025. The earnings figures listed up to and "
        "including income taxes for 2024 have been restated."
    )
    assert check_current_column(D(1726), "Net income 1,726 1,453", page, 2025) is None
    assert check_current_column(D(1453), "Net income 1,726 1,453", page, 2025) is not None


def test_column_regression_page_footer_is_not_part_of_header():
    """Bug we hit: 'ANNUAL REPORT 2025' next to the header made a fake 3-year header."""
    page = "Note Dec. 31, 2025 Dec. 31, 2024 Change ANNUAL REPORT 2025\nNet sales 36  24,811  23,683  4.8%"
    assert check_current_column(D(24811), "Net sales 36  24,811  23,683  4.8%", page, 2025) is None


def test_column_says_cannot_tell_without_a_header():
    # no year header on the page: the check must NOT fail (and must not claim a pass either)
    assert check_current_column(D(999), "Revenue 59,657 61,444", "Revenue 59,657 61,444", 2025) is None


# ---------- check 4: unit and currency ----------

def test_unit_contradiction_fails():
    assert check_unit_currency("amounts in millions of euros", "thousands", "EUR") is not None
    assert check_unit_currency("amounts in Million €", "millions", "USD") is not None


def test_unit_silent_page_does_not_fail():
    assert check_unit_currency("no unit anywhere here", "millions", "EUR") is None


def test_unit_missing_in_reply_fails():
    assert check_unit_currency("Million €", None, "EUR") is not None


# ---------- balance sheet identity ----------

def test_identity_allows_rounding_difference():
    assert check_balance_identity(D(166202), D(97830), D(68371)) is None      # Siemens: off by 1


def test_identity_catches_big_difference():
    assert check_balance_identity(D(166202), D(97830), D(6837)) is not None   # lost a digit


def test_identity_cannot_tell_when_a_figure_is_missing():
    assert check_balance_identity(D(76174), None, D(34338)) is None


def test_identity_blind_spot_all_three_from_wrong_year():
    """Documented limit: three numbers from the same wrong column still balance."""
    assert check_balance_identity(D(147812), D(91581), D(56231)) is None


# ---------- plausibility ----------

OK = {"revenue": D(1000), "net_income": D(100), "total_assets": D(5000), "total_liabilities": None, "total_equity": D(2000)}


def test_plausible_flags_zero_and_negative_revenue_and_big_net_income_and_big_equity():
    assert check_plausible("total_liabilities", {**OK, "total_liabilities": D(0)}) is not None
    assert check_plausible("revenue", {**OK, "revenue": D(-5)}) is not None
    assert check_plausible("net_income", {**OK, "net_income": D(5000)}) is not None
    assert check_plausible("total_equity", {**OK, "total_equity": D(9000)}) is not None


def test_plausible_accepts_a_loss_and_normal_values():
    assert check_plausible("net_income", {**OK, "net_income": D(-300)}) is None     # losses are normal
    assert all(check_plausible(f, OK) is None for f in OK)


# ---------- the combined function ----------

PAGES = ["Income Statement\nMillion € Note 2025 2024\nRevenue 5 1,000 900\nNet income 100 90"]


def figure(value, page, quote):
    return Figure(value=D(value) if value is not None else None, page=page, quote=quote)


def make_extraction(**overrides):
    base = dict(
        company_name="X", fiscal_year=2025, currency="EUR", unit_scale="millions",
        revenue=figure(1000, 1, "Revenue 5 1,000 900"), net_income=figure(100, 1, "Net income 100 90"),
    )
    return Extraction(**{**base, **overrides})


def test_combined_verified_and_missing():
    results = validate_extraction(make_extraction(), PAGES)
    assert results["revenue"].status == "verified"
    assert results["net_income"].status == "verified"
    assert results["total_assets"].status == "missing"          # the model returned nothing -> missing, never 0


def test_combined_collects_every_reason():
    wrong = make_extraction(revenue=figure(900, 1, "Revenue 5 1,000 and rising"))
    result = validate_extraction(wrong, PAGES)["revenue"]
    assert result.status == "failed_check"
    assert "quote not found" in result.reason and "does not appear in the quote" in result.reason


def test_combined_value_without_evidence_fails():
    result = validate_extraction(make_extraction(revenue=figure(1000, None, None)), PAGES)["revenue"]
    assert result.status == "failed_check" and "evidence" in result.reason
