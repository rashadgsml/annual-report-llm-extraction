"""The shape of what the LLM must return. Pydantic rejects anything that doesn't fit."""
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

FIELD_NAMES = ["revenue", "net_income", "total_assets", "total_liabilities", "total_equity"]


class Figure(BaseModel):
    """One number plus the evidence for it. All three are None when the figure is not found."""
    value: Decimal | None = None   # exactly as printed, in the report's own scale (NOT multiplied)
    page: int | None = None        # PDF page number, starting at 1
    quote: str | None = None       # the exact line of text the number was read from


class Extraction(BaseModel):
    company_name: str | None = None
    fiscal_year: int | None = None
    currency: str | None = None                    # e.g. "EUR"
    unit_scale: Literal["units", "thousands", "millions", "billions"] | None = None
    revenue: Figure = Figure()
    net_income: Figure = Figure()
    total_assets: Figure = Figure()
    total_liabilities: Figure = Figure()
    total_equity: Figure = Figure()
