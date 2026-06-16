"""Pydantic schemas the LLM fills via strict structured outputs.

Rules baked into the shapes: every leaf nullable, provenance carried
per field as {value, source_quote, page, confidence}, numbers as DECIMAL FRACTIONS
(1.24% -> 0.0124), missing month = null never 0, YTD is its own field never December.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class ProvStr(BaseModel):
    value: str | None = None
    source_quote: str | None = Field(None, description="verbatim quote from the document with the value")
    page: int | None = Field(None, description="1-indexed page number")
    confidence: str | None = Field(None, description="high | medium | low")


class ProvNum(BaseModel):
    value: float | None = Field(
        None, description="numeric value; returns/fees as decimal fraction (1.24% -> 0.0124)"
    )
    source_quote: str | None = None
    page: int | None = None
    confidence: str | None = None


class ClassifyResult(BaseModel):
    doc_type: str = Field(description="factsheet | statement | estimate_email | returns_csv | unknown")
    confidence: str = Field(description="high | medium | low")
    reason: str


class FundIdentity(BaseModel):
    fund_name: ProvStr
    manager_firm: ProvStr
    share_class: ProvStr
    currency: ProvStr
    strategy: ProvStr
    inception: ProvStr          # e.g. "Mar 2019" as printed
    as_of: ProvStr              # e.g. "May 2026" as printed
    management_fee_pct: ProvNum  # decimal fraction: 1.75% -> 0.0175
    incentive_fee_pct: ProvNum
    hurdle: ProvStr
    high_water_mark: ProvStr
    redemption_frequency: ProvStr
    notice_days: ProvNum
    lockup_months: ProvNum
    gate_pct: ProvNum
    administrator: ProvStr
    auditor: ProvStr
    prime_brokers: ProvStr
    fund_aum: ProvStr           # as printed, e.g. "$490M"
    firm_aum: ProvStr


class ReturnCell(BaseModel):
    year: int
    month: int = Field(description="1-12")
    value: float | None = Field(None, description="decimal fraction; (1.24)% -> -0.0124; null if blank")
    is_estimate: bool = Field(False, description="true when marked with * / 'estimate'")
    source_quote: str | None = Field(None, description="the cell text as printed, e.g. '(1.24)%*'")
    page: int | None = None


class YtdCell(BaseModel):
    year: int
    value: float | None = None
    source_quote: str | None = None
    page: int | None = None


class ReturnsGrid(BaseModel):
    table_present: bool
    structure_note: str = Field(
        description="one line: orientation, year range, negative/footnote conventions"
    )
    markdown_transcription: str = Field(
        description="the table transcribed to markdown BEFORE extracting cells"
    )
    cells: list[ReturnCell]
    ytd: list[YtdCell]


class ReportedStats(BaseModel):
    annualized_return: ProvNum
    annualized_volatility: ProvNum
    sharpe_ratio: ProvNum
    max_drawdown: ProvNum
    positive_months_pct: ProvNum
    best_month: ProvNum
    worst_month: ProvNum
