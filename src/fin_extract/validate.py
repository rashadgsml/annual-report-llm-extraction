"""Step 5: the strict reviewer. Each check is a small function that returns None (ok) or a reason (failed)."""
import re
from dataclasses import dataclass
from decimal import Decimal

from fin_extract.schema import FIELD_NAMES, Extraction


# ---------------------------------------------------------------- reading numbers from text

# Matches things like: 59,657   1.234,5   (48,515)   -251   –442   4.05
NUMBER_PATTERN = re.compile(r"\(?[-–−]?\d+(?:[.,]\d+)*\)?")


def to_decimal(token: str) -> Decimal:
    """Turn one number as printed ('(1.234,5)', '-251', '59,657') into a Decimal."""
    negative = token.startswith("(") or token.lstrip("(")[:1] in "-–−"   # brackets or a minus sign = negative
    digits = token.strip("()-–−")

    if "," in digits and "." in digits:
        # Both appear: the LAST one is the decimal mark.  1,234.5 (English)  or  1.234,5 (German)
        decimal_mark = "," if digits.rfind(",") > digits.rfind(".") else "."
        thousands_mark = "." if decimal_mark == "," else ","
        digits = digits.replace(thousands_mark, "").replace(decimal_mark, ".")
    elif "," in digits or "." in digits:
        mark = "," if "," in digits else "."
        parts = digits.split(mark)
        # '59,657' / '1.234' (every group after the first has exactly 3 digits) -> thousands separator
        # '4,05' / '7.46' (2 digits after the mark)                           -> decimal mark
        if all(len(p) == 3 for p in parts[1:]):
            digits = "".join(parts)
        else:
            digits = ".".join(["".join(parts[:-1]), parts[-1]])

    value = Decimal(digits)
    return -value if negative else value


def numbers_in(text: str) -> list[Decimal]:
    return [to_decimal(m) for m in NUMBER_PATTERN.findall(text)]


# ---------------------------------------------------------------- check 1 and 2

def squash(text: str) -> str:
    """Collapse all runs of whitespace (spaces, tabs, line breaks, non-breaking spaces) into one space."""
    return " ".join(text.split())


def check_grounded(quote: str, page_text: str) -> str | None:
    """Check 1: the quote must really appear on the page it claims."""
    if squash(quote) in squash(page_text):
        return None
    return "quote not found on the cited page"


def check_number_in_quote(value: Decimal, quote: str) -> str | None:
    """Check 2: the number must really appear inside the quote (after normalising the format)."""
    if value in numbers_in(quote):
        return None
    return f"value {value} does not appear in the quote"


# ---------------------------------------------------------------- check 3: is it the CURRENT-year column?

YEAR = re.compile(r"\b(20\d\d)\b")
PERCENT = re.compile(r"\(?[-–−]?\d+(?:[.,]\d+)*%\)?")      # '4.8%' or '(1.9%)': a "Change" column, not a year column
MAX_GAP = 60                                                # years closer than 60 characters belong to one header


def year_header_near(page: str, quote_at: int) -> list[int]:
    """Find the column header like '2025 2024' (or '2024 2025') closest to the quote. Returns the years in printed order.

    A real header lists at least two different years, each only once. That rule skips footnotes
    ("... as of January 1, 2025 ...") and page footers ("ANNUAL REPORT 2025").
    """
    clusters, current = [], []
    for m in YEAR.finditer(page):
        pos, year = m.start(), int(m.group(1))
        too_far = current and pos - current[-1][0] > MAX_GAP
        repeated = year in [y for _, y in current]
        if current and (too_far or repeated):                # close the header and start a new group
            clusters.append(current)
            current = []
        current.append((pos, year))
    if current:
        clusters.append(current)
    clusters = [c for c in clusters if len(c) >= 2]
    if not clusters:
        return []
    nearest = min(clusters, key=lambda c: min(abs(pos - quote_at) for pos, _ in c))
    return [year for _, year in nearest]


def current_column_value(quote: str, page_text: str, fiscal_year: int) -> Decimal | None:
    """The number the quote's row shows for the current year, or None if we cannot tell."""
    page, q = squash(page_text), squash(quote)
    quote_at = page.find(q)
    if quote_at < 0:
        return None
    header = year_header_near(page, quote_at)
    if fiscal_year not in header:
        return None
    data = numbers_in(PERCENT.sub(" ", q))                   # drop '%' columns, keep the money columns
    if len(data) < len(header):
        return None
    columns = data[-len(header):]                            # one number per year column, always at the END of the row
    return columns[header.index(fiscal_year)]


def check_current_column(value: Decimal, quote: str, page_text: str, fiscal_year: int) -> str | None:
    expected = current_column_value(quote, page_text, fiscal_year)
    if expected is None:
        return None                                          # cannot tell: do not fail, do not claim a pass
    if value == expected:
        return None
    return f"value {value} is not the {fiscal_year} column (that column shows {expected})"


# ---------------------------------------------------------------- check 4: unit and currency

SCALE_WORDS = {
    "units": r"\bin units\b",
    "thousands": r"thousand|\bTEUR\b|\bT€|\bk€|\bin k\b|\btsd",
    "millions": r"million|\bmio\b|\bmn\b|€\s?m\b",
    "billions": r"billion|\bbn\b",
}
CURRENCY_WORDS = {
    "EUR": r"€|\bEUR\b|\beuro",
    "USD": r"\$|\bUSD\b|dollar",
    "GBP": r"£|\bGBP\b|pound",
    "CHF": r"\bCHF\b|franc",
}


def check_unit_currency(page_text: str, unit_scale: str | None, currency: str | None) -> str | None:
    """Fail only on a CONTRADICTION. If the page says nothing about the unit, we cannot tell (no failure)."""
    if unit_scale is None or currency is None:
        return "unit_scale or currency is missing"
    claimed = SCALE_WORDS.get(unit_scale)
    if claimed and not re.search(claimed, page_text, re.I):
        others = [s for s, p in SCALE_WORDS.items() if s != unit_scale and re.search(p, page_text, re.I)]
        if others:
            return f"page says {others[0]}, but the reply says {unit_scale}"
    claimed_cur = CURRENCY_WORDS.get(currency)
    if claimed_cur and not re.search(claimed_cur, page_text, re.I):
        others = [c for c, p in CURRENCY_WORDS.items() if c != currency and re.search(p, page_text, re.I)]
        if others:
            return f"page shows {others[0]}, but the reply says {currency}"
    return None


# ---------------------------------------------------------------- check 5: balance sheet identity

BALANCE_TOLERANCE = Decimal("0.001")      # 0.1% of total assets: absorbs rounding, still catches real mistakes


def balance_difference(assets: Decimal | None, liabilities: Decimal | None, equity: Decimal | None) -> Decimal | None:
    """assets - (liabilities + equity). None means 'cannot tell' because one of the three is missing."""
    if assets is None or liabilities is None or equity is None:
        return None
    return assets - (liabilities + equity)


def check_balance_identity(assets: Decimal | None, liabilities: Decimal | None, equity: Decimal | None) -> str | None:
    difference = balance_difference(assets, liabilities, equity)
    if difference is None:
        return None                                              # cannot tell: do not fail, do not claim a pass
    if abs(difference) <= abs(assets) * BALANCE_TOLERANCE:
        return None
    return f"assets {assets} differ from liabilities + equity by {difference} (allowed: {abs(assets) * BALANCE_TOLERANCE:.1f})"


# ---------------------------------------------------------------- check 6: does the number make sense?

def check_plausible(field_name: str, figures: dict[str, Decimal | None]) -> str | None:
    """Simple common-sense rules. A failure here means 'unusual, please look', not 'definitely wrong'.

    `figures` maps field name -> value for ONE document, e.g. {"revenue": Decimal(59657), "net_income": ...}.
    """
    value = figures.get(field_name)
    if value is None:
        return None                                   # missing: nothing to judge

    if value == 0:
        return "value is exactly 0: confirm the report really prints 0 (missing should be null)"

    revenue = figures.get("revenue")
    assets = figures.get("total_assets")

    if field_name == "revenue" and value < 0:
        return "revenue is negative"
    if field_name == "total_assets" and value < 0:
        return "total assets is negative"
    if field_name == "total_liabilities" and value < 0:
        return "total liabilities is negative"
    if field_name == "net_income" and revenue is not None and revenue > 0 and abs(value) > revenue:
        return f"net income {value} is larger than revenue {revenue}: unusual, please check"
    if field_name == "total_equity" and assets is not None and value > assets:
        return f"total equity {value} is larger than total assets {assets}: unusual, please check"
    return None


# ---------------------------------------------------------------- put it all together

@dataclass
class FieldResult:
    status: str                  # 'verified' | 'failed_check' | 'missing'
    reason: str | None = None    # failed: why. missing: why. verified: which checks could NOT run (or None)


def validate_extraction(ex: Extraction, pages: list[str]) -> dict[str, FieldResult]:
    """Run every check on every figure of one document and give each figure a status and a reason."""
    figures = {name: getattr(ex, name).value for name in FIELD_NAMES}
    failures: dict[str, list[str]] = {name: [] for name in FIELD_NAMES}      # why a field failed
    skipped: dict[str, list[str]] = {name: [] for name in FIELD_NAMES}       # which checks could not run
    results: dict[str, FieldResult] = {}

    # 1) checks that look at one figure on its own
    for name in FIELD_NAMES:
        fig = getattr(ex, name)
        if fig.value is None:
            continue                                                         # handled as 'missing' below
        if fig.page is None or fig.quote is None or not (1 <= fig.page <= len(pages)):
            failures[name].append("value has no valid page or quote as evidence")
            continue
        page = pages[fig.page - 1]
        for reason in (
            check_grounded(fig.quote, page),
            check_number_in_quote(fig.value, fig.quote),
            check_unit_currency(page, ex.unit_scale, ex.currency),
            check_plausible(name, figures),
        ):
            if reason:
                failures[name].append(reason)
        if ex.fiscal_year is None:
            skipped[name].append("column (no fiscal year)")
        elif current_column_value(fig.quote, page, ex.fiscal_year) is None:
            skipped[name].append("column (no clear year header)")
        else:
            reason = check_current_column(fig.value, fig.quote, page, ex.fiscal_year)
            if reason:
                failures[name].append(reason)

    # 2) the check that looks at three figures together
    trio = ("total_assets", "total_liabilities", "total_equity")
    reason = check_balance_identity(figures["total_assets"], figures["total_liabilities"], figures["total_equity"])
    cannot_tell = balance_difference(figures["total_assets"], figures["total_liabilities"], figures["total_equity"]) is None
    for name in trio:
        if figures[name] is None:
            continue
        if reason:
            failures[name].append(reason)
        elif cannot_tell:
            skipped[name].append("balance identity (a figure is missing)")

    # 3) turn it into one status per field
    for name in FIELD_NAMES:
        if figures[name] is None:
            results[name] = FieldResult("missing", "not found on the pages sent to the model")
        elif failures[name]:
            results[name] = FieldResult("failed_check", "; ".join(failures[name]))
        else:
            note = f"not checked: {', '.join(skipped[name])}" if skipped[name] else None
            results[name] = FieldResult("verified", note)
    return results
