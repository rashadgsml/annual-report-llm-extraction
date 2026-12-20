"""Step 3: find the few pages that probably hold the income statement and the balance sheet.

Idea: score every page with simple keyword rules, keep the best few. No LLM, no magic.
"""
import re

HEAD_CHARS = 300      # the "header" of a page = its first 300 characters
MIN_DIGITS = 150      # a real statement is full of numbers; a table-of-contents page is not

# Line items that a real statement contains. Each pattern found on the page = +1 point.
INCOME_ITEMS = [
    r"revenue|sales",
    r"income before (income )?tax|profit before (income )?tax|earnings before (income )?tax",
    r"net income|profit for the (year|period)|income after tax|profit after tax|net profit",
    r"per share",
]
BALANCE_ITEMS = [
    r"total assets|total equity and liabilities|equity and liabilities",
    r"total equity|shareholders.{0,3} equity",
    r"liabilities",
    r"current assets",
    r"non-?current",
]

# A statement title in the page header = +3 points.
INCOME_TITLE = r"income statement|statements? of income|statements? of (profit|earnings)|profit or loss"
BALANCE_TITLE = r"balance sheet|statements? of financial position"

# Words in the header that mean "this is NOT the main consolidated statement" = -4 points.
DECOY_HEAD = (
    r"management report|annual financial statements|\bHGB\b|auditor|five-year|ten-year|"
    r"overview|highlights|of [A-Z][A-Za-z]+ (SE|AG)\b"     # e.g. "of BASF SE" = the parent company only
)


def score_page(text: str, items: list[str], title: str) -> int:
    if sum(ch.isdigit() for ch in text) < MIN_DIGITS:
        return 0
    head = text[:HEAD_CHARS]
    score = sum(1 for pattern in items if re.search(pattern, text, re.I))
    if re.search(title, head, re.I):
        score += 3
    if re.search(DECOY_HEAD, head, re.I):
        score -= 4
    return score


def top_pages(pages: list[str], items: list[str], title: str, n: int = 2) -> list[tuple[int, int]]:
    """Return [(page_number, score), ...] best first. Page numbers start at 1."""
    scored = [(i + 1, score_page(text, items, title)) for i, text in enumerate(pages)]
    scored = [s for s in scored if s[1] > 0]
    scored.sort(key=lambda s: (-s[1], s[0]))   # highest score first; ties -> earlier page
    return scored[:n]


def select_pages(pages: list[str]) -> dict[str, list[tuple[int, int]]]:
    return {
        "income_statement": top_pages(pages, INCOME_ITEMS, INCOME_TITLE),
        "balance_sheet": top_pages(pages, BALANCE_ITEMS, BALANCE_TITLE),
    }
