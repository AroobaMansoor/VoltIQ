"""Safe, read-only SQL execution for the SQL Analytics Lab.

Defence in depth:
 1. Only predefined queries run by id (default); optional custom SELECT is validated.
 2. Validation: single statement, must start with SELECT/WITH, deny-list of write/admin keywords.
 3. Executed inside `START TRANSACTION READ ONLY` and always rolled back.
 4. Server-side statement timeout + row cap.
 (Production tip: also point DB_USER at an account that only has SELECT privileges.)
"""
from __future__ import annotations

import re
import time

from fastapi import HTTPException
from sqlalchemy import text

from ..config import get_settings
from ..db import _clean, get_engine

FORBIDDEN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE|REPLACE|RENAME|LOAD|CALL|HANDLER|LOCK|UNLOCK|"
    r"SET|COMMIT|ROLLBACK|SAVEPOINT|PREPARE|EXECUTE|DEALLOCATE|SLEEP|BENCHMARK|OUTFILE|DUMPFILE|SHUTDOWN|KILL|"
    r"INSTALL|UNINSTALL|FLUSH|RESET|PURGE|ANALYZE|OPTIMIZE|REPAIR|USE|GET_LOCK|LOAD_FILE)\b", re.I)


def strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"(--|#)[^\n]*", " ", sql)
    return sql.strip()


def validate_select(sql: str) -> str:
    if not sql or len(sql) > 8000:
        raise HTTPException(422, "Query is empty or longer than 8000 characters")
    body = strip_comments(sql).rstrip(";").strip()
    if ";" in body:
        raise HTTPException(422, "Only a single statement is allowed")
    if not re.match(r"^(SELECT|WITH)\b", body, re.I):
        raise HTTPException(422, "Only read-only SELECT / WITH queries are allowed")
    # ignore keywords inside string literals when checking
    no_strings = re.sub(r"'(?:''|[^'])*'", "''", body)
    m = FORBIDDEN.search(no_strings)
    if m:
        raise HTTPException(422, f"Keyword '{m.group(1).upper()}' is not allowed in the SQL Lab")
    if re.search(r"\binformation_schema\b|\bmysql\.|\bperformance_schema\b|\bsys\.", no_strings, re.I):
        raise HTTPException(422, "System schemas cannot be queried from the SQL Lab")
    return body


def run_readonly(sql: str, params: dict | None = None, max_rows: int | None = None) -> dict:
    s = get_settings()
    cap = max_rows or s.sql_lab_max_rows
    eng = get_engine()
    t0 = time.perf_counter()
    with eng.connect() as con:
        version = con.exec_driver_sql("SELECT VERSION()").scalar() or ""
        if "mariadb" in version.lower():
            con.exec_driver_sql(f"SET SESSION max_statement_time = {s.sql_lab_timeout_ms / 1000:.1f}")
        else:
            con.exec_driver_sql(f"SET SESSION max_execution_time = {int(s.sql_lab_timeout_ms)}")
        con.exec_driver_sql("COMMIT")
        con.exec_driver_sql("START TRANSACTION READ ONLY")
        try:
            res = con.execute(text(sql), params or {})
            cols = list(res.keys())
            rows = res.fetchmany(cap + 1)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(400, f"SQL error: {getattr(exc, 'orig', exc)}") from exc
        finally:
            con.exec_driver_sql("ROLLBACK")
            if "mariadb" in version.lower():
                con.exec_driver_sql("SET SESSION max_statement_time = 0")
            else:
                con.exec_driver_sql("SET SESSION max_execution_time = 0")
    ms = round((time.perf_counter() - t0) * 1000, 1)
    truncated = len(rows) > cap
    rows = rows[:cap]
    return {"columns": cols, "rows": [{c: _clean(v) for c, v in zip(cols, r)} for r in rows],
            "row_count": len(rows), "truncated": truncated, "duration_ms": ms}
