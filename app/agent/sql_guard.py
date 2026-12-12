"""SQL statement check and hardened connection. Implements 03 'Guardrails' 1-3.

The keyword check is a fast, user-friendly first line. The real guard is the read-only
connection with external access disabled.
"""
from __future__ import annotations

import re
from pathlib import Path

import duckdb

FORBIDDEN_KEYWORDS: list[str] = [
    "INSERT", "UPDATE", "DELETE", "DROP", "CREATE", "ALTER", "ATTACH", "DETACH", "COPY",
    "EXPORT", "IMPORT", "PRAGMA", "INSTALL", "LOAD", "SET", "CALL",
]
FORBIDDEN_FUNCTIONS: list[str] = ["read_csv", "read_parquet", "read_json", "glob"]

_KEYWORD_RE = re.compile(r"\b(" + "|".join(FORBIDDEN_KEYWORDS) + r")\b", re.IGNORECASE)
_FUNC_RE = re.compile(r"\b(" + "|".join(FORBIDDEN_FUNCTIONS) + r")\w*\s*\(", re.IGNORECASE)
_STRING_RE = re.compile(r"'(?:[^']|'')*'")
_COMMENT_RE = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)


class UnsafeSQLError(ValueError):
    """Raised when generated SQL fails the statement check."""


def check_sql(sql: str) -> str:
    """Validate one read-only SELECT/WITH statement; return it with a trailing ';' removed.

    String literals and comments are masked first so values like 'Data Set Co' don't trip the
    keyword check, and so a keyword can't hide inside a comment."""
    if not sql or not sql.strip():
        raise UnsafeSQLError("Empty SQL.")
    stmt = sql.strip().rstrip(";").strip()
    masked = _STRING_RE.sub("''", _COMMENT_RE.sub(" ", stmt))
    if ";" in masked:
        raise UnsafeSQLError("Only one SQL statement is allowed.")
    first = masked.lstrip("( \n\t").split(None, 1)[0].upper() if masked.strip() else ""
    if first not in ("SELECT", "WITH"):
        raise UnsafeSQLError(f"SQL must start with SELECT or WITH (got {first or 'nothing'}).")
    if m := _KEYWORD_RE.search(masked):
        raise UnsafeSQLError(f"Forbidden keyword in SQL: {m.group(1).upper()}")
    if m := _FUNC_RE.search(masked):
        raise UnsafeSQLError(f"Forbidden function in SQL: {m.group(1)}")
    return stmt


def connect_readonly(db_path: Path) -> duckdb.DuckDBPyConnection:
    """Read-only connection with external access disabled (03 Guardrail 2)."""
    return duckdb.connect(str(db_path), read_only=True, config={"enable_external_access": False})


def run_query(con: duckdb.DuckDBPyConnection, sql: str, max_rows: int) -> tuple[list[str], list[tuple]]:
    """Execute checked SQL; return (columns, at most max_rows rows) (03 Guardrail 3)."""
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    return cols, cur.fetchmany(max_rows)
