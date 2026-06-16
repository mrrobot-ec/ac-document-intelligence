"""ADVERSARIAL AUDIT — SQL guard table-allowlist bypass via dynamic-SQL functions.

These tests assert the SECURITY INVARIANT the architecture (D6) promises: the agent's
SQL can only read the allowlisted tables. They are RED on the current code = a real
allowlist bypass.

The guard blocklists pg_read_file/dblink/etc by name, but Postgres ships several
*dynamic-SQL* functions that take a SQL string and execute it server-side:
  query_to_xml('<any sql>', ...)        -- runs arbitrary SELECT, incl. pg_authid
  database_to_xml(...)                  -- dumps the WHOLE database
  query_to_xmlschema / cursor_to_xml ...
None are in _FUNCTION_BLOCKLIST, and the inner SQL string is opaque to sqlglot, so the
table-allowlist check never sees `pg_authid`. With no read-only DB role configured
(container uses the same superuser engine), this reads any table in the cluster.
"""
from __future__ import annotations

import pytest

from app.domain.sqlguard import SqlGuardError, validate_sql

ALLOWED = {
    "funds",
    "fund_share_classes",
    "monthly_returns",
    "fund_facts",
    "documents",
    "fund_aliases",
}


@pytest.mark.parametrize(
    "sql",
    [
        # Reads a non-allowlisted catalog table by smuggling SQL through a function arg.
        "SELECT query_to_xml('SELECT * FROM pg_authid', true, false, '')",
        "SELECT * FROM query_to_xml('SELECT * FROM pg_shadow', true, false, '') AS x",
        # Dumps the entire database schema+data.
        "SELECT database_to_xml(true, false, '')",
        # Hidden inside an otherwise-legitimate query over an allowed table.
        "SELECT f.canonical_name, "
        "query_to_xml('SELECT * FROM information_schema.role_table_grants', true, false, '') "
        "FROM funds f",
    ],
)
def test_dynamic_sql_functions_must_be_blocked(sql: str) -> None:
    """EXPECTED-FAIL discovery: these should raise SqlGuardError (blocked_function) but DON'T."""
    with pytest.raises(SqlGuardError):
        validate_sql(sql, ALLOWED)


def test_filesystem_listing_functions_must_be_blocked() -> None:
    """pg_ls_waldir / pg_ls_dir family: pg_ls_dir is blocked, but siblings are not."""
    # pg_ls_dir IS blocked (good) — but these directory-listing siblings are not:
    for sql in ("SELECT pg_ls_waldir()", "SELECT pg_ls_logdir()", "SELECT pg_ls_tmpdir()"):
        with pytest.raises(SqlGuardError):
            validate_sql(sql, ALLOWED)
