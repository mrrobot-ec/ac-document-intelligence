"""FsBlobStore: save/load roundtrip, content-hash dedup, missing-ref error."""
from __future__ import annotations

import pytest

from app.adapters.blobs import FsBlobStore
from app.core.errors import NotFoundError


def test_save_then_load_roundtrip(tmp_path) -> None:
    store = FsBlobStore(str(tmp_path / "blobs"))
    data = b"%PDF-1.7 fake pdf bytes"
    ref = store.save(data, suffix=".pdf")
    assert store.load(ref) == data


def test_dedup_same_content_one_file(tmp_path) -> None:
    root = tmp_path / "blobs"
    store = FsBlobStore(str(root))
    data = b"identical content"
    ref1 = store.save(data)
    ref2 = store.save(data)
    assert ref1 == ref2  # content-addressed ⇒ same ref
    assert len(list(root.iterdir())) == 1  # only one file on disk


def test_distinct_content_distinct_refs(tmp_path) -> None:
    store = FsBlobStore(str(tmp_path / "blobs"))
    ref_a = store.save(b"alpha")
    ref_b = store.save(b"beta")
    assert ref_a != ref_b
    assert store.load(ref_a) == b"alpha"
    assert store.load(ref_b) == b"beta"


def test_suffix_in_ref(tmp_path) -> None:
    store = FsBlobStore(str(tmp_path / "blobs"))
    ref = store.save(b"data", suffix=".pdf")
    assert ref.endswith(".pdf")


def test_creates_root_dir(tmp_path) -> None:
    root = tmp_path / "nested" / "blobs"
    assert not root.exists()
    FsBlobStore(str(root))
    assert root.exists()


def test_load_missing_raises(tmp_path) -> None:
    store = FsBlobStore(str(tmp_path / "blobs"))
    with pytest.raises(NotFoundError):
        store.load("deadbeef.pdf")
