"""Unit tests for the funds pure helpers — no DB, always run."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.features.funds.read_models import Provenance
from app.features.funds.service import _primary_share_class, _provenance, _ytd


def test_ytd_compounds_in_month_order() -> None:
    # Out-of-order input is sorted by month first: (1+0.01)(1+0.02) - 1 = 0.0302.
    assert abs(_ytd([(2, 0.02), (1, 0.01)]) - 0.0302) < 1e-9


def test_ytd_empty_is_zero() -> None:
    assert _ytd([]) == 0.0


def test_primary_share_class_picks_most_frequent() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    assert _primary_share_class([a, a, b]) == a


def test_primary_share_class_tiebreak_is_stable_on_str_id() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    expected = sorted([a, b], key=str)[0]
    assert _primary_share_class([a, b]) == expected


def test_primary_share_class_empty_is_none() -> None:
    assert _primary_share_class([]) is None


def test_provenance_with_logprob() -> None:
    obj = SimpleNamespace(
        source_document_id=uuid.uuid4(), source_page=3, source_quote="Jan +1.20%",
        confidence="high", logprob_confidence=0.98, status="verified", flag_reason=None,
    )
    prov = _provenance(obj)  # type: ignore[arg-type]
    assert isinstance(prov, Provenance)
    assert prov.logprob_confidence == 0.98
    assert prov.source_page == 3


def test_provenance_without_logprob() -> None:
    obj = SimpleNamespace(
        source_document_id=uuid.uuid4(), source_page=None, source_quote=None,
        confidence=None, logprob_confidence=None, status="flagged", flag_reason="quote_missing",
    )
    prov = _provenance(obj)  # type: ignore[arg-type]
    assert prov.logprob_confidence is None
    assert prov.status == "flagged"
    assert prov.flag_reason == "quote_missing"
