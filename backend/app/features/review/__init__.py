"""Review / exception queue: flagged field + merge items.

Service joins each item to its source context, applies accept/correct/reject
resolutions with ``corrected_by_user`` provenance, and flips a document back to
``ready`` once its last unresolved item is handled. Routes expose the queue,
resolution endpoint, and the "auto-verified %" dashboard stat.
"""
from __future__ import annotations
