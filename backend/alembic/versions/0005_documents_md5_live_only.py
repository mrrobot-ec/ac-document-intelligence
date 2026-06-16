"""uq_documents_drive_md5 → live-row-only partial predicate

Revision ID: 0005_documents_md5_live_only
Revises: 0004_memo_trace_ondelete
Create Date: 2026-06-13

The partial-unique index ``uq_documents_drive_md5`` originally guarded only
``WHERE drive_file_id IS NOT NULL``, so it kept SUPERSEDED (``superseded_by IS NOT NULL``)
and REMOVED (``status = 'removed'``) rows in the unique set. A Drive file whose content
reverts to a previously-seen md5 (A→B→A — revert an edit, restore from trash, re-upload an
older copy) then collides with its own retired A row and raises ``UniqueViolationError``,
aborting the entire ``sync_once`` transaction; the worker retries that poll forever.

This migration rebuilds the index with the live-row-only predicate
``drive_file_id IS NOT NULL AND superseded_by IS NULL AND status <> 'removed'`` — mirroring
``uq_live_return``'s ``superseded_by IS NULL`` discipline — so retired rows leave the index
and the revert is unique again.

Idempotent + defensive (mirrors 0002/0004): on a fresh ``create_all`` DB the index already
carries the new predicate from the ORM, so we DROP-and-CREATE to normalize either way; on an
already-migrated (legacy-predicate) DB this swaps the predicate in place. ``IF EXISTS`` /
``IF NOT EXISTS`` keep re-runs safe.
"""
from __future__ import annotations

from alembic import op

revision = "0005_documents_md5_live_only"
down_revision = "0004_memo_trace_ondelete"
branch_labels = None
depends_on = None

_INDEX = "uq_documents_drive_md5"
_NEW_PREDICATE = "drive_file_id IS NOT NULL AND superseded_by IS NULL AND status <> 'removed'"
_OLD_PREDICATE = "drive_file_id IS NOT NULL"


def upgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {_INDEX}")
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {_INDEX} "
        f"ON documents (drive_file_id, md5) WHERE {_NEW_PREDICATE}"
    )


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {_INDEX}")
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {_INDEX} "
        f"ON documents (drive_file_id, md5) WHERE {_OLD_PREDICATE}"
    )
