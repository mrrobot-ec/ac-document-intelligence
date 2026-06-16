"""Tests for app.domain.sqlguard — read-only SQL validation + LIMIT clamping.

Covers every rejection reason, the LIMIT clamp/append branches, CTE / set-op /
locking / SELECT-INTO / function-blocklist edge cases, and the required
``SELECT * FROM funds; DROP TABLE funds`` and CTE-wrapped-DELETE rejections.
"""

from __future__ import annotations

import pytest

from app.domain.sqlguard import SqlGuardError, validate_sql

ALLOWED = {"funds", "nav", "returns"}


def _ok(sql: str, **kw: object) -> str:
    return validate_sql(sql, ALLOWED, **kw)  # type: ignore[arg-type]


def _reason(sql: str, **kw: object) -> str:
    with pytest.raises(SqlGuardError) as ei:
        validate_sql(sql, ALLOWED, **kw)  # type: ignore[arg-type]
    return ei.value.reason


# ── happy paths ───────────────────────────────────────────────────────────────


def test_simple_select_gets_limit_appended() -> None:
    assert _ok("SELECT id FROM funds") == "SELECT id FROM funds LIMIT 200"


def test_trailing_semicolon_stripped() -> None:
    assert _ok("SELECT id FROM funds;") == "SELECT id FROM funds LIMIT 200"


def test_double_semicolon_is_single_statement() -> None:
    # second "statement" is a None placeholder, filtered out -> still one statement
    assert _ok("SELECT id FROM funds;;") == "SELECT id FROM funds LIMIT 200"


def test_trailing_comment_stripped() -> None:
    out = _ok("SELECT id FROM funds -- trailing comment")
    assert out == "SELECT id FROM funds LIMIT 200"


def test_trailing_semicolon_then_comment() -> None:
    # parses to [Select, Semicolon]; Semicolon filtered -> one statement
    assert _ok("SELECT id FROM funds; -- bye") == "SELECT id FROM funds LIMIT 200"


def test_inline_comment_removed_from_render() -> None:
    out = _ok("SELECT id /* note */ FROM funds")
    assert "/*" not in out and "note" not in out


def test_union_select_allowed() -> None:
    out = _ok("SELECT id FROM funds UNION SELECT id FROM nav")
    assert out == "SELECT id FROM funds UNION SELECT id FROM nav LIMIT 200"


def test_intersect_allowed() -> None:
    out = _ok("SELECT id FROM funds INTERSECT SELECT id FROM nav")
    assert "INTERSECT" in out


def test_except_allowed() -> None:
    out = _ok("SELECT id FROM funds EXCEPT SELECT id FROM nav")
    assert "EXCEPT" in out


def test_nested_set_op_allowed() -> None:
    out = _ok("SELECT id FROM funds UNION SELECT id FROM nav UNION SELECT id FROM returns")
    assert out.endswith("LIMIT 200")


def test_cte_select_allowed() -> None:
    out = _ok("WITH t AS (SELECT id FROM funds) SELECT * FROM t")
    assert out == "WITH t AS (SELECT id FROM funds) SELECT * FROM t LIMIT 200"


def test_cte_name_not_treated_as_physical_table() -> None:
    # `t` is a CTE, only `funds` is physical -> allowed
    out = _ok("WITH t AS (SELECT id FROM funds) SELECT * FROM t WHERE id > 0")
    assert "LIMIT 200" in out


def test_cte_with_union_body_allowed() -> None:
    out = _ok("WITH t AS (SELECT id FROM funds UNION SELECT id FROM nav) SELECT * FROM t")
    assert out.endswith("LIMIT 200")


def test_subquery_table_must_be_allowed_and_is() -> None:
    out = _ok("SELECT * FROM funds WHERE id IN (SELECT fund_id FROM nav)")
    assert out.endswith("LIMIT 200")


def test_case_insensitive_table_allowlist() -> None:
    assert _ok("SELECT id FROM Funds") == "SELECT id FROM Funds LIMIT 200"


def test_scalar_select_no_table_allowed() -> None:
    # no physical table, no blocklisted function
    assert _ok("SELECT 1") == "SELECT 1 LIMIT 200"


def test_allowed_function_not_blocked() -> None:
    out = _ok("SELECT COUNT(*) FROM funds")
    assert out.endswith("LIMIT 200")


def test_custom_anonymous_function_allowed() -> None:
    # a non-built-in function parses as Anonymous but is NOT blocklisted -> allowed
    out = _ok("SELECT my_custom_func(id) FROM funds")
    assert out.endswith("LIMIT 200")


# ── LIMIT clamping branches ───────────────────────────────────────────────────


def test_limit_above_max_clamped_down() -> None:
    assert _ok("SELECT id FROM funds LIMIT 5000") == "SELECT id FROM funds LIMIT 200"


def test_limit_below_max_preserved() -> None:
    assert _ok("SELECT id FROM funds LIMIT 50") == "SELECT id FROM funds LIMIT 50"


def test_limit_equal_max_preserved() -> None:
    assert _ok("SELECT id FROM funds LIMIT 200") == "SELECT id FROM funds LIMIT 200"


def test_custom_max_limit() -> None:
    assert _ok("SELECT id FROM funds", max_limit=10) == "SELECT id FROM funds LIMIT 10"
    assert _ok("SELECT id FROM funds LIMIT 999", max_limit=10) == "SELECT id FROM funds LIMIT 10"


def test_limit_with_offset_clamped_keeps_offset() -> None:
    out = _ok("SELECT id FROM funds LIMIT 9999 OFFSET 5")
    assert out == "SELECT id FROM funds LIMIT 200 OFFSET 5"


def test_non_literal_limit_force_set_to_max() -> None:
    # LIMIT $1 is a parameter (non-literal) -> cannot verify <= max -> force max
    out = _ok("SELECT id FROM funds LIMIT $1")
    assert out == "SELECT id FROM funds LIMIT 200"


def test_union_limit_clamped() -> None:
    out = _ok("SELECT id FROM funds UNION SELECT id FROM nav LIMIT 5000")
    assert out == "SELECT id FROM funds UNION SELECT id FROM nav LIMIT 200"


def test_union_per_branch_limit_clamped() -> None:
    # Regression (R4-F2): a huge per-branch LIMIT (not just the outer/set-op limit) must be
    # clamped — _execute fetchall()s before slicing, so an un-clamped branch is a memory/DoS
    # vector. EVERY branch's own LIMIT is capped.
    out = _ok("SELECT id FROM funds LIMIT 5000000 UNION ALL SELECT id FROM nav LIMIT 200")
    assert out == "SELECT id FROM funds LIMIT 200 UNION ALL SELECT id FROM nav LIMIT 200"


def test_union_both_branch_limits_clamped() -> None:
    # both branches over the cap → both clamped, plus the appended outer limit
    out = _ok("SELECT id FROM funds LIMIT 9999 UNION ALL SELECT id FROM nav LIMIT 8888")
    assert out == "SELECT id FROM funds LIMIT 200 UNION ALL SELECT id FROM nav LIMIT 200"


def test_subquery_limit_clamped() -> None:
    # a huge LIMIT buried in a subquery SELECT is also clamped (every nested Select is capped)
    out = _ok("SELECT * FROM (SELECT id FROM funds LIMIT 99999) sub")
    assert "LIMIT 99999" not in out
    assert out.count("LIMIT 200") == 2  # inner clamped + outer appended


def test_union_branch_non_literal_limit_forced() -> None:
    # a non-literal per-branch limit ($1) can't be verified <= max → forced to max, like the outer
    out = _ok("SELECT id FROM funds LIMIT $1 UNION ALL SELECT id FROM nav LIMIT 5")
    assert out == "SELECT id FROM funds LIMIT 200 UNION ALL SELECT id FROM nav LIMIT 5"


# ── rejections: statement count / parseability ────────────────────────────────


def test_reject_select_then_drop() -> None:
    # the canonical injection: two statements -> rejected before DROP is even reached
    assert _reason("SELECT * FROM funds; DROP TABLE funds") == "multiple_statements"


def test_reject_empty_string() -> None:
    assert _reason("") == "empty"


def test_reject_whitespace_only() -> None:
    assert _reason("   \n  ") == "empty"


def test_reject_comment_only() -> None:
    assert _reason("-- just a comment") == "empty"


def test_reject_semicolon_only() -> None:
    assert _reason(";") == "empty"


def test_reject_unparseable() -> None:
    assert _reason("this is not valid sql !!!") == "parse_error"


# ── rejections: not a select ──────────────────────────────────────────────────


def test_reject_insert() -> None:
    assert _reason("INSERT INTO funds VALUES (1)") == "not_select"


def test_reject_update() -> None:
    assert _reason("UPDATE funds SET x = 1") == "not_select"


def test_reject_delete() -> None:
    assert _reason("DELETE FROM funds") == "not_select"


def test_reject_drop() -> None:
    assert _reason("DROP TABLE funds") == "not_select"


def test_reject_create() -> None:
    assert _reason("CREATE TABLE x (id int)") == "not_select"


def test_reject_alter() -> None:
    assert _reason("ALTER TABLE funds ADD COLUMN y int") == "not_select"


def test_reject_truncate() -> None:
    assert _reason("TRUNCATE TABLE funds") == "not_select"


def test_reject_copy_top_level() -> None:
    assert _reason("COPY funds TO '/tmp/x'") == "not_select"


def test_reject_values_statement() -> None:
    # a bare VALUES is not select-shaped
    assert _reason("VALUES (1), (2)") == "not_select"


def test_reject_set_op_with_non_select_operand() -> None:
    # left operand is VALUES -> set-op not select-shaped
    assert _reason("VALUES (1) UNION SELECT 2") == "not_select"


def test_reject_set_op_with_non_select_right_operand() -> None:
    # right operand is VALUES -> covers the right-side recursion branch
    assert _reason("SELECT 1 UNION VALUES (2)") == "not_select"


# ── rejections: forbidden nodes nested (CTE-wrapped DML / SELECT INTO) ─────────


def test_reject_cte_wrapped_delete() -> None:
    sql = "WITH t AS (DELETE FROM funds RETURNING *) SELECT * FROM t"
    assert _reason(sql) == "forbidden_statement"


def test_reject_cte_wrapped_update() -> None:
    sql = "WITH t AS (UPDATE funds SET x = 1 RETURNING *) SELECT * FROM t"
    assert _reason(sql) == "forbidden_statement"


def test_reject_cte_wrapped_insert() -> None:
    sql = "WITH t AS (INSERT INTO funds VALUES (1) RETURNING *) SELECT * FROM t"
    assert _reason(sql) == "forbidden_statement"


def test_reject_select_into() -> None:
    assert _reason("SELECT * INTO newtab FROM funds") == "forbidden_statement"


def test_reject_cte_body_non_select_shaped() -> None:
    # CTE body is a set-op whose operand is VALUES; root is select-shaped and has no
    # forbidden node, so the explicit per-CTE select-shaped check must catch it.
    sql = "WITH t AS (VALUES (1) UNION SELECT 2) SELECT * FROM t"
    assert _reason(sql) == "not_select"


# ── rejections: locking ───────────────────────────────────────────────────────


def test_reject_for_update() -> None:
    assert _reason("SELECT * FROM funds FOR UPDATE") == "locking_not_allowed"


def test_reject_for_share() -> None:
    assert _reason("SELECT * FROM funds FOR SHARE") == "locking_not_allowed"


# ── rejections: table allowlist ───────────────────────────────────────────────


def test_reject_disallowed_table() -> None:
    assert _reason("SELECT * FROM secret_table") == "table_not_allowed"


def test_reject_disallowed_table_in_join() -> None:
    assert _reason("SELECT * FROM funds JOIN secret_table USING (id)") == "table_not_allowed"


def test_reject_disallowed_table_in_subquery() -> None:
    assert _reason("SELECT * FROM funds WHERE id IN (SELECT id FROM secret_table)") == "table_not_allowed"


# ── rejections: schema-qualified allowlist bypass (R3-F2) ─────────────────────


def test_reject_pg_catalog_qualified_allowed_name() -> None:
    # Regression (R3-F2): the allowlist is on the bare name; a same-named object in another schema
    # (pg_catalog.funds) must NOT slip through just because "funds" is allowed.
    assert _reason("SELECT * FROM pg_catalog.funds") == "schema_not_allowed"


def test_reject_arbitrary_schema_qualified_allowed_name() -> None:
    assert _reason("SELECT * FROM someschema.funds") == "schema_not_allowed"
    assert _reason("SELECT * FROM evil_schema.funds") == "schema_not_allowed"


def test_public_qualified_allowed_table_is_allowed() -> None:
    # an explicit `public.` qualifier on an allowlisted table is the one accepted schema
    out = _ok("SELECT * FROM public.funds")
    assert out == "SELECT * FROM public.funds LIMIT 200"


def test_reject_schema_qualified_even_when_bare_name_disallowed() -> None:
    # schema check fires before the bare-name check; a disallowed name in a schema is still rejected
    assert _reason("SELECT * FROM evil_schema.secret_table") == "schema_not_allowed"


# ── rejections: function blocklist ────────────────────────────────────────────


def test_reject_pg_sleep() -> None:
    assert _reason("SELECT pg_sleep(10)") == "blocked_function"


def test_reject_pg_sleep_case_insensitive() -> None:
    assert _reason("SELECT PG_SLEEP(10)") == "blocked_function"


def test_reject_dblink() -> None:
    assert _reason("SELECT * FROM dblink('host=x', 'SELECT 1') AS t(a int)") == "blocked_function"


def test_reject_pg_read_file() -> None:
    assert _reason("SELECT pg_read_file('/etc/passwd')") == "blocked_function"


def test_reject_blocked_function_nested_in_allowed_query() -> None:
    # query touches an allowed table but smuggles pg_sleep in the projection
    assert _reason("SELECT id, pg_sleep(5) FROM funds") == "blocked_function"
