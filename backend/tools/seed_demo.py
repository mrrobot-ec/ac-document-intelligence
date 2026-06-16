"""Seed the dev `docintel` database with realistic demo data.

Lets the frontend render WITHOUT the OpenAI-dependent pipelines:

* Option A (Document Intelligence): Returns Explorer / Funds / Review / Memory-audit
  screens, plus ~5 user-scope agent-memories (deterministic local embeddings) for the
  fixed ``DEMO_USER_ID``.
* Option B (Memo Builder): Universe / Dashboard / Mandate / Memos screens — a ``ready``
  fund-universe dataset with real computed ``metric_facts`` (the live MetricsService math
  over the committed benchmark snapshot — no network), a ``blocked`` dataset showing the
  remediation story, a screened mandate, and a hand-authored IC memo whose claims bind to
  the real facts (one deliberate ``mismatch`` for the fail-closed audit showcase).

Run from ``backend/``::

    uv run python -m tools.seed_demo

Idempotent: it wipes the demo entity tables (FK-safe order) at the start of a
single transaction, then re-inserts a fixed, deterministic dataset. Re-running
yields the same rows. Reads ``DATABASE_URL`` from the environment, defaulting to
the local compose DB on :5433.

ZERO OpenAI dependency: Option A inserts ORM rows directly; Option B inserts the
dataset already past the (LLM) header-mapping step and then drives the REAL benchmark,
metrics, mandate, and verifier code paths (all deterministic, LLM-free) — the only
hand-authored part is the memo prose + claim refs, which run through the real verifier.

Note: ``Document`` rows are inserted with ``source='upload'`` and a ``"[demo] "``
name prefix so they are easy to recognise as synthetic.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import random
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select, text
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.blobs import FsBlobStore
from app.adapters.orm import (
    Conversation,
    Dataset,
    Document,
    EvalResult,
    EvalRun,
    Fund,
    FundAlias,
    FundFact,
    FundShareClass,
    LLMCall,
    Memo,
    MemoClaim,
    Memory,
    Message,
    MessageClaim,
    MetricFact,
    MonthlyReturn,
    PipelineEvent,
    ReviewItem,
    Span,
    Trace,
    UniverseFund,
    UniverseReturn,
)
from app.core.settings import SINGLE_TENANT_USER_ID
from app.domain.memory_math import dedup_key

if TYPE_CHECKING:
    from app.features.benchmarks.service import BenchmarksService
    from app.features.memo.read_models import ClaimIn, ClaimRefIn, Ledger, LedgerFact, LedgerFund, MemoSection

DEFAULT_DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost:5433/docintel"
DEMO_DOC_PREFIX = "[demo] "

# Fixed demo allocator (the "user" scope for agent-memory). Sourced from the app's single-tenant
# constant (NOT a duplicated literal) so the seeded user-scope memories land under the SAME id
# AskService unions into recall — the demo "the macro fund" alias actually reaches the agent. The
# constant UUID also lets the audit UI deep-link to
# ``/api/memories?scope_type=user&scope_id=<this>`` with re-runs landing identical rows.
DEMO_USER_ID = SINGLE_TENANT_USER_ID

# Fixed seed → deterministic, stable re-runs.
RNG = random.Random(20260611)

# Review / telemetry / ask tables we own, cleared BEFORE the entity tables.
# FK-safe order (children first): memories references messages AND message_claims
# (source_message_id / source_claim_id FKs) plus itself (superseded_by), so it must
# go before both message tables; message_claims references messages AND
# monthly_returns (real FKs), so it must go before both; messages references
# conversations + traces; eval_results references eval_runs; spans/llm_calls/
# pipeline_events reference traces/documents only via app-maintained ids (no DB
# FKs) but we still clear them up-front; review_items has no DB FKs at all (the
# memory audit ReviewItems with ref_table='memories' are cleared with the rest).
TELEMETRY_DELETE_ORDER: tuple[str, ...] = (
    "memories",
    "message_claims",
    "messages",
    "conversations",
    "eval_results",
    "eval_runs",
    "llm_calls",
    "spans",
    "pipeline_events",
    "traces",
    "review_items",
)

# Tables we own, in FK-safe delete order (children first). `documents` last
# because facts/returns/aliases reference it.
DELETE_ORDER: tuple[str, ...] = (
    "monthly_returns",
    "fund_facts",
    "fund_aliases",
    "fund_share_classes",
    "funds",
)

# Option B (Memo Builder) tables, in FK-safe delete order (children first). Cleared up-front so
# re-running the seed is idempotent. memo_claim_refs → memo_claims → memos (memos.trace_id is
# ON DELETE SET NULL, so the telemetry wipe above never blocks/destroys a memo); screenings →
# mandates; metric_facts/universe_returns → universe_funds; benchmark_returns → benchmarks;
# datasets last (mandates/funds reference it, and it self-references via `supersedes`).
# benchmarks are GLOBAL + append-only in the app (the BenchmarksService never deletes), so we
# clear them here ourselves to keep re-runs stable — the seed re-persists the snapshot each run.
OPTION_B_DELETE_ORDER: tuple[str, ...] = (
    "memo_claim_refs",
    "memo_claims",
    "memos",
    "screenings",
    "mandates",
    "metric_facts",
    "universe_returns",
    "universe_funds",
    "benchmark_returns",
    "benchmarks",
    "datasets",
)

MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

# Months we seed per share class: all of 2024, Jan–Oct 2025.
RETURN_PERIODS: tuple[tuple[int, int], ...] = tuple(
    [(2024, m) for m in range(1, 13)] + [(2025, m) for m in range(1, 11)]
)


@dataclass
class ShareClassSpec:
    share_class: str
    currency: str
    # Per-strategy monthly return profile (mean, stdev) as decimal fractions.
    mean: float
    stdev: float


@dataclass
class FundSpec:
    canonical_name: str
    manager: str
    strategy: str
    inception_date: date
    aum: str
    management_fee_pct: float
    incentive_fee_pct: float
    hurdle: str
    redemption_frequency: str
    lockup_months: float
    share_classes: Sequence[ShareClassSpec]
    aliases: Sequence[tuple[str, str]] = field(default_factory=tuple)  # (alias, decided_by)


def _sc(share_class: str, currency: str, mean: float, stdev: float) -> ShareClassSpec:
    return ShareClassSpec(share_class=share_class, currency=currency, mean=mean, stdev=stdev)


# 11 funds across varied strategies. Names/managers are invented institutional
# names (NOT real firms). Return profiles vary by strategy: macro/CTA punchier,
# credit/relative-value smoother, equity L/S wider tails.
FUND_SPECS: tuple[FundSpec, ...] = (
    FundSpec(
        canonical_name="Aurelius Global Macro Fund",
        manager="Aurelius Capital Management",
        strategy="Global Macro",
        inception_date=date(2016, 3, 1),
        aum="$1.2B",
        management_fee_pct=0.02,
        incentive_fee_pct=0.20,
        hurdle="3-month SOFR",
        redemption_frequency="Monthly",
        lockup_months=12,
        share_classes=(
            _sc("I", "USD", 0.0095, 0.022),
            _sc("A", "USD", 0.0085, 0.022),
        ),
        aliases=(("Aurelius Global Macro Offshore Ltd", "llm"),),
    ),
    FundSpec(
        canonical_name="Brightwater Credit Opportunities Fund",
        manager="Brightwater Partners",
        strategy="Credit",
        inception_date=date(2015, 6, 1),
        aum="$870M",
        management_fee_pct=0.015,
        incentive_fee_pct=0.15,
        hurdle="None",
        redemption_frequency="Quarterly",
        lockup_months=12,
        share_classes=(_sc("I", "USD", 0.0072, 0.011),),
        aliases=(("Brightwater Credit Opps (Cayman)", "exact"),),
    ),
    FundSpec(
        canonical_name="Cedarwood Long/Short Equity Fund",
        manager="Cedarwood Asset Management",
        strategy="Long/Short Equity",
        inception_date=date(2017, 1, 1),
        aum="$640M",
        management_fee_pct=0.0175,
        incentive_fee_pct=0.20,
        hurdle="None",
        redemption_frequency="Monthly",
        lockup_months=6,
        share_classes=(
            _sc("I", "USD", 0.0105, 0.031),
            _sc("A", "EUR", 0.0098, 0.031),
        ),
    ),
    FundSpec(
        canonical_name="Drakon Multi-Strategy Fund",
        manager="Drakon Investment Group",
        strategy="Multi-Strategy",
        inception_date=date(2018, 4, 1),
        aum="$2.4B",
        management_fee_pct=0.02,
        incentive_fee_pct=0.20,
        hurdle="None",
        redemption_frequency="Quarterly",
        lockup_months=24,
        share_classes=(_sc("I", "USD", 0.0083, 0.013),),
        aliases=(("Drakon MultiStrat Master Fund", "fuzzy"),),
    ),
    FundSpec(
        canonical_name="Equinox Systematic Trends Fund",
        manager="Equinox Quantitative",
        strategy="Systematic/CTA",
        inception_date=date(2016, 9, 1),
        aum="$1.05B",
        management_fee_pct=0.0175,
        incentive_fee_pct=0.20,
        hurdle="None",
        redemption_frequency="Monthly",
        lockup_months=0,
        share_classes=(_sc("I", "USD", 0.0068, 0.028),),
    ),
    FundSpec(
        canonical_name="Fairmont Event-Driven Fund",
        manager="Fairmont Capital Advisors",
        strategy="Event-Driven",
        inception_date=date(2019, 2, 1),
        aum="$520M",
        management_fee_pct=0.0175,
        incentive_fee_pct=0.20,
        hurdle="5%",
        redemption_frequency="Quarterly",
        lockup_months=12,
        share_classes=(_sc("I", "USD", 0.0079, 0.016),),
        aliases=(("Fairmont Special Situations Feeder", "llm"),),
    ),
    FundSpec(
        canonical_name="Greystone Relative Value Fund",
        manager="Greystone Capital",
        strategy="Relative Value",
        inception_date=date(2015, 11, 1),
        aum="$1.6B",
        management_fee_pct=0.015,
        incentive_fee_pct=0.15,
        hurdle="3-month SOFR",
        redemption_frequency="Monthly",
        lockup_months=6,
        share_classes=(_sc("I", "USD", 0.0061, 0.009),),
    ),
    FundSpec(
        canonical_name="Halcyon Global Macro Fund",
        manager="Halcyon Macro Advisors",
        strategy="Global Macro",
        inception_date=date(2020, 1, 1),
        aum="$430M",
        management_fee_pct=0.02,
        incentive_fee_pct=0.20,
        hurdle="None",
        redemption_frequency="Monthly",
        lockup_months=12,
        share_classes=(_sc("I", "USD", 0.0088, 0.024),),
    ),
    FundSpec(
        canonical_name="Ironwood Structured Credit Fund",
        manager="Ironwood Credit Partners",
        strategy="Credit",
        inception_date=date(2017, 7, 1),
        aum="$760M",
        management_fee_pct=0.015,
        incentive_fee_pct=0.15,
        hurdle="4%",
        redemption_frequency="Quarterly",
        lockup_months=18,
        share_classes=(_sc("I", "USD", 0.0066, 0.010),),
        aliases=(
            ("Ironwood Structured Credit Offshore", "exact"),
            ("Ironwood SC Master", "fuzzy"),
        ),
    ),
    FundSpec(
        canonical_name="Juniper Equity Long/Short Fund",
        manager="Juniper Lane Capital",
        strategy="Long/Short Equity",
        inception_date=date(2018, 10, 1),
        aum="$590M",
        management_fee_pct=0.0175,
        incentive_fee_pct=0.20,
        hurdle="None",
        redemption_frequency="Monthly",
        lockup_months=6,
        share_classes=(_sc("I", "USD", 0.0101, 0.030),),
    ),
    FundSpec(
        canonical_name="Kestrel Diversified Multi-Strategy Fund",
        manager="Kestrel Asset Management",
        strategy="Multi-Strategy",
        inception_date=date(2021, 3, 1),
        aum="$980M",
        management_fee_pct=0.02,
        incentive_fee_pct=0.20,
        hurdle="None",
        redemption_frequency="Quarterly",
        lockup_months=12,
        share_classes=(_sc("I", "USD", 0.0077, 0.014),),
        aliases=(("Kestrel Diversified Feeder LP", "user"),),
    ),
)


def _gen_returns(spec: ShareClassSpec) -> Iterator[tuple[int, int, float]]:
    """Yield (year, month, return_decimal) for each seeded period.

    Gaussian around the strategy mean, clamped to a plausible band, rounded to
    4 dp (whole-basis-point precision a factsheet would print).
    """
    for year, month in RETURN_PERIODS:
        raw = RNG.gauss(spec.mean, spec.stdev)
        clamped = max(-0.045, min(0.035, raw))
        yield year, month, round(clamped, 4)


def _pct(value: float) -> str:
    """Format a decimal fraction as a signed percent string, e.g. +1.83%."""
    return f"{value * 100:+.2f}%"


def _demo_pdf(title: str) -> bytes:
    """A minimal, valid one-page PDF showing ``title`` — so clicking a demo document
    opens a real PDF instead of a blob-not-found page. Self-contained (no corpus or
    PDF library needed); the live ingest path stores real uploaded/Drive PDFs.
    """
    def _esc(s: str) -> bytes:
        return (
            s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ).encode("latin-1", "replace")

    text_obj = (
        b"BT /F1 16 Tf 72 720 Td (" + _esc(title)[:120] + b") Tj "
        b"/F1 11 Tf 0 -26 Td (Demo factsheet - seeded sample document.) Tj ET"
    )
    bodies = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(text_obj)).encode() + b" >>\nstream\n" + text_obj + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for i, body in enumerate(bodies, start=1):
        offsets.append(len(out))
        out += str(i).encode() + b" 0 obj\n" + body + b"\nendobj\n"
    xref_pos = len(out)
    out += b"xref\n0 " + str(len(bodies) + 1).encode() + b"\n0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        b"trailer\n<< /Size " + str(len(bodies) + 1).encode()
        + b" /Root 1 0 R >>\nstartxref\n" + str(xref_pos).encode() + b"\n%%EOF"
    )
    return bytes(out)


def _build_objects() -> list[object]:
    """Construct all ORM rows for the demo dataset (no DB I/O)."""
    objects: list[object] = []

    for spec in FUND_SPECS:
        # Assign ids eagerly: the ORM's Python-side `default=_uuid` only fires at
        # flush, but child rows need concrete parent FK values at construction
        # time (these models expose no relationship attributes to backfill them).
        fund = Fund(
            id=uuid.uuid4(),
            canonical_name=spec.canonical_name,
            manager=spec.manager,
            strategy=spec.strategy,
            inception_date=spec.inception_date,
        )
        short = spec.canonical_name.replace(" Fund", "")
        doc = Document(
            id=uuid.uuid4(),
            name=f"{DEMO_DOC_PREFIX}{short} — Q4 2025 Factsheet.pdf",
            mime_type="application/pdf",
            source="upload",
            doc_type="factsheet",
            status="ready",
            blob_ref=None,
        )
        objects.append(fund)
        objects.append(doc)

        # ── Monthly returns per share class ──────────────────────────────────
        for sc_spec in spec.share_classes:
            share_class = FundShareClass(
                id=uuid.uuid4(),
                fund_id=fund.id,
                share_class=sc_spec.share_class,
                currency=sc_spec.currency,
            )
            objects.append(share_class)

            periods = list(_gen_returns(sc_spec))
            # The two most recent months are estimates (estimate-email source).
            estimate_periods = {(y, m) for y, m, _ in periods[-2:]}

            for year, month, ret in periods:
                printed = _pct(ret)
                is_estimate = (year, month) in estimate_periods
                # ~6% of (non-estimate) returns flagged for review.
                flag_roll = RNG.random()
                is_flagged = (not is_estimate) and flag_roll < 0.06

                if is_flagged:
                    status = "flagged"
                    flag_reason = (
                        "quote_value_mismatch" if flag_roll < 0.03 else "ytd_reconcile_failed"
                    )
                    confidence = "medium"
                    logprob = round(RNG.uniform(0.82, 0.91), 5)
                    vote = 2
                else:
                    status = "verified"
                    flag_reason = None
                    confidence = "medium" if RNG.random() < 0.12 else "high"
                    logprob = round(RNG.uniform(0.90, 0.99), 5)
                    vote = 3 if RNG.random() < 0.8 else 2

                if is_estimate:
                    quote = (
                        f"Estimated {MONTH_NAMES[month - 1]} {year} performance for the "
                        f"{sc_spec.share_class} share class is approximately {printed} (preliminary)."
                    )
                    source_page = RNG.randint(1, 2)
                else:
                    quote = (
                        f"{MONTH_NAMES[month - 1]} {year} returned {printed} net of fees "
                        f"for the {sc_spec.share_class}-{sc_spec.currency} share class."
                    )
                    source_page = RNG.randint(2, 6)

                objects.append(
                    MonthlyReturn(
                        share_class_id=share_class.id,
                        year=year,
                        month=month,
                        return_decimal=ret,
                        is_estimate=is_estimate,
                        status=status,
                        vote_agreement=vote,
                        source_document_id=doc.id,
                        source_page=source_page,
                        source_quote=quote,
                        confidence=confidence,
                        logprob_confidence=logprob,
                        flag_reason=flag_reason,
                    )
                )

        # ── Fund facts (real keys, with provenance) ──────────────────────────
        as_of = date(2025, 9, 30)
        facts: list[tuple[str, str | None, float | None, str]] = [
            (
                "fund_aum",
                spec.aum,
                None,
                f"Assets under management were {spec.aum} as of 30 September 2025.",
            ),
            (
                "management_fee_pct",
                None,
                spec.management_fee_pct,
                f"The management fee is {spec.management_fee_pct * 100:.2f}% per annum.",
            ),
            (
                "incentive_fee_pct",
                None,
                spec.incentive_fee_pct,
                f"The incentive fee is {spec.incentive_fee_pct * 100:.0f}% of net new profits.",
            ),
            (
                "redemption_frequency",
                spec.redemption_frequency,
                None,
                f"Redemptions are permitted on a {spec.redemption_frequency.lower()} basis.",
            ),
            (
                "lockup_months",
                None,
                spec.lockup_months,
                (
                    f"Investors are subject to a {int(spec.lockup_months)}-month lock-up."
                    if spec.lockup_months
                    else "There is no lock-up period."
                ),
            ),
            ("high_water_mark", "Yes", None, "A high-water mark applies to the incentive fee."),
        ]
        # Some funds also disclose a hurdle (skip the 'None' ones for variety).
        if spec.hurdle != "None":
            facts.append(
                (
                    "hurdle",
                    spec.hurdle,
                    None,
                    f"The performance fee is subject to a hurdle of {spec.hurdle}.",
                )
            )

        for key, value_text, value_numeric, quote in facts:
            objects.append(
                FundFact(
                    fund_id=fund.id,
                    key=key,
                    value_text=value_text,
                    value_numeric=value_numeric,
                    as_of_date=as_of,
                    source_document_id=doc.id,
                    source_page=RNG.randint(1, 3),
                    source_quote=quote,
                    confidence="high",
                    logprob_confidence=round(RNG.uniform(0.93, 0.98), 5),
                    status="verified",
                    flag_reason=None,
                )
            )

        # ── Aliases (about half the funds) ───────────────────────────────────
        for alias, decided_by in spec.aliases:
            objects.append(
                FundAlias(
                    fund_id=fund.id,
                    alias=alias,
                    source_document_id=doc.id,
                    decided_by=decided_by,
                )
            )

    return objects


# ── Telemetry / review / evals / ask demo data ───────────────────────────────
# Wall-clock anchor for the synthetic telemetry. Fixed so re-runs land identical
# rows; `datetime.now` would drift the cost/day chart between runs and break the
# "re-run yields the same data" contract.
SEED_NOW = datetime(2026, 6, 11, 17, 0, 0, tzinfo=UTC)

# Per-stage pipeline profile: (span name, span/latency ms, model, in/out tokens, cost USD).
PIPELINE_STAGES: tuple[tuple[str, int, str, int, int, float], ...] = (
    ("classify", 120, "gpt-5.4-nano", 1100, 40, 0.002),
    ("extract", 850, "gpt-5.4", 4200, 1300, 0.05),
    ("verify", 150, "gpt-5.4-mini", 1800, 220, 0.01),
)
PIPELINE_EVENT_STAGES: tuple[str, ...] = (
    "discovered",
    "classified",
    "extracting",
    "verifying",
    "ready",
)


async def _seed_review_items(session: AsyncSession, counts: dict[str, int]) -> None:
    """One field review item per still-flagged monthly_return, plus 2 merge items.

    Re-queries the rows just inserted (they are flushed) so the items point at the
    real seeded ids and carry the row's own value/quote/page in suggested_value.
    """
    flagged = (
        await session.execute(
            text(
                "SELECT id, return_decimal, source_quote, source_page, flag_reason "
                "FROM monthly_returns WHERE status = 'flagged' ORDER BY id"
            )
        )
    ).all()
    for row in flagged:
        session.add(
            ReviewItem(
                kind="field",
                ref_table="monthly_returns",
                ref_id=row.id,
                failing_check=row.flag_reason or "quote_value_mismatch",
                suggested_value={
                    "value": float(row.return_decimal),
                    "quote": row.source_quote,
                    "page": row.source_page,
                    "field": "monthly_return",
                },
                resolution=None,
            )
        )
        counts["ReviewItem"] = counts.get("ReviewItem", 0) + 1

    # Two merge items from the entity resolver's gray zone, pointing at real
    # fund_aliases rows. `candidates` is what the Review merge-context renders.
    alias_rows = (
        await session.execute(
            text(
                "SELECT fa.id, fa.alias, fa.decided_by, f.id AS fund_id, "
                "f.canonical_name FROM fund_aliases fa "
                "JOIN funds f ON f.id = fa.fund_id "
                "ORDER BY fa.alias LIMIT 2"
            )
        )
    ).all()
    for row in alias_rows:
        session.add(
            ReviewItem(
                kind="merge",
                ref_table="fund_aliases",
                ref_id=row.id,
                failing_check="possible_duplicate_fund",
                suggested_value={
                    "alias": row.alias,
                    "decided_by": "llm",
                    "candidates": [
                        {"fund_id": str(row.fund_id), "canonical_name": row.canonical_name}
                    ],
                },
                resolution=None,
            )
        )
        counts["ReviewItem"] = counts.get("ReviewItem", 0) + 1


async def _seed_pipeline_telemetry(session: AsyncSession, counts: dict[str, int]) -> None:
    """A pipeline trace + 3 spans + 3 llm_calls + lifecycle events per document.

    Spans/llm_calls/pipeline_events carry a composite PK with an autoincrement
    `id`; their ids cannot be pre-assigned, so each parent span is flushed before
    its child llm_call reads `span.id`. Timestamps are spread one document per day
    across the last ~10 days so the cost/day chart has multiple buckets.
    """
    doc_rows = (
        await session.execute(
            text("SELECT id FROM documents WHERE source = 'upload' AND name LIKE :p ORDER BY id"),
            {"p": f"{DEMO_DOC_PREFIX}%"},
        )
    ).all()

    for i, doc in enumerate(doc_rows):
        # Day offset 0..9 (11 docs wrap, so a couple of days carry two docs — fine
        # for a multi-bucket chart). Each doc's spans share that day.
        day_anchor = SEED_NOW - timedelta(days=i % 10, hours=i // 10, minutes=7 * i)
        trace = Trace(
            id=uuid.uuid4(),
            kind="pipeline",
            ref_id=doc.id,
            status="ok",
            started_at=day_anchor,
            finished_at=day_anchor + timedelta(seconds=2),
        )
        session.add(trace)
        await session.flush()
        counts["Trace"] = counts.get("Trace", 0) + 1

        offset_ms = 0
        for name, duration_ms, model, in_tok, out_tok, cost in PIPELINE_STAGES:
            started = day_anchor + timedelta(milliseconds=offset_ms)
            span = Span(
                trace_id=trace.id,
                name=name,
                duration_ms=duration_ms,
                attrs={},
                started_at=started,
            )
            session.add(span)
            await session.flush()  # assign span.id before the child llm_call references it
            counts["Span"] = counts.get("Span", 0) + 1

            session.add(
                LLMCall(
                    span_id=span.id,
                    purpose=name,
                    provider="openai",
                    model=model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost,
                    latency_ms=duration_ms,
                    status="ok",
                    at=started,
                )
            )
            counts["LLMCall"] = counts.get("LLMCall", 0) + 1
            offset_ms += duration_ms

        # Lifecycle events (discovered → ... → ready), each a few ms apart.
        for j, stage in enumerate(PIPELINE_EVENT_STAGES):
            session.add(
                PipelineEvent(
                    document_id=doc.id,
                    stage=stage,
                    status="finished",
                    detail={},
                    at=day_anchor + timedelta(milliseconds=j * 50),
                )
            )
            counts["PipelineEvent"] = counts.get("PipelineEvent", 0) + 1


async def _seed_evals(session: AsyncSession, counts: dict[str, int]) -> None:
    """Three eval runs (one per model) with ~12 results each for the comparison table."""
    doc_rows = (
        await session.execute(
            text("SELECT id FROM documents WHERE source = 'upload' AND name LIKE :p ORDER BY id"),
            {"p": f"{DEMO_DOC_PREFIX}%"},
        )
    ).all()
    doc_ids = [r.id for r in doc_rows]

    fields = ("monthly_return", "management_fee_pct", "fund_aum", "incentive_fee_pct")
    expected_by_field: dict[str, dict[str, object]] = {
        "monthly_return": {"value": 0.0124},
        "management_fee_pct": {"value": 0.02},
        "fund_aum": {"value": "$1.2B"},
        "incentive_fee_pct": {"value": 0.20},
    }
    # (model, scores, number of failing results out of 12).
    run_specs: tuple[tuple[str, dict[str, float], int], ...] = (
        (
            "gpt-5.4",
            {
                "field_accuracy": 0.94,
                "quote_verified": 0.97,
                "hallucination_rate": 0.01,
                "ytd_checks_passed": 0.99,
            },
            1,
        ),
        (
            "gpt-5.4-mini",
            {
                "field_accuracy": 0.90,
                "quote_verified": 0.94,
                "hallucination_rate": 0.03,
                "ytd_checks_passed": 0.96,
            },
            2,
        ),
        (
            "gpt-5.4-nano",
            {
                "field_accuracy": 0.86,
                "quote_verified": 0.90,
                "hallucination_rate": 0.05,
                "ytd_checks_passed": 0.93,
            },
            2,
        ),
    )

    for run_idx, (model, scores, n_fail) in enumerate(run_specs):
        started = SEED_NOW - timedelta(days=run_idx, hours=3)
        run = EvalRun(
            id=uuid.uuid4(),
            suite="golden",
            model=model,
            scores=scores,
            started_at=started,
            finished_at=started + timedelta(minutes=4),
        )
        session.add(run)
        await session.flush()  # run must exist before its result rows (FK eval_results.run_id)
        counts["EvalRun"] = counts.get("EvalRun", 0) + 1

        for k in range(12):
            field_name = fields[k % len(fields)]
            expected = dict(expected_by_field[field_name])
            # The last `n_fail` results fail (got != expected); the rest pass.
            passed = k < (12 - n_fail)
            if passed:
                got = dict(expected)
                detail: dict[str, object] = {"match": True}
            else:
                exp_val = expected["value"]
                got_val = (
                    round(float(exp_val) * 1.1, 4)
                    if isinstance(exp_val, (int, float))
                    else "$1.3B"
                )
                got = {"value": got_val}
                detail = {"match": False, "reason": "value_mismatch"}
            session.add(
                EvalResult(
                    run_id=run.id,
                    document_id=doc_ids[k % len(doc_ids)] if doc_ids else None,
                    field=field_name,
                    expected=expected,
                    got=got,
                    comparator="exact",
                    passed=passed,
                    detail=detail,
                )
            )
            counts["EvalResult"] = counts.get("EvalResult", 0) + 1


async def _seed_ask_conversation(session: AsyncSession, counts: dict[str, int]) -> None:
    """A demoable Ask conversation: user+assistant messages, a grounded trace, claims.

    Picks two real Jan-2025 macro returns to ground the assistant's claims, so the
    trace drawer and citation chips render against live ids without an LLM call.
    """
    macro_returns = (
        await session.execute(
            text(
                "SELECT mr.id, mr.return_decimal, f.canonical_name "
                "FROM monthly_returns mr "
                "JOIN fund_share_classes sc ON sc.id = mr.share_class_id "
                "JOIN funds f ON f.id = sc.fund_id "
                "WHERE mr.year = 2025 AND mr.month = 1 "
                "AND f.strategy = 'Global Macro' AND mr.superseded_by IS NULL "
                "ORDER BY mr.return_decimal DESC LIMIT 2"
            )
        )
    ).all()

    started = SEED_NOW - timedelta(hours=1)
    ask_trace = Trace(
        id=uuid.uuid4(),
        kind="ask",
        ref_id=None,
        status="ok",
        started_at=started,
        finished_at=started + timedelta(seconds=5),
    )
    session.add(ask_trace)
    counts["Trace"] = counts.get("Trace", 0) + 1

    conversation = Conversation(
        id=uuid.uuid4(),
        title="Which macro funds were up in January 2025?",
    )
    session.add(conversation)
    # Flush trace + conversation before messages: messages FK both
    # (conversation_id, trace_id) and a batched insert could otherwise order a
    # child before its parent within one flush.
    await session.flush()
    counts["Conversation"] = counts.get("Conversation", 0) + 1

    question = "Which macro funds were up in January 2025?"
    # User message slightly before the assistant so chronological order is stable.
    session.add(
        Message(
            id=uuid.uuid4(),
            conversation_id=conversation.id,
            role="user",
            content=question,
        )
    )
    # Build the prose from the SAME returns the claims are grounded to, so the answer
    # text and the citation chips never disagree.
    answer_text = (
        "In January 2025, "
        + " and ".join(
            f"{mr.canonical_name} returned {mr.return_decimal * 100:+.2f}%"
            for mr in macro_returns
        )
        + " — both net of fees. Returns are verified against the source factsheets."
    )
    assistant = Message(
        id=uuid.uuid4(),
        conversation_id=conversation.id,
        role="assistant",
        content=answer_text,
        trace_id=ask_trace.id,
    )
    session.add(assistant)
    counts["Message"] = counts.get("Message", 0) + 2
    await session.flush()  # assistant.id needed for the claims below

    # Two grounded claims on real Jan-2025 macro returns + one unverified.
    for mr in macro_returns:
        session.add(
            MessageClaim(
                message_id=assistant.id,
                claim_text=(
                    f"{mr.canonical_name} returned {mr.return_decimal * 100:+.2f}% "
                    f"in January 2025."
                ),
                ref_kind="return",
                monthly_return_id=mr.id,
                status="grounded",
            )
        )
        counts["MessageClaim"] = counts.get("MessageClaim", 0) + 1
    session.add(
        MessageClaim(
            message_id=assistant.id,
            claim_text="Both figures are net of fees.",
            ref_kind="none",
            status="unverified",
        )
    )
    counts["MessageClaim"] = counts.get("MessageClaim", 0) + 1

    # Trace shape: root ask_turn span → child run_query span; one llm_call on root.
    root_span = Span(
        trace_id=ask_trace.id,
        name="ask_turn",
        duration_ms=4200,
        attrs={},
        started_at=started,
    )
    session.add(root_span)
    await session.flush()  # root_span.id needed for the child span + llm_call
    counts["Span"] = counts.get("Span", 0) + 1

    child_span = Span(
        trace_id=ask_trace.id,
        parent_id=root_span.id,
        name="run_query",
        duration_ms=180,
        attrs={
            "sql": (
                "SELECT mr.id, f.canonical_name, mr.return_decimal "
                "FROM monthly_returns mr JOIN fund_share_classes sc "
                "ON sc.id = mr.share_class_id JOIN funds f ON f.id = sc.fund_id "
                "WHERE mr.month = 1 AND mr.year = 2025 AND f.strategy = 'Global Macro'"
            ),
            "rows": 2,
        },
        started_at=started + timedelta(milliseconds=200),
    )
    session.add(child_span)
    counts["Span"] = counts.get("Span", 0) + 1

    session.add(
        LLMCall(
            span_id=root_span.id,
            purpose="ask_turn",
            provider="openai",
            model="gpt-5.4-mini",
            input_tokens=900,
            output_tokens=120,
            cost_usd=0.0012,
            latency_ms=4000,
            status="ok",
            at=started,
        )
    )
    counts["LLMCall"] = counts.get("LLMCall", 0) + 1


def _embed_local(value: str) -> list[float]:
    """Deterministic 1536-dim embedding from a SHA-256 of the text — NO network/keys.

    Replicates ``tests/fakes.py:FakeLLM.embed`` exactly (sha256 → 32 bytes mapped to [-1, 1) →
    tiled 48× = 1536 dims = ``EMBED_DIM``) so a seeded memory's vector matches what the FakeLLM
    would produce in tests. The few lines are replicated here rather than imported from ``tests``
    because the wheel packages only ``app`` and there is no ``tools→tests`` import precedent —
    keep in sync with ``FakeLLM.embed`` (pinned by ``test_seed_parity``). With a live
    ``OPENAI_API_KEY`` the Ask flow writes real-embedding memories through
    ``MemoryService.remember``; these local-vector seeds make the audit UI + user-scope recall
    demonstrable WITHOUT keys.
    """
    digest = hashlib.sha256(value.encode()).digest()
    return [(b - 128) / 128.0 for b in digest] * 48  # 32 * 48 = 1536 dims


# Demo agent-memories for the fixed DEMO_USER_ID (scope_type='user'). Subjects/predicates are
# authored already-normalized (lowercase/stripped), but ``_seed_memories`` still runs each through
# ``memory_math.dedup_key`` before storing — the SAME normalization ``MemoryService.remember``
# applies — so a future un-normalized spec row can't drift outside the app's dedup story and these
# rows stay indistinguishable from ones the Ask flow writes. Fund references use the EXACT
# canonical names from FUND_SPECS. importance follows the prompt's 1..10 ordinal (10 =
# mandate-critical). (subject, predicate, fact_text, importance).
DEMO_MEMORY_SPECS: tuple[tuple[str, str, str, int], ...] = (
    (
        "mandate",
        "risk_limit",
        "Target portfolio vol ≤ 8%; monthly liquidity preferred.",
        9,
    ),
    (
        "watchlist",
        "watchlist_membership",
        "Watchlist: Aurelius Global Macro Fund, Brightwater Credit Opportunities Fund.",
        8,
    ),
    (
        "the macro fund",
        "alias_of",
        "'the macro fund' means Aurelius Global Macro Fund.",
        7,
    ),
    (
        "reporting",
        "report_format",
        "Report returns net of fees.",
        6,
    ),
    (
        "aurelius global macro",
        "nav_reporting",
        "Aurelius reports NAV with a ~15-day lag.",
        5,
    ),
)


async def _seed_memories(session: AsyncSession, counts: dict[str, int]) -> None:
    """Insert the demo agent-memories for DEMO_USER_ID, with deterministic local embeddings.

    Provenance: the watchlist + alias memories are linked to the seeded Ask conversation (the
    assistant message and one grounded claim, re-queried like the other helpers re-query flushed
    ids) so the audit drawer shows a real source row; the rest carry NULL provenance (the audit
    surface tolerates it — manually-seeded/system memories have no source). Embeddings are local
    deterministic vectors (see ``_embed_local``), so user-scope recall is demonstrable WITHOUT an
    OpenAI key. Must run AFTER ``_seed_ask_conversation`` (it depends on the assistant message /
    claim being flushed).
    """
    assistant = (
        await session.execute(
            text("SELECT id FROM messages WHERE role = 'assistant' ORDER BY created_at LIMIT 1")
        )
    ).first()
    grounded_claim = (
        await session.execute(
            text(
                "SELECT id FROM message_claims WHERE status = 'grounded' "
                "ORDER BY claim_text LIMIT 1"
            )
        )
    ).first()
    source_message_id = assistant.id if assistant is not None else None
    source_claim_id = grounded_claim.id if grounded_claim is not None else None

    for raw_subject, raw_predicate, fact_text, importance in DEMO_MEMORY_SPECS:
        # Normalize subject/predicate through the SAME dedup_key MemoryService.remember uses, so a
        # seeded row's stored keys are byte-identical to an Ask-written one (parity, not author
        # discipline). scope_id is irrelevant to the normalized parts, so pass None — exactly as
        # remember does.
        _, _, subject, predicate = dedup_key("user", None, raw_subject, raw_predicate)
        # Link the watchlist + alias memories to the seeded Ask turn for a demoable provenance
        # trail; leave the mandate/format/NAV-lag rows with NULL source (system/manual memories).
        linked = subject in ("watchlist", "the macro fund")
        session.add(
            Memory(
                scope_type="user",
                scope_id=DEMO_USER_ID,
                mem_type="semantic",
                fact_text=fact_text,
                subject=subject,
                predicate=predicate,
                embedding=_embed_local(fact_text),
                importance=importance,
                source_message_id=source_message_id if linked else None,
                source_claim_id=source_claim_id if linked else None,
            )
        )
        counts["Memory"] = counts.get("Memory", 0) + 1


# ── Option B: Memo Builder demo (Universe / Dashboard / Mandate / Memos) ──────
# Fixed UUIDs so re-runs land identical ids and the script-writer / deep-links are stable.
DS_READY_ID = uuid.UUID("b0000000-0000-4000-8000-000000000001")
DS_BLOCKED_ID = uuid.UUID("b0000000-0000-4000-8000-000000000002")
MANDATE_ID = uuid.UUID("b0000000-0000-4000-8000-000000000010")
MEMO_ID = uuid.UUID("b0000000-0000-4000-8000-000000000020")

DS_READY_NAME = "Global Diversifiers — 2023–2026"
DS_BLOCKED_NAME = "Frontier Opportunities — Q1 2026 intake"
MANDATE_NAME = "Low-vol diversifier, quarterly liquidity"

# The ``ready`` dataset's monthly-return window: 36 months, 2023-06 .. 2026-05 (>= 36 so
# benchmark-relative facts are NOT flagged "short common window" against the SP500TR snapshot,
# which covers 2016-08 .. 2026-06). First-of-month dates, the shape UniverseReturn expects.
B_RETURN_MONTHS: tuple[date, ...] = tuple(
    date(y, m, 1)
    for y in (2023, 2024, 2025, 2026)
    for m in range(1, 13)
    if date(2023, 6, 1) <= date(y, m, 1) <= date(2026, 5, 1)
)

def _b_rng_for(name: str) -> random.Random:
    """A fresh per-fund RNG seeded from the fund name + a fixed salt — so each fund's returns are
    deterministic and INDEPENDENT of call order/count. (A single shared stream would diverge the
    CSV bytes from the DB rows, since the two are generated by separate passes.)"""
    seed = int(hashlib.sha256(f"optionB:{name}".encode()).hexdigest()[:12], 16)
    return random.Random(seed)


@dataclass
class UniverseFundSpec:
    """One fund row in the demo universe CSV (already parsed → no LLM mapping needed)."""

    name: str
    strategy: str
    mean: float          # monthly return profile
    stdev: float
    aum_musd: float
    management_fee_pct: float
    incentive_fee_pct: float
    redemption_frequency: str
    notice_days: float
    gate_pct: float | None
    lockup_months: float
    notes: str
    # When True, force a deep drawdown stretch so the drawdown chart + Calmar are non-trivial and
    # the fund's vol clears the mandate's vol ceiling (a visible hard-filter FAIL in the matrix).
    high_vol: bool = False


# 9 funds reusing the Option A institutional names (cross-product coherence). Profiles vary by
# strategy: relative-value/credit smooth + liquid, macro/CTA punchier, L/S equity wide + one
# illiquid gated name (Cedarwood) that FAILS a "quarterly liquidity" mandate, and one high-vol
# name (Juniper) that FAILS the vol ceiling — so the screening matrix shows real pass AND fail.
UNIVERSE_FUND_SPECS: tuple[UniverseFundSpec, ...] = (
    UniverseFundSpec(
        name="Greystone Relative Value Fund", strategy="Relative Value",
        mean=0.0072, stdev=0.009, aum_musd=1600.0, management_fee_pct=1.5,
        incentive_fee_pct=15.0, redemption_frequency="Monthly", notice_days=30,
        gate_pct=None, lockup_months=3,
        notes="Carry-and-roll relative value; tight risk budget, low gross. Effective "
              "liquidity ~150 days clears the mandate.",
    ),
    UniverseFundSpec(
        name="Brightwater Credit Opportunities Fund", strategy="Credit",
        mean=0.0079, stdev=0.011, aum_musd=870.0, management_fee_pct=1.5,
        incentive_fee_pct=15.0, redemption_frequency="Quarterly", notice_days=45,
        gate_pct=None, lockup_months=0,
        notes="Performing + stressed credit; quarterly dealing, no lock-up.",
    ),
    UniverseFundSpec(
        name="Ironwood Structured Credit Fund", strategy="Credit",
        mean=0.0074, stdev=0.010, aum_musd=760.0, management_fee_pct=1.5,
        incentive_fee_pct=15.0, redemption_frequency="Quarterly", notice_days=30,
        gate_pct=None, lockup_months=0,
        notes="Securitized / structured credit; smooth, high risk-adjusted return.",
    ),
    UniverseFundSpec(
        name="Kestrel Diversified Multi-Strategy Fund", strategy="Multi-Strategy",
        mean=0.0081, stdev=0.014, aum_musd=980.0, management_fee_pct=2.0,
        incentive_fee_pct=20.0, redemption_frequency="Quarterly", notice_days=45,
        gate_pct=None, lockup_months=0,
        notes="Pod multi-strat; market-neutral sleeves with centralized risk.",
    ),
    UniverseFundSpec(
        name="Drakon Multi-Strategy Fund", strategy="Multi-Strategy",
        mean=0.0086, stdev=0.013, aum_musd=4800.0, management_fee_pct=2.0,
        incentive_fee_pct=20.0, redemption_frequency="Quarterly", notice_days=45,
        gate_pct=None, lockup_months=6,
        notes="Large multi-strat platform; AUM far above the peer median (outlier flag).",
    ),
    UniverseFundSpec(
        name="Aurelius Global Macro Fund", strategy="Global Macro",
        mean=0.0098, stdev=0.022, aum_musd=1200.0, management_fee_pct=2.0,
        incentive_fee_pct=20.0, redemption_frequency="Monthly", notice_days=15,
        gate_pct=None, lockup_months=0,
        notes="Discretionary global macro; liquid, monthly dealing, no lock-up.",
    ),
    UniverseFundSpec(
        name="Equinox Systematic Trends Fund", strategy="Systematic/CTA",
        mean=0.0094, stdev=0.024, aum_musd=1050.0, management_fee_pct=1.75,
        incentive_fee_pct=20.0, redemption_frequency="Monthly", notice_days=5,
        gate_pct=None, lockup_months=0,
        notes="Trend-following CTA; daily-liquid futures, crisis-alpha profile.",
    ),
    UniverseFundSpec(
        name="Cedarwood Long/Short Equity Fund", strategy="Long/Short Equity",
        mean=0.0105, stdev=0.031, aum_musd=640.0, management_fee_pct=1.75,
        incentive_fee_pct=20.0, redemption_frequency="Quarterly", notice_days=90,
        gate_pct=25.0, lockup_months=12,
        notes="Concentrated L/S equity; 90-day notice + 25% investor-level gate + 12-month "
              "lock → illiquid, FAILS the mandate liquidity ceiling.",
    ),
    UniverseFundSpec(
        name="Juniper Equity Long/Short Fund", strategy="Long/Short Equity",
        mean=0.0101, stdev=0.030, aum_musd=590.0, management_fee_pct=1.75,
        incentive_fee_pct=20.0, redemption_frequency="Monthly", notice_days=30,
        gate_pct=None, lockup_months=0,
        notes="Higher-beta L/S equity; realized vol runs above the low-vol mandate ceiling "
              "(FAILS the vol filter despite monthly liquidity).",
    ),
)


def _b_returns(spec: UniverseFundSpec) -> list[tuple[date, float]]:
    """Deterministic monthly returns for one universe fund (decimal fractions, 4 dp).

    Gaussian around the strategy profile, clamped to a plausible band. ``high_vol`` funds get a
    sharper distribution plus a forced 3-month drawdown stretch (months 13–15) so the dashboard's
    drawdown/heatmap charts and Calmar are visibly non-trivial and the fund's realized vol clears
    a low-vol mandate ceiling (a real hard-filter FAIL).
    """
    rng = _b_rng_for(spec.name)
    out: list[tuple[date, float]] = []
    for i, month in enumerate(B_RETURN_MONTHS):
        # high_vol funds get a wider distribution (realized annual vol clears an 18% ceiling) plus a
        # forced 3-month drawdown stretch — so the dashboard drawdown/heatmap charts are visibly
        # non-trivial AND the fund fails the low-vol mandate (a real hard-filter FAIL in the matrix).
        mean = (spec.mean + 0.004) if spec.high_vol else spec.mean  # lift mean so net stays positive
        stdev = spec.stdev * (1.95 if spec.high_vol else 1.0)
        raw = rng.gauss(mean, stdev)
        if spec.high_vol and 12 <= i <= 14:  # forced drawdown stretch (a visible dip)
            raw = rng.uniform(-0.085, -0.045)
        out.append((month, round(max(-0.14, min(0.12, raw)), 4)))
    return out


# Juniper is the high-vol / drawdown showcase fund (last spec). Marked here to keep the spec
# table above declarative.
UNIVERSE_FUND_SPECS = tuple(
    (spec if spec.name != "Juniper Equity Long/Short Fund"
     else UniverseFundSpec(**{**spec.__dict__, "high_vol": True}))
    for spec in UNIVERSE_FUND_SPECS
)


def _b_csv_bytes(specs: Sequence[UniverseFundSpec]) -> bytes:
    """A real fund-universe CSV matching the seeded mapping/funds — so the dataset's stored
    ``blob_ref`` resolves to genuine bytes (re-validation / download works) without ever needing
    the LLM mapping step. Header order mirrors ``B_MAPPING`` exactly."""
    month_cols = [m.strftime("%Y-%m") for m in B_RETURN_MONTHS]
    header = [
        "Fund", "Strategy", "Mgmt Fee %", "Perf Fee %", "AUM ($mm)",
        "Redemption", "Notice (days)", "Gate %", "Lock-up (mo)", "Notes", *month_cols,
    ]
    lines = [",".join(header)]
    for spec in specs:
        returns = dict(_b_returns(spec))
        cells = [
            _csv_quote(spec.name), spec.strategy, f"{spec.management_fee_pct:.2f}",
            f"{spec.incentive_fee_pct:.0f}", f"{spec.aum_musd:.0f}", spec.redemption_frequency,
            f"{spec.notice_days:.0f}", "" if spec.gate_pct is None else f"{spec.gate_pct:.0f}",
            f"{spec.lockup_months:.0f}", _csv_quote(spec.notes),
            *[f"{returns[m] * 100:.2f}%" for m in B_RETURN_MONTHS],
        ]
        lines.append(",".join(cells))
    return ("\n".join(lines) + "\n").encode("utf-8")


def _csv_quote(value: str) -> str:
    return f'"{value}"' if ("," in value or '"' in value) else value


# The header→canonical mapping the LLM would have produced (auto_applied=high confidence). Stored
# verbatim into ``datasets.mapping_json`` so DatasetDetail renders the mapping table; the seed
# inserts the parsed funds/returns directly rather than re-running ``_validate``.
def _b_mapping_json() -> dict[str, object]:
    mappings: list[dict[str, object]] = [
        {"source_header": "Fund", "canonical": "fund_name", "month": None, "confidence": "high"},
        {"source_header": "Strategy", "canonical": "strategy", "month": None, "confidence": "high"},
        {"source_header": "Mgmt Fee %", "canonical": "management_fee_pct", "month": None,
         "confidence": "high"},
        {"source_header": "Perf Fee %", "canonical": "incentive_fee_pct", "month": None,
         "confidence": "high"},
        {"source_header": "AUM ($mm)", "canonical": "aum_musd", "month": None, "confidence": "high"},
        {"source_header": "Redemption", "canonical": "redemption_frequency", "month": None,
         "confidence": "high"},
        {"source_header": "Notice (days)", "canonical": "notice_days", "month": None,
         "confidence": "high"},
        {"source_header": "Gate %", "canonical": "gate_pct", "month": None, "confidence": "high"},
        {"source_header": "Lock-up (mo)", "canonical": "lockup_months", "month": None,
         "confidence": "high"},
        {"source_header": "Notes", "canonical": "notes", "month": None, "confidence": "high"},
    ]
    for m in B_RETURN_MONTHS:
        mappings.append({"source_header": m.strftime("%Y-%m"), "canonical": "return_month",
                         "month": m.strftime("%Y-%m"), "confidence": "high"})
    return {"mapping": {"mappings": mappings}, "auto_applied": True}


def _b_validation_report_ready(n_funds: int, n_returns: int) -> dict[str, object]:
    """A clean validation report (one informational unit-conversion fix) for the ready dataset —
    the shape ``ValidationReport`` serializes, so DatasetDetail's validation panel renders."""
    return {
        "issues": [{
            "severity": "fix_applied", "rule": "unit_conversion",
            "detail": "return block: percent → decimal", "fund": None, "column": None, "row": None,
        }],
        "fix_changelog": [f"converted {n_returns} return values from percent to decimal"],
        "n_funds": n_funds, "n_returns": n_returns, "blockers": 0, "warnings": 0, "fixes": 1,
    }


def _b_validation_report_blocked() -> dict[str, object]:
    """A blocked validation report with a duplicate-month blocker + a couple of warnings — the
    remediation story for the Universe screen's blocked card."""
    return {
        "issues": [
            {"severity": "blocker", "rule": "duplicate_month",
             "detail": "Solstice Frontier Fund: duplicated month 2026-02",
             "fund": "Solstice Frontier Fund", "column": None, "row": 2},
            {"severity": "warning", "rule": "short_track",
             "detail": "Solstice Frontier Fund: only 6 months (no annualization)",
             "fund": "Solstice Frontier Fund", "column": None, "row": 2},
            {"severity": "warning", "rule": "non_numeric_cell",
             "detail": "Meridian Tactical Fund 2026-01: 'n/a'",
             "fund": "Meridian Tactical Fund", "column": "2026-01", "row": 3},
        ],
        "fix_changelog": [],
        "n_funds": 2, "n_returns": 11, "blockers": 1, "warnings": 2, "fixes": 0,
    }


class _RaisingMarketData:
    """A MarketDataClient whose every call raises → BenchmarksService falls back to the committed
    snapshot (fixtures/benchmarks_snapshot.json). This is the keyless/no-network path: identical to
    ``FakeMarketData(fail=True)`` but local to the seed (the wheel packages only ``app``)."""

    async def fred_monthly(self, series_id: str) -> dict[str, float]:
        raise RuntimeError("seed: no network — use snapshot")

    async def yahoo_monthly_returns(self, ticker: str) -> dict[str, float]:
        raise RuntimeError("seed: no network — use snapshot")


def _b_fee_terms(spec: UniverseFundSpec) -> dict[str, object]:
    """Mirror what universe ``_validate`` stores in ``fee_terms`` (parsed numerics only)."""
    return {
        "management_fee_pct": spec.management_fee_pct,
        "incentive_fee_pct": spec.incentive_fee_pct,
        "aum_musd": spec.aum_musd,
    }


def _b_liquidity_terms(spec: UniverseFundSpec) -> dict[str, object]:
    """Mirror what universe ``_validate`` stores in ``liquidity_terms``."""
    terms: dict[str, object] = {
        "redemption_frequency": spec.redemption_frequency,
        "notice_days": spec.notice_days,
        "lockup_months": spec.lockup_months,
    }
    if spec.gate_pct is not None:
        terms["gate_pct"] = spec.gate_pct
    return terms


async def _seed_b_datasets(session: AsyncSession, counts: dict[str, int], blobs: FsBlobStore) -> None:
    """Insert the ready + blocked datasets with their funds/returns directly (skips the LLM mapping).

    The ready dataset is created at ``status='validated'`` so the REAL MetricsService.compute (run
    later, against a committed session) can transition it to ``ready`` exactly as the worker does.
    """
    # ── ready dataset: real CSV blob + mapping + clean validation, funds + 36m returns ──
    csv_bytes = _b_csv_bytes(UNIVERSE_FUND_SPECS)
    ready_ref = blobs.save(csv_bytes, suffix=".csv")
    n_returns = len(UNIVERSE_FUND_SPECS) * len(B_RETURN_MONTHS)
    session.add(Dataset(
        id=DS_READY_ID, name=DS_READY_NAME, source="upload", status="validated",
        blob_ref=ready_ref, mapping_json=_b_mapping_json(),
        validation_report_json=_b_validation_report_ready(len(UNIVERSE_FUND_SPECS), n_returns),
    ))
    counts["Dataset"] = counts.get("Dataset", 0) + 1
    await session.flush()

    for source_row, spec in enumerate(UNIVERSE_FUND_SPECS, start=1):
        uf = UniverseFund(
            dataset_id=DS_READY_ID, name=spec.name, strategy=spec.strategy,
            fee_terms=_b_fee_terms(spec), liquidity_terms=_b_liquidity_terms(spec),
            qualitative_notes=spec.notes, source_row=source_row,
        )
        session.add(uf)
        await session.flush()
        counts["UniverseFund"] = counts.get("UniverseFund", 0) + 1
        for month, value in _b_returns(spec):
            col = month.strftime("%Y-%m")
            session.add(UniverseReturn(
                universe_fund_id=uf.id, month=month, return_decimal=value,
                raw_value=f"{value * 100:.2f}%", source_row=source_row, source_col=col,
                issues=None,
            ))
            counts["UniverseReturn"] = counts.get("UniverseReturn", 0) + 1

    # ── blocked dataset: the remediation story (a duplicate-month blocker) ──
    blocked_specs = (
        UniverseFundSpec(
            name="Solstice Frontier Fund", strategy="Emerging Markets",
            mean=0.009, stdev=0.04, aum_musd=180.0, management_fee_pct=2.0, incentive_fee_pct=20.0,
            redemption_frequency="Quarterly", notice_days=90, gate_pct=None, lockup_months=12,
            notes="Six-month track; a duplicated February cell blocks the load.",
        ),
        UniverseFundSpec(
            name="Meridian Tactical Fund", strategy="Tactical Allocation",
            mean=0.006, stdev=0.02, aum_musd=320.0, management_fee_pct=1.5, incentive_fee_pct=15.0,
            redemption_frequency="Monthly", notice_days=30, gate_pct=None, lockup_months=0,
            notes="One non-numeric ('n/a') cell flagged; otherwise clean.",
        ),
    )
    blocked_csv = _b_csv_bytes(blocked_specs)
    blocked_ref = blobs.save(blocked_csv, suffix=".csv")
    session.add(Dataset(
        id=DS_BLOCKED_ID, name=DS_BLOCKED_NAME, source="upload", status="blocked",
        blob_ref=blocked_ref, mapping_json=_b_mapping_json(),
        validation_report_json=_b_validation_report_blocked(),
    ))
    counts["Dataset"] = counts.get("Dataset", 0) + 1
    # A couple of funds so the blocked card lists names (no metrics run — it never reaches compute).
    for source_row, spec in enumerate(blocked_specs, start=1):
        session.add(UniverseFund(
            dataset_id=DS_BLOCKED_ID, name=spec.name, strategy=spec.strategy,
            fee_terms=_b_fee_terms(spec), liquidity_terms=_b_liquidity_terms(spec),
            qualitative_notes=spec.notes, source_row=source_row,
        ))
        counts["UniverseFund"] = counts.get("UniverseFund", 0) + 1
    await session.flush()


def _build_benchmarks_service(
    session_factory: async_sessionmaker[AsyncSession],
) -> BenchmarksService:
    """Construct the REAL BenchmarksService wired to the seed's engine + a raising market-data
    client (forces the committed snapshot, no network), the way the worker tasks build it."""
    from app.adapters.clock import SystemClock
    from app.features.benchmarks.service import BenchmarksService

    return BenchmarksService(
        session_factory=session_factory, market_data=_RaisingMarketData(),
        clock=SystemClock(),
    )


async def _seed_b_metrics(session_factory: async_sessionmaker[AsyncSession]) -> uuid.UUID:
    """Run the REAL MetricsService.compute over the ready dataset (pure math + snapshot benchmark,
    NO OpenAI). Persists real ``metric_facts`` under a fresh run_id and flips the dataset to
    ``ready`` — exactly the worker path. Returns the run_id."""
    from app.features.metrics.service import MetricsService

    benchmarks = _build_benchmarks_service(session_factory)
    metrics = MetricsService(session_factory=session_factory, benchmarks=benchmarks)
    return await metrics.compute(DS_READY_ID)


async def _seed_b_mandate(session_factory: async_sessionmaker[AsyncSession]) -> uuid.UUID:
    """Create the demo mandate via the REAL MandatesService (deterministic scoring, NO LLM).

    The mandate is authored to produce BOTH passers and visible fails: a ``semi_liquid`` ceiling
    fails Cedarwood (90-day notice + 25% gate + 12-month lock → illiquid), and an 18% vol ceiling
    fails the high-vol L/S name (Juniper) — so the pass/fail matrix is non-trivial (7 pass, 2 fail)
    and the >=3 passers let peer z-scoring produce a real ranked shortlist. Uses the fixed
    MANDATE_ID by rebinding the service-minted row after screening.
    """
    from app.features.mandates.read_models import CreateMandateBody, MandateParamsIn
    from app.features.mandates.service import MandatesService

    params = MandateParamsIn(
        max_liquidity_bucket="semi_liquid",
        target_vol_max=0.18,
        max_drawdown=-0.25,
        min_track_months=12,
    )
    svc = MandatesService(session_factory=session_factory)
    summary = await svc.create(CreateMandateBody(dataset_id=DS_READY_ID, params=params))
    old_id = summary.mandate_id
    if old_id == MANDATE_ID:  # pragma: no cover - the service mints a random id
        return MANDATE_ID
    # The service mints its own mandate id; rebind it to the fixed MANDATE_ID so re-runs + the memo
    # (which references MANDATE_ID) stay stable. FK-safe sequence (screenings.mandate_id has no
    # ON UPDATE CASCADE): insert the fixed-id mandate FIRST, repoint screenings onto it, then drop
    # the service's row — children never reference a missing parent at any step.
    from app.adapters.orm import Mandate, Screening

    async with session_factory() as s, s.begin():
        s.add(Mandate(id=MANDATE_ID, dataset_id=DS_READY_ID, params=params.model_dump()))
        await s.flush()
        await s.execute(
            sa_update(Screening).where(Screening.mandate_id == old_id)
            .values(mandate_id=MANDATE_ID)
        )
        await s.execute(sa_delete(Mandate).where(Mandate.id == old_id))
    return MANDATE_ID


# ── Option B: the hand-authored memo (claims bound to REAL facts via the REAL verifier) ──
# The memo is the only hand-authored Option-B artifact. To stay self-consistent with the computed
# facts, claim PROSE is built FROM the real fact values (so a "verified" claim always binds), and
# the claims are judged by the SAME ``verify_claim`` + ``_RefResolver`` the live MemoService uses —
# the seed never hard-codes a status. One claim deliberately states a value off-tolerance vs its
# bound fact so it persists as ``mismatch`` (the fail-closed audit showcase).
_MEMO_MODEL = "demo-seed (no-LLM)"


def _pct1(value: float) -> str:
    """Decimal fraction → 1-dp percent (e.g. 0.0834 → '8.3%'). Half-unit tol = 0.05% = 0.0005."""
    return f"{value * 100:.1f}%"


def _num2(value: float) -> str:
    """A bare 2-dp number (e.g. a Sharpe 1.07). Half-unit tol = 0.005."""
    return f"{value:.2f}"


def _term_float(value: object) -> float:
    """Coerce a fee/liquidity term (stored as ``object`` in the JSONB dict) to float."""
    return float(value) if isinstance(value, (int, float)) else 0.0


def _fact_by_metric(fund: LedgerFund, metric: str) -> LedgerFact:
    """The LedgerFact for ``metric`` on ``fund`` (raises if absent — every cited metric is seeded)."""
    fact = next((f for f in fund.facts if f.metric == metric), None)
    if fact is None:  # pragma: no cover - the seeded ready dataset always has these metrics
        raise AssertionError(f"seed: expected fact {metric!r} on fund {fund.name!r}")
    return fact


def _claim(text_: str, refs: list[ClaimRefIn]) -> ClaimIn:
    """Build a ClaimIn (LLM-shaped) the verifier consumes."""
    from app.features.memo.read_models import ClaimIn

    return ClaimIn(claim_text=text_, refs=refs)


def _fact_ref(fact_id: str) -> ClaimRefIn:
    from app.features.memo.read_models import ClaimRefIn

    return ClaimRefIn(ref_type="fact", fact_id=fact_id)


def _field_ref(fund_id: str, field_key: str) -> ClaimRefIn:
    from app.features.memo.read_models import ClaimRefIn

    return ClaimRefIn(ref_type="field", fund_id=fund_id, field_key=field_key)


def _benchmark_ref(benchmark_id: str | None) -> ClaimRefIn:
    from app.features.memo.read_models import ClaimRefIn

    return ClaimRefIn(ref_type="benchmark", benchmark_id=benchmark_id)


def _authored_sections(ledger: Ledger) -> tuple[list[tuple[str, MemoSection]], LedgerFund]:
    """Author the six narrative sections as (name, MemoSection) using REAL fact ids + values.

    Returns the list in SECTION_OUTLINE order. The data appendix is added separately (the real
    deterministic builder). The lead fund is the rank-1 passer; a runner-up is cited for contrast.
    """
    from app.features.memo.read_models import BlockIn, MemoSection

    passers = [f for f in ledger.funds if f.screening.passed and f.screening.rank is not None]
    passers.sort(key=lambda f: f.screening.rank or 10**9)
    lead = passers[0]
    runner = passers[1] if len(passers) > 1 else lead
    bench_id = ledger.benchmark.id

    # Pull the lead fund's real facts (decimal fractions).
    cagr = _fact_by_metric(lead, "annualized_return")
    vol = _fact_by_metric(lead, "annualized_vol")
    sharpe = _fact_by_metric(lead, "sharpe")
    mdd = _fact_by_metric(lead, "max_drawdown")
    cumret = _fact_by_metric(lead, "cumulative_return")
    pctpos = _fact_by_metric(lead, "pct_positive_months")
    corr = _fact_by_metric(lead, "correlation")
    alpha = _fact_by_metric(lead, "alpha_ann")
    runner_sharpe = _fact_by_metric(runner, "sharpe")

    sections: list[tuple[str, MemoSection]] = []

    # 1) Executive Summary — verified numbers + one opinion (allowed outside performance).
    exec_blocks = [
        BlockIn(
            text=(
                f"We recommend an allocation to {lead.name}, the top-ranked fund in the "
                f"{len(ledger.funds)}-fund screen for the {MANDATE_NAME!r} mandate. Over its "
                f"{cagr.n_months}-month track it compounded at {_pct1(cagr.value)} per annum with "
                f"annualized volatility of {_pct1(vol.value)}, a Sharpe of {_num2(sharpe.value)} "
                f"on the common window."
            ),
            claims=[
                _claim(
                    f"compounded at {_pct1(cagr.value)} per annum with annualized volatility of "
                    f"{_pct1(vol.value)}, a Sharpe of {_num2(sharpe.value)}",
                    [_fact_ref(cagr.id), _fact_ref(vol.id), _fact_ref(sharpe.id)],
                ),
            ],
        ),
        BlockIn(
            text=(
                "The fund clears every hard mandate constraint and screens as a high-conviction "
                "core diversifier."
            ),
            claims=[_claim(
                "The fund clears every hard mandate constraint and screens as a high-conviction "
                "core diversifier.", [_field_ref(lead.fund_id, "notes")])],
        ),
    ]
    sections.append(("exec_summary", MemoSection(title="Executive Summary", blocks=exec_blocks)))

    # 2) Key Terms — fee + liquidity FIELDS (numeric field refs bind the fee numbers).
    mgmt = _term_float(lead.fee_terms.get("management_fee_pct"))
    perf = _term_float(lead.fee_terms.get("incentive_fee_pct"))
    key_blocks = [
        BlockIn(
            text=(
                f"Terms are market-standard: a {mgmt:.2f}% management fee and a {perf:.0f}% "
                f"performance fee. {lead.screening.effective_liquidity}."
            ),
            claims=[
                _claim(f"a {mgmt:.2f}% management fee",
                       [_field_ref(lead.fund_id, "management_fee_pct")]),
                _claim(f"a {perf:.0f}% performance fee",
                       [_field_ref(lead.fund_id, "incentive_fee_pct")]),
            ],
        ),
    ]
    sections.append(("key_terms", MemoSection(title="Key Terms", blocks=key_blocks)))

    # 3) Performance vs Benchmark — EVERY claim must be fact-backed (opinions banned here). This is
    #    where the deliberate MISMATCH lives: we state a cumulative return offset well beyond the
    #    stated-precision tolerance but within plausible scale (10×) of the real fact → 'mismatch'.
    true_cum = cumret.value
    # Off by ~8 percentage points of cumulative return — same order of magnitude (plausible scale),
    # far outside the 0.05% half-unit tolerance → the verifier returns 'mismatch' (fail-closed).
    mismatch_cum = true_cum + 0.08
    perf_blocks = [
        BlockIn(
            text=(
                f"Cumulatively the fund returned {_pct1(true_cum)} over the period, with "
                f"{_pct1(pctpos.value)} of months positive. Correlation to the equity benchmark "
                f"was {_num2(corr.value)}, and annualized alpha was {_pct1(alpha.value)}."
            ),
            claims=[
                _claim(f"the fund returned {_pct1(true_cum)} over the period",
                       [_fact_ref(cumret.id)]),
                _claim(f"{_pct1(pctpos.value)} of months positive", [_fact_ref(pctpos.id)]),
                # The benchmark series name (e.g. "SP500TR") is deliberately kept OUT of the claim
                # text — its embedded "500" would be parsed as a naked number and flag the claim.
                _claim(f"Correlation to the equity benchmark was {_num2(corr.value)}",
                       [_fact_ref(corr.id), _benchmark_ref(bench_id)]),
                _claim(f"annualized alpha was {_pct1(alpha.value)}", [_fact_ref(alpha.id)]),
            ],
        ),
        BlockIn(
            text=(
                f"Including the latest marks, the strategy has now compounded roughly "
                f"{_pct1(mismatch_cum)} cumulatively since inception of the track."
            ),
            claims=[
                # DELIBERATE MISMATCH: stated value bound to the real cumulative-return fact, but
                # off by ~8pp — outside tolerance, within 10× → status 'mismatch' (the showcase).
                _claim(f"compounded roughly {_pct1(mismatch_cum)} cumulatively",
                       [_fact_ref(cumret.id)]),
            ],
        ),
    ]
    sections.append(("performance", MemoSection(title="Performance vs Benchmark", blocks=perf_blocks)))

    # 4) Risks and Mitigating Factors — a fact-backed drawdown claim + a runner-up contrast.
    risk_blocks = [
        BlockIn(
            text=(
                f"The deepest peak-to-trough drawdown over the window was {_pct1(mdd.value)}. The "
                f"closest screened peer, {runner.name}, posted a Sharpe of {_num2(runner_sharpe.value)}, "
                f"so the recommendation is robust to single-manager risk."
            ),
            claims=[
                _claim(f"drawdown over the window was {_pct1(mdd.value)}", [_fact_ref(mdd.id)]),
                _claim(f"{runner.name}, posted a Sharpe of {_num2(runner_sharpe.value)}",
                       [_fact_ref(runner_sharpe.id)]),
            ],
        ),
        BlockIn(
            text=(
                "Key residual risks are factor crowding and a reliance on the manager's risk "
                "discipline; both are monitored through monthly transparency reporting."
            ),
            claims=[],  # qualitative → 'opinion' (allowed outside performance)
        ),
    ]
    sections.append((
        "risks_mitigants", MemoSection(title="Risks and Mitigating Factors", blocks=risk_blocks)))

    # 5) Fees & Effective Liquidity vs Mandate — liquidity explanation (sourced) + fee recap.
    liq_blocks = [
        BlockIn(
            text=(
                f"Effective liquidity is within mandate: {lead.screening.effective_liquidity}. "
                f"Net of the {mgmt:.2f}% management fee, terms remain competitive for the peer set."
            ),
            claims=[
                _claim("Effective liquidity is within mandate",
                       [_field_ref(lead.fund_id, "redemption_frequency")]),
                _claim(f"Net of the {mgmt:.2f}% management fee",
                       [_field_ref(lead.fund_id, "management_fee_pct")]),
            ],
        ),
    ]
    sections.append((
        "fees_liquidity_vs_mandate",
        MemoSection(title="Fees & Effective Liquidity vs Mandate", blocks=liq_blocks)))

    # 6) Recommendation — restate the verified headline numbers.
    rec_blocks = [
        BlockIn(
            text=(
                f"Recommendation: initiate a position in {lead.name}. The combination of a "
                f"{_num2(sharpe.value)} Sharpe, {_pct1(vol.value)} volatility, and a contained "
                f"{_pct1(mdd.value)} drawdown fits the low-vol diversifier mandate."
            ),
            claims=[
                _claim(f"a {_num2(sharpe.value)} Sharpe, {_pct1(vol.value)} volatility, and a "
                       f"contained {_pct1(mdd.value)} drawdown",
                       [_fact_ref(sharpe.id), _fact_ref(vol.id), _fact_ref(mdd.id)]),
            ],
        ),
    ]
    sections.append(("recommendation", MemoSection(title="Recommendation", blocks=rec_blocks)))
    return sections, lead


async def _seed_b_memo(
    session_factory: async_sessionmaker[AsyncSession], counts: dict[str, int]
) -> tuple[uuid.UUID, dict[str, int]]:
    """Build + persist the hand-authored memo, verifying every claim with the REAL verifier.

    Mirrors what ``MemoService`` persists (memo.sections payload, MemoClaim rows with the verifier
    verdict status/detail, MemoClaimRef rows from the real ``_RefResolver``) so the audit drawer +
    markdown render identically to a live-generated memo. Returns (memo_id, status counts).
    """
    from typing import cast

    from app.adapters.protocols import LLMClient
    from app.domain.memo_verify import verify_claim
    from app.features.memo.service import (
        MemoService,
        _appendix_section,
        _RefResolver,
    )

    # The build_ledger + verify path is LLM-free; no LLM is ever called, so a None is fine here
    # (cast keeps the constructor's typed contract intact without a real client / OpenAI key).
    memo_svc = MemoService(
        session_factory=session_factory, llm=cast("LLMClient", None),
        settings_model=_MEMO_MODEL,
    )
    ledger = await memo_svc.build_ledger(MANDATE_ID)
    authored, lead = _authored_sections(ledger)
    appendix = _appendix_section(ledger)

    resolver = _RefResolver(ledger)
    status_counts: dict[str, int] = {}

    async with session_factory() as s, s.begin():
        # The memo row (fixed id; no trace — trace_id is nullable / SET NULL).
        s.add(Memo(id=MEMO_ID, mandate_id=MANDATE_ID, model=_MEMO_MODEL, trace_id=None,
                   sections={}))
        counts["Memo"] = counts.get("Memo", 0) + 1
        await s.flush()

        sections_payload: dict[str, object] = {}
        all_sections = [*authored, ("data_appendix", appendix)]
        for name, section in all_sections:
            sections_payload[name] = section.model_dump()
            for block_idx, block in enumerate(section.blocks):
                for claim in block.claims:
                    resolved, ref_rows = resolver.resolve(claim.refs)
                    verdict = verify_claim(claim.claim_text, resolved, section_kind=name)
                    status_counts[verdict.status] = status_counts.get(verdict.status, 0) + 1
                    claim_row = MemoClaim(
                        memo_id=MEMO_ID, section=name, block_idx=block_idx,
                        claim_text=claim.claim_text, status=verdict.status,
                        verifier_detail=verdict.detail,
                    )
                    s.add(claim_row)
                    counts["MemoClaim"] = counts.get("MemoClaim", 0) + 1
                    await s.flush()
                    for ref in ref_rows:
                        ref.claim_id = claim_row.id
                        s.add(ref)
                        counts["MemoClaimRef"] = counts.get("MemoClaimRef", 0) + 1

        memo = await s.get(Memo, MEMO_ID)
        assert memo is not None
        memo.sections = sections_payload

    return MEMO_ID, status_counts


async def seed_option_b(
    session_factory: async_sessionmaker[AsyncSession], blobs: FsBlobStore
) -> tuple[dict[str, int], dict[str, int]]:
    """Seed the full Option B (Memo Builder) demo, reusing the REAL services everywhere they are
    LLM-free. Idempotent: wipes the Option B tables first (FK-safe), then rebuilds.

    Order: wipe → datasets+funds+returns (own tx) → real benchmark+metrics compute (flips ready) →
    real mandate screening → hand-authored memo verified by the real verifier.

    Returns ``(row_counts, memo_claim_status_counts)``.
    """
    counts: dict[str, int] = {}
    # 1) Idempotent wipe of every Option B table (children first).
    async with session_factory() as s, s.begin():
        for table in OPTION_B_DELETE_ORDER:
            await s.execute(text(f"DELETE FROM {table}"))

    # 2) Datasets + funds + returns (committed before compute, which opens its own sessions).
    async with session_factory() as s, s.begin():
        await _seed_b_datasets(s, counts, blobs)

    # 3) Real metric facts (pure math + snapshot benchmark — flips the dataset to 'ready').
    await _seed_b_metrics(session_factory)
    async with session_factory() as s:
        counts["MetricFact"] = int(await s.scalar(
            select(func.count()).select_from(MetricFact)) or 0)
        counts["Benchmark"] = int(await s.scalar(
            text("SELECT count(*) FROM benchmarks")) or 0)

    # 4) Real mandate + screening (deterministic scoring).
    await _seed_b_mandate(session_factory)
    async with session_factory() as s:
        counts["Mandate"] = int(await s.scalar(text("SELECT count(*) FROM mandates")) or 0)
        counts["Screening"] = int(await s.scalar(text("SELECT count(*) FROM screenings")) or 0)

    # 5) Hand-authored memo, verified by the real verifier (one deliberate mismatch).
    _memo_id, status_counts = await _seed_b_memo(session_factory, counts)
    return counts, status_counts


async def seed(session: AsyncSession) -> dict[str, int]:
    """Wipe demo tables and insert the deterministic dataset in one transaction."""
    # FK-safe wipe. This is a demo DB, so clearing the whole entity tables is
    # fine; the demo documents we created go too (identified by prefix/source).
    # Telemetry / review / ask tables are cleared first (they reference the entity
    # rows + documents we are about to delete and re-create).
    for table in TELEMETRY_DELETE_ORDER:
        await session.execute(text(f"DELETE FROM {table}"))
    for table in DELETE_ORDER:
        await session.execute(text(f"DELETE FROM {table}"))
    await session.execute(
        text(
            "DELETE FROM documents WHERE source = 'upload' AND name LIKE :p"
        ),
        {"p": f"{DEMO_DOC_PREFIX}%"},
    )

    objects = _build_objects()
    # Attach a generated PDF blob to each demo document so the "open PDF" action
    # serves a valid file instead of blob_not_found. The live ingest path stores
    # real uploaded/Drive PDFs; this keeps the keyless demo openable.
    blobs = FsBlobStore(os.environ.get("DATA_DIR", "./data"))
    for obj in objects:
        if isinstance(obj, Document):
            pdf = _demo_pdf(obj.name)
            obj.blob_ref = blobs.save(pdf, suffix=".pdf")
            obj.size_bytes = len(pdf)
            obj.md5 = hashlib.md5(pdf).hexdigest()
    session.add_all(objects)
    await session.flush()

    counts: dict[str, int] = {}
    for obj in objects:
        counts[type(obj).__name__] = counts.get(type(obj).__name__, 0) + 1

    # Telemetry / review / evals / ask — all in the same transaction. These depend
    # on the entity rows above being flushed (they re-query the seeded ids).
    await _seed_review_items(session, counts)
    await _seed_pipeline_telemetry(session, counts)
    await _seed_evals(session, counts)
    await _seed_ask_conversation(session, counts)
    # Memories last: provenance links to the Ask conversation's flushed message/claim ids.
    await _seed_memories(session, counts)

    return counts


async def main() -> None:
    database_url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    engine = create_async_engine(database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    blobs = FsBlobStore(os.environ.get("DATA_DIR", "./data"))
    try:
        # Option A — one transaction (its helpers re-query flushed ids within the same tx).
        async with session_factory() as session:
            async with session.begin():
                counts = await seed(session)
        summary = ", ".join(f"{name}={n}" for name, n in sorted(counts.items()))
        print(f"seeded (Option A): {summary}")  # noqa: T201 — dev tool, intentional stdout
        # Surface the otherwise-undiscoverable DEMO_USER_ID as a ready-to-curl audit deep-link.
        print(  # noqa: T201 — dev tool, intentional stdout
            f"demo memories: GET /api/memories?scope_type=user&scope_id={DEMO_USER_ID}"
        )

        # Option B — drives the real (LLM-free) benchmark/metrics/mandate paths + a verified memo.
        # Runs AFTER Option A commits: it opens its own sessions (the real services do too).
        b_counts, status = await seed_option_b(session_factory, blobs)
        b_summary = ", ".join(f"{name}={n}" for name, n in sorted(b_counts.items()))
        print(f"seeded (Option B): {b_summary}")  # noqa: T201 — dev tool, intentional stdout
        print(  # noqa: T201 — dev tool, intentional stdout
            f"memo claim statuses: {dict(sorted(status.items()))}"
        )
        print(  # noqa: T201 — dev tool, intentional stdout
            f"Option B ids: dataset(ready)={DS_READY_ID} ({DS_READY_NAME!r}); "
            f"dataset(blocked)={DS_BLOCKED_ID} ({DS_BLOCKED_NAME!r}); "
            f"mandate={MANDATE_ID} ({MANDATE_NAME!r}); memo={MEMO_ID}"
        )
        print(  # noqa: T201 — dev tool, intentional stdout
            f"Option B curl: GET /api/universe ; GET /api/universe/{DS_READY_ID}/metrics ; "
            f"GET /api/mandates/{MANDATE_ID} ; GET /api/memos/{MEMO_ID}"
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
