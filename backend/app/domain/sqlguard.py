"""Read-only SQL validation for the Ask agent's tool-generated queries.

The agent may emit arbitrary SQL; before it ever reaches Postgres this guard
enforces a *defence-in-depth* allowlist policy as a thin, pure domain rule.
A query is accepted only if ALL of the following hold:

* it parses under sqlglot for the target dialect;
* it is exactly **one** statement (trailing semicolons / comments are stripped);
* it is a read — a ``SELECT`` (or a set op ``UNION``/``INTERSECT``/``EXCEPT`` whose
  parts are all selects), optionally fronted by CTEs that are themselves all selects;
* it contains **no** write / DDL / data-movement node anywhere in the tree
  (``INSERT``/``UPDATE``/``DELETE``/``MERGE``/``CREATE``/``DROP``/``ALTER``/
  ``TRUNCATE``/``GRANT``/``COPY``/``SELECT INTO``) — this catches CTE-wrapped DML
  such as ``WITH t AS (DELETE ... RETURNING *) SELECT * FROM t``;
* it takes **no** row locks (``FOR UPDATE`` / ``FOR SHARE``);
* every *physical* table referenced (sqlglot table nodes minus CTE names) is in
  ``allowed_tables`` (case-insensitive);
* it calls none of the blocklisted functions.

On success the query is re-rendered (canonical, comment-stripped) with its ``LIMIT``
clamped to ``max_limit`` (existing limit reduced if larger; absent limit appended).

Function policy
---------------
The allowlist is *table*-scoped, but a tables-only policy would wave through
side-effecting / exfiltration functions that touch no table — ``pg_sleep`` (DoS),
``dblink`` / ``pg_read_file`` / ``lo_import`` / ``lo_export`` / ``copy_*`` (I/O). We
therefore also reject any call to a small **function blocklist** by name
(case-insensitive). Decision: ``SELECT pg_sleep(10)`` is **rejected**. Plain scalar
SQL with no table and no blocklisted function (``SELECT 1``) is allowed.

Pure module: ``sqlglot`` + stdlib only.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TypeGuard, cast

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

# Node types that mutate data or schema, or move data — rejected wherever they appear
# (top-level OR nested inside a CTE / subquery).
_FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Grant,
    exp.Copy,
    exp.Into,  # SELECT ... INTO newtab
)

# Dangerous functions rejected by name regardless of the table allowlist.
# The *_to_xml family is critical: those functions take a SQL string and execute it
# server-side, so the smuggled query is opaque to sqlglot and never hits the table
# allowlist (e.g. `query_to_xml('SELECT * FROM pg_authid', ...)` reads password hashes).
# This is the deny-list half of defense-in-depth; the read-only DB role (ask layer) is the
# other half so a function we missed still can't read or write anything privileged.
_FUNCTION_BLOCKLIST: frozenset[str] = frozenset(
    {
        "pg_sleep",
        "dblink",
        "dblink_exec",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_ls_waldir",
        "pg_ls_logdir",
        "pg_ls_tmpdir",
        "pg_ls_archive_statusdir",
        "lo_import",
        "lo_export",
        "copy_from",
        "copy_to",
        "pg_terminate_backend",
        "pg_cancel_backend",
        # dynamic-SQL execution functions (allowlist-bypass vector)
        "query_to_xml",
        "query_to_xmlschema",
        "query_to_xml_and_xmlschema",
        "cursor_to_xml",
        "cursor_to_xmlschema",
        "table_to_xml",
        "table_to_xmlschema",
        "schema_to_xml",
        "schema_to_xmlschema",
        "database_to_xml",
        "database_to_xmlschema",
        # server-config / version disclosure
        "current_setting",
        "set_config",
    }
)


class SqlGuardError(Exception):
    """Raised when SQL fails validation. ``reason`` is a short machine-ish code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _real_statements(parsed: Sequence[exp.Expression | None]) -> list[exp.Expression]:
    """Drop sqlglot's ``None`` / ``Semicolon`` placeholders (trailing ``;`` & comments)."""
    return [s for s in parsed if s is not None and not isinstance(s, exp.Semicolon)]


def _is_select_shaped(
    node: exp.Expression | None,
) -> TypeGuard[exp.Select | exp.SetOperation]:
    """True if ``node`` is a SELECT or a set-op of SELECT-shaped operands.

    CTEs hang off the SELECT/set-op via the ``with`` arg and are validated separately
    (each CTE's inner query is a SELECT-shaped node too). A ``None``/non-query node
    (e.g. a ``VALUES`` operand in ``VALUES (1) UNION SELECT 2``) is not select-shaped.

    Returns a :class:`~typing.TypeGuard` narrowing to ``Select | SetOperation`` —
    both are ``Expression`` subclasses exposing ``.limit()`` / ``.find_all()`` — so
    callers can clamp the LIMIT and walk the tree without further casts.
    """
    if isinstance(node, exp.Select):
        return True
    if isinstance(node, exp.SetOperation):
        return _is_select_shaped(node.this) and _is_select_shaped(node.args.get("expression"))
    return False


def _cte_names(root: exp.Expression) -> set[str]:
    """Lower-cased aliases of every CTE defined anywhere in the tree."""
    return {cte.alias.lower() for cte in root.find_all(exp.CTE) if cte.alias}


def validate_sql(
    sql: str,
    allowed_tables: set[str],
    max_limit: int = 200,
    dialect: str = "postgres",
) -> str:
    """Validate and normalise a read-only SQL string; return the safe rendering.

    Raises :class:`SqlGuardError` (with a ``reason``) on any violation. See the module
    docstring for the full policy.
    """
    try:
        parsed = sqlglot.parse(sql, dialect=dialect)
    except SqlglotError as exc:
        raise SqlGuardError("parse_error") from exc

    # sqlglot types the result as ``list[Expr | None]`` (Expr is the bare base);
    # every concrete element is an ``Expression`` at runtime.
    statements = _real_statements(cast("Sequence[exp.Expression | None]", parsed))
    if len(statements) == 0:
        raise SqlGuardError("empty")
    if len(statements) > 1:
        raise SqlGuardError("multiple_statements")

    root = statements[0]

    # Must be a SELECT / set-op of SELECTs (CTEs allowed, checked below).
    if not _is_select_shaped(root):
        raise SqlGuardError("not_select")

    # No write / DDL / data-movement node anywhere (catches CTE-wrapped DML & INTO).
    for forbidden in _FORBIDDEN_NODES:
        if next(root.find_all(forbidden), None) is not None:
            raise SqlGuardError("forbidden_statement")

    # No row locks.
    if next(root.find_all(exp.Lock), None) is not None:
        raise SqlGuardError("locking_not_allowed")

    # Every CTE body must itself be SELECT-shaped (defence in depth; a CTE holding a
    # non-select would already have tripped _FORBIDDEN_NODES, but be explicit).
    for cte in root.find_all(exp.CTE):
        if not _is_select_shaped(cte.this):
            raise SqlGuardError("not_select")

    # Blocklisted function calls (pg_sleep / dblink / file I/O ...).
    for func in root.find_all(exp.Anonymous):
        name = func.name
        if name and name.lower() in _FUNCTION_BLOCKLIST:
            raise SqlGuardError("blocked_function")

    # Physical tables = all table nodes minus CTE names; all must be allowed.
    cte_names = _cte_names(root)
    allowed_lower = {t.lower() for t in allowed_tables}
    for table in root.find_all(exp.Table):
        name = table.name
        if not name or name.lower() in cte_names:
            continue
        # The allowlist is on the *bare* table name, so a schema qualifier could otherwise smuggle
        # a same-named object from another schema (`pg_catalog.funds`, `evil_schema.funds`) past
        # the check. Only an unqualified or explicitly-`public` reference is honoured; any other
        # schema is rejected.
        schema = table.db
        if schema and schema.lower() != "public":
            raise SqlGuardError("schema_not_allowed")
        if name.lower() not in allowed_lower:
            raise SqlGuardError("table_not_allowed")

    # Clamp / append the root LIMIT. Read an existing integer-literal limit; reduce only if it
    # exceeds max. A non-literal or absent limit is force-set to max_limit (safest).
    root_limit = root.args.get("limit")
    current_limit = _literal_limit_value(root_limit) if root_limit is not None else None
    if current_limit is None or current_limit > max_limit:
        root = root.limit(max_limit)

    # Clamp EVERY nested SELECT's own LIMIT too. The root clamp only touches the outer/set-op
    # limit, so a per-branch `... LIMIT 5000000 UNION ALL ...` would otherwise pass its huge limit
    # through — and `_execute` fetchall()s before slicing, so that branch is a memory/DoS vector.
    # Reduce only an explicit limit that exceeds max (or a non-literal one); never append a LIMIT
    # to a branch that has none (the root limit already bounds the total row count).
    for select in root.find_all(exp.Select):
        limit = select.args.get("limit")
        if limit is None:
            continue
        value = _literal_limit_value(limit)
        if value is None or value > max_limit:
            select.set("limit", exp.Limit(expression=exp.Literal.number(max_limit)))

    return root.sql(dialect=dialect, comments=False)


def _literal_limit_value(limit: exp.Expression) -> int | None:
    """The integer value of a LIMIT node, or None if it is absent / a non-literal (e.g. ``$1``)."""
    expr = limit.expression
    if isinstance(expr, exp.Literal) and not expr.args.get("is_string"):
        return int(expr.name)
    return None
