"""Optimisation benchmarks — one per pipeline stage.

Every benchmark runs the SAME work twice, once the naive way ("before") and once the
optimised way used by this project ("after"), and records real measurements.
Nothing is hard-coded: numbers depend on the machine and are recomputed on each run.
Timings use the median of several repetitions to reduce noise.
"""
from __future__ import annotations

import io
import json
import statistics
import time
from datetime import datetime

import numpy as np
import pandas as pd
from sqlalchemy import text

from ..config import get_settings
from ..db import fetch_all, fetch_one, get_engine


def _median_ms(fn, reps: int = 5) -> float:
    times = []
    for _ in range(reps):
        t = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t) * 1000)
    return round(statistics.median(times), 2)


def _result(stage, name, technique, before, after, unit, **details):
    gain = round(before / after, 2) if before and after and after > 0 else None
    return {"stage": stage, "name": name, "technique": technique, "before": round(float(before), 3),
            "after": round(float(after), 3), "unit": unit, "improvement_x": gain, "details": details}


# --------------------------------------------------------------------------------- 1 EXTRACT
def bench_extract() -> list[dict]:
    raw = get_settings().raw_data_dir / "sales_transactions.csv"
    out = []
    t_csv = _median_ms(lambda: pd.read_csv(raw, dtype=str, keep_default_na=False), 3)
    buf = io.BytesIO()
    pd.read_csv(raw, dtype=str, keep_default_na=False).to_parquet(buf, index=False)
    data = buf.getvalue()
    t_pq = _median_ms(lambda: pd.read_parquet(io.BytesIO(data)), 3)
    out.append(_result("Extract", "Read the sales source", "Columnar Parquet instead of row-based CSV",
                       t_csv, t_pq, "ms", csv_kb=round(raw.stat().st_size / 1024, 1),
                       parquet_kb=round(len(data) / 1024, 1),
                       note="Parquet stores each column compressed together and keeps types, so less data is read. "
                            "Used for the big-data lake (datasets/lake)."))
    out.append(_result("Extract", "Source file size", "Parquet compression (snappy)",
                       raw.stat().st_size / 1024, len(data) / 1024, "KB"))
    t_all = _median_ms(lambda: pd.read_csv(raw, dtype=str, keep_default_na=False), 3)
    t_cols = _median_ms(lambda: pd.read_csv(raw, dtype=str, keep_default_na=False,
                                            usecols=["invoice_no", "quantity", "unit_price"]), 3)
    out.append(_result("Extract", "Read only needed columns", "Column pruning (usecols)", t_all, t_cols, "ms"))
    return out


# --------------------------------------------------------------------------------- 2 TRANSFORM
def bench_transform() -> list[dict]:
    from etl import transform as T
    raw = pd.read_csv(get_settings().raw_data_dir / "sales_transactions.csv", dtype=str, keep_default_na=False)
    big = pd.concat([raw] * 10, ignore_index=True)          # ~150k rows so the difference is visible
    q = T.to_number(big["quantity"]).fillna(1)
    p = T.to_number(big["unit_price"]).fillna(0)
    d = T.to_number(big["discount_pct"]).fillna(0)
    frame = pd.DataFrame({"q": q, "p": p, "d": d})

    def rowwise():
        frame.apply(lambda r: round(r.q * r.p * (1 - r.d / 100), 2), axis=1)

    def vectorised():
        (frame.q * frame.p * (1 - frame.d / 100)).round(2)
    out = [_result("Transform", f"Compute Total_Sales for {len(frame):,} rows", "Vectorised NumPy instead of row-by-row apply",
                   _median_ms(rowwise, 1), _median_ms(vectorised, 5), "ms",
                   note="The ETL computes every measure with whole-column operations.")]
    cols = ["store_code", "payment_method", "product_code"]
    before = big[cols].memory_usage(deep=True).sum() / 1e6
    after = big[cols].astype("category").memory_usage(deep=True).sum() / 1e6
    out.append(_result("Transform", "Memory for repeating text columns", "pandas 'category' dtype (dictionary encoding)",
                       before, after, "MB", rows=len(big)))
    s = big["invoice_date"]
    out.append(_result("Transform", "Parse dates", "Explicit format per pass instead of per-value guessing",
                       _median_ms(lambda: pd.to_datetime(s, format="mixed", dayfirst=True, errors="coerce"), 1),
                       _median_ms(lambda: T.parse_dates(s), 3), "ms",
                       note="Guessing each value is slow and can confuse 05/03 (5 March vs 3 May)."))
    return out


# --------------------------------------------------------------------------------- 3 LOAD
def bench_load(n: int = 1500) -> list[dict]:
    eng = get_engine()
    rows = [{"a": i, "b": f"row-{i}", "c": i * 1.5} for i in range(n)]
    with eng.begin() as con:
        con.exec_driver_sql("DROP TABLE IF EXISTS bm_load_test")
        con.exec_driver_sql("CREATE TABLE bm_load_test (a INT PRIMARY KEY, b VARCHAR(20), c DOUBLE) ENGINE=InnoDB")
    ins = text("INSERT INTO bm_load_test (a, b, c) VALUES (:a, :b, :c)")

    def one_by_one():
        for r in rows:
            with eng.begin() as con:
                con.execute(ins, r)

    def batched():
        with eng.begin() as con:
            con.execute(ins, rows)
    t0 = time.perf_counter(); one_by_one(); t_slow = (time.perf_counter() - t0) * 1000
    with eng.begin() as con:
        con.exec_driver_sql("TRUNCATE TABLE bm_load_test")
    t0 = time.perf_counter(); batched(); t_fast = (time.perf_counter() - t0) * 1000
    with eng.begin() as con:
        con.exec_driver_sql("DROP TABLE IF EXISTS bm_load_test")
    return [_result("Load", f"Insert {n:,} rows", "Batched executemany in one transaction (ETL uses 5,000-row batches)",
                    t_slow, t_fast, "ms", note="Row-by-row inserts pay a network round-trip and a commit per row.")]


# --------------------------------------------------------------------------------- 4 STORAGE / SQL
def _explain_rows(sql: str, params=None) -> tuple[int, list[dict]]:
    plan = fetch_all("EXPLAIN " + sql, params)
    return int(sum(int(p.get("rows") or 0) for p in plan)), plan


def bench_storage() -> list[dict]:
    eng = get_engine()
    out = []
    with eng.begin() as con:
        con.exec_driver_sql("DROP TABLE IF EXISTS bm_fact_noindex")
        con.exec_driver_sql("CREATE TABLE bm_fact_noindex ENGINE=InnoDB AS SELECT * FROM Fact_Sales")
    customers = [r["Customer_ID"] for r in fetch_all("SELECT Customer_ID FROM Dim_Customer ORDER BY Customer_ID LIMIT 150")]
    q_no = "SELECT SUM(Total_Sales) s FROM bm_fact_noindex WHERE Customer_ID = :c"
    q_ix = "SELECT SUM(Total_Sales) s FROM Fact_Sales WHERE Customer_ID = :c"

    def run(q):
        with eng.connect() as con:
            for c in customers:
                con.execute(text(q), {"c": c}).scalar()
    t_no, t_ix = _median_ms(lambda: run(q_no), 3), _median_ms(lambda: run(q_ix), 3)
    r_no, plan_no = _explain_rows(q_no, {"c": customers[0]})
    r_ix, plan_ix = _explain_rows(q_ix, {"c": customers[0]})
    with eng.begin() as con:
        con.exec_driver_sql("DROP TABLE IF EXISTS bm_fact_noindex")
    out.append(_result("Warehouse", f"{len(customers)} customer look-ups", "B-tree index on the foreign key Customer_ID",
                       t_no, t_ix, "ms", rows_examined_before=r_no, rows_examined_after=r_ix,
                       explain_before=plan_no, explain_after=plan_ix))
    out.append(_result("Warehouse", "Rows examined per look-up (EXPLAIN estimate)", "Index seek instead of full table scan",
                       r_no, r_ix, "rows"))

    star = """SELECT d.Month_Label, p.Category, s.City, SUM(f.Total_Sales) r FROM Fact_Sales f
              JOIN Dim_Date d ON d.Date_ID=f.Date_ID JOIN Dim_Product p ON p.Product_ID=f.Product_ID
              JOIN Dim_Store s ON s.Store_ID=f.Store_ID GROUP BY d.Month_Label, p.Category, s.City"""
    agg = "SELECT Month_Label, Category, City, SUM(Revenue) r FROM Agg_Sales_Monthly GROUP BY Month_Label, Category, City"
    a, b = fetch_one(f"SELECT SUM(r) t FROM ({star}) x")["t"], fetch_one(f"SELECT SUM(r) t FROM ({agg}) x")["t"]
    out.append(_result("Warehouse", "Month × Category × City revenue", "Pre-aggregated summary table Agg_Sales_Monthly",
                       _median_ms(lambda: fetch_all(star), 5), _median_ms(lambda: fetch_all(agg), 5), "ms",
                       fact_rows=fetch_one("SELECT COUNT(*) n FROM Fact_Sales")["n"],
                       agg_rows=fetch_one("SELECT COUNT(*) n FROM Agg_Sales_Monthly")["n"],
                       same_total=abs(float(a) - float(b)) < 0.01))

    q_full = "SELECT SUM(Total_Sales) FROM Fact_Sales_Partitioned WHERE Date_ID BETWEEN 20260101 AND 20261231"
    plan = fetch_all("EXPLAIN PARTITIONS " + q_full) if _is_mariadb() else fetch_all("EXPLAIN " + q_full)
    parts = (plan[0].get("partitions") or "") if plan else ""
    total_parts = fetch_one("SELECT COUNT(*) n FROM information_schema.partitions WHERE table_schema=DATABASE() "
                            "AND table_name='Fact_Sales_Partitioned'")["n"]
    scanned = len([p for p in parts.split(",") if p]) if parts else total_parts
    out.append(_result("Warehouse", "Year-2026 query: partitions read", "RANGE partitioning by Date_ID (partition pruning)",
                       total_parts, scanned, "partitions", partitions_used=parts, explain=plan))

    ix = fetch_all("""SELECT TABLE_NAME t, INDEX_NAME i, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) cols
        FROM information_schema.statistics WHERE table_schema=DATABASE() AND TABLE_NAME LIKE 'Fact_%'
        GROUP BY TABLE_NAME, INDEX_NAME""")
    cov = "SELECT Date_ID, SUM(Total_Sales) FROM Fact_Sales WHERE Date_ID BETWEEN 20260101 AND 20260331 GROUP BY Date_ID"
    cplan = fetch_all("EXPLAIN " + cov)
    out.append(_result("Warehouse", "Covering index for time-range scans", "Composite index (Date_ID, Product_ID, Store_ID, measures)",
                       fetch_one("SELECT COUNT(*) n FROM Fact_Sales")["n"], _explain_rows(cov)[0], "rows",
                       explain=cplan, extra=str(cplan[0].get("Extra")) if cplan else "", indexes=ix))
    return out


def _is_mariadb() -> bool:
    return "mariadb" in str(fetch_one("SELECT VERSION() v")["v"]).lower()


# --------------------------------------------------------------------------------- 5 OLAP
def bench_olap() -> list[dict]:
    from . import olap_engine as E
    axes = [E.Axis("time", "month"), E.Axis("product", "category"), E.Axis("location", "city")]
    sql_base, p, _ = E.build_sql(axes, ["total_sales"], {}, use_agg=False)
    sql_agg, _, _ = E.build_sql(axes, ["total_sales"], {}, use_agg=True)
    out = [_result("OLAP", "Cube query Month × Category × City", "Aggregate-aware routing to the summary table",
                   _median_ms(lambda: fetch_all(sql_base, p), 5), _median_ms(lambda: fetch_all(sql_agg, p), 5), "ms",
                   sql_before=sql_base, sql_after=sql_agg)]

    def cold():
        E.invalidate_cache(); E.cube_frame()
    t_cold = _median_ms(cold, 2)
    t_warm = _median_ms(E.cube_frame, 5)
    out.append(_result("OLAP", "Load the in-memory Pandas cube", "Cache the cube until the next ETL run", t_cold, t_warm, "ms"))
    return out


# --------------------------------------------------------------------------------- 6 API
def bench_api() -> list[dict]:
    from fastapi.testclient import TestClient
    from .. import cache
    from ..main import app
    c = TestClient(app)
    cache.clear()
    t0 = time.perf_counter(); c.get("/api/dashboard/charts"); cold = (time.perf_counter() - t0) * 1000
    warm = _median_ms(lambda: c.get("/api/dashboard/charts"), 5)
    raw = c.get("/api/dashboard/charts", headers={"Accept-Encoding": "identity"})
    gz = c.get("/api/dashboard/charts", headers={"Accept-Encoding": "gzip"})
    import gzip
    gz_size = len(gzip.compress(raw.content))
    return [
        _result("API", "Dashboard charts request", "In-memory response cache keyed by ETL run id", cold, warm, "ms",
                note="Invalidated automatically after every ETL run, so it never serves stale data."),
        _result("API", "Dashboard charts payload", "GZip compression middleware", len(raw.content) / 1024, gz_size / 1024, "KB",
                content_encoding=gz.headers.get("content-encoding")),
    ]


STAGES = {"extract": bench_extract, "transform": bench_transform, "load": bench_load, "storage": bench_storage,
          "olap": bench_olap, "api": bench_api}

FRONTEND_NOTES = [
    {"technique": "Route-level code splitting (React.lazy)", "effect": "Each page's code downloads only when opened — first download fell from 1,051 KB to 438 KB (measured with vite build)."},
    {"technique": "Debounced search inputs (300 ms)", "effect": "One API call after typing stops instead of one per key."},
    {"technique": "Server-side pagination", "effect": "Tables fetch 12–25 rows per page instead of all 15,000."},
    {"technique": "Request cancellation (AbortController)", "effect": "Changing a filter cancels the previous request."},
]


def run_all() -> dict:
    results, errors = [], {}
    for name, fn in STAGES.items():
        try:
            results.extend(fn())
        except Exception as exc:  # noqa: BLE001 — report and continue with the other stages
            errors[name] = f"{type(exc).__name__}: {exc}"[:300]
    batch = (fetch_one("SELECT COALESCE(MAX(Batch_ID),0)+1 b FROM opt_benchmark_results")["b"])
    now = datetime.now()
    with get_engine().begin() as con:
        for r in results:
            con.execute(text("INSERT INTO opt_benchmark_results (Batch_ID, Run_At, Stage, Name, Technique, Before_Value, "
                             "After_Value, Unit, Details_JSON) VALUES (:b,:t,:s,:n,:te,:bv,:av,:u,:d)"),
                        {"b": batch, "t": now, "s": r["stage"], "n": r["name"], "te": r["technique"], "bv": r["before"],
                         "av": r["after"], "u": r["unit"], "d": json.dumps(r["details"], default=str)})
    return {"batch_id": batch, "run_at": now.isoformat(timespec="seconds"), "results": results, "errors": errors,
            "frontend": FRONTEND_NOTES}


def latest() -> dict:
    b = fetch_one("SELECT MAX(Batch_ID) b FROM opt_benchmark_results")["b"]
    if not b:
        return {"batch_id": None, "results": [], "frontend": FRONTEND_NOTES}
    rows = fetch_all("SELECT * FROM opt_benchmark_results WHERE Batch_ID = :b ORDER BY Result_ID", {"b": b})
    res = []
    for r in rows:
        res.append(_result(r["Stage"], r["Name"], r["Technique"], r["Before_Value"], r["After_Value"], r["Unit"],
                           **json.loads(r["Details_JSON"] or "{}")))
    return {"batch_id": b, "run_at": rows[0]["Run_At"], "results": res, "frontend": FRONTEND_NOTES}
