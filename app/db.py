"""SQLAlchemy engine + small query helpers shared by the API and the ETL."""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from .config import PROJECT_ROOT, get_settings

_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_engine(get_settings().url(), pool_pre_ping=True, pool_recycle=1800, future=True)
    return _engine


def reset_engine() -> None:
    global _engine
    if _engine is not None:
        _engine.dispose()
    _engine = None


def _clean(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def fetch_all(sql: str, params: dict | None = None) -> list[dict]:
    with get_engine().connect() as con:
        res = con.execute(text(sql), params or {})
        cols = list(res.keys())
        return [{c: _clean(v) for c, v in zip(cols, row)} for row in res.fetchall()]


def fetch_one(sql: str, params: dict | None = None) -> dict:
    rows = fetch_all(sql, params)
    return rows[0] if rows else {}


def fetch_df(sql: str, params: dict | None = None) -> pd.DataFrame:
    with get_engine().connect() as con:
        df = pd.read_sql(text(sql), con, params=params or {})
    for c in df.columns:
        if df[c].dtype == object and len(df) and isinstance(df[c].iloc[0], Decimal):
            df[c] = df[c].astype(float)
    return df


def split_sql(script: str) -> list[str]:
    no_comments = "\n".join(l for l in script.splitlines() if not l.strip().startswith("--"))
    return [s.strip() for s in re.split(r";\s*(?:\n|$)", no_comments) if s.strip()]


def run_sql_file(path: Path, engine: Engine | None = None) -> int:
    eng = engine or get_engine()
    stmts = split_sql(Path(path).read_text())
    with eng.begin() as con:
        for s in stmts:
            con.exec_driver_sql(s)
    return len(stmts)


def init_database(drop: bool = True) -> None:
    """Create the database (if missing) and apply schema + views."""
    s = get_settings()
    server = create_engine(s.url(database=""), future=True)
    with server.begin() as con:
        con.exec_driver_sql(f"CREATE DATABASE IF NOT EXISTS `{s.db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
    server.dispose()
    reset_engine()
    if drop:
        run_sql_file(PROJECT_ROOT / "database" / "schema.sql")
        run_sql_file(PROJECT_ROOT / "database" / "optimization.sql")
    run_sql_file(PROJECT_ROOT / "database" / "views.sql")


def schema_exists() -> bool:
    try:
        r = fetch_one("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema = DATABASE() "
                      "AND table_name = 'Fact_Sales'")
        return bool(r.get("n"))
    except Exception:
        return False
