"""memos.trace_id → ON DELETE SET NULL

The trace on a memo is optional observability metadata. Without ON DELETE SET NULL,
deleting a row from the shared ``traces`` table (e.g. Option A's ``seed_demo`` reset,
which wipes telemetry) is blocked by — or would cascade-destroy — an Option B memo
that references it. Setting the FK to ``ON DELETE SET NULL`` decouples the two: the
trace can be wiped and the memo simply keeps a NULL ``trace_id``.

Idempotent + defensive (mirrors 0002/0003): on a fresh ``create_all`` DB the FK is
already built with the new rule from the ORM, so we drop-and-recreate to normalize;
on an already-migrated DB this alters the legacy NO ACTION constraint in place.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0004_memo_trace_ondelete"
down_revision = "0003_memo_builder"
branch_labels = None
depends_on = None

_CONSTRAINT = "memos_trace_id_fkey"


def upgrade() -> None:
    bind = op.get_bind()
    fks = {fk["name"] for fk in sa.inspect(bind).get_foreign_keys("memos")}
    if _CONSTRAINT in fks:
        op.drop_constraint(_CONSTRAINT, "memos", type_="foreignkey")
    op.create_foreign_key(
        _CONSTRAINT, "memos", "traces", ["trace_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    bind = op.get_bind()
    fks = {fk["name"] for fk in sa.inspect(bind).get_foreign_keys("memos")}
    if _CONSTRAINT in fks:
        op.drop_constraint(_CONSTRAINT, "memos", type_="foreignkey")
    op.create_foreign_key(_CONSTRAINT, "memos", "traces", ["trace_id"], ["id"])
