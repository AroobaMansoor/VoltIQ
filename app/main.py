"""FastAPI application — Electronics Retail Data Warehouse & BI System.

Run (from project root):  uvicorn backend.app.main:app --reload --port 8000
Interactive API docs:     http://localhost:8000/docs
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from .config import get_settings
from .routers import (bigdata, optimization, customers, dashboard, etl, inventory, meta, olap, predictive, products, reports, schema, sales,
                      sql_lab, suppliers)

log = logging.getLogger("api")

app = FastAPI(
    title="Electronics Retail Data Warehouse & BI API",
    version="1.0.0",
    description="REST API over a MySQL star-schema data warehouse: KPIs, analytics, ETL control, OLAP operations, "
                "safe SQL lab, BI reports and predictive models. Data is a synthetic academic dataset.",
)
# Optimisation: compress JSON responses larger than 1 KB (charts/tables shrink ~85-90%)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(CORSMiddleware, allow_origins=list(get_settings().cors_origins), allow_credentials=False,
                   allow_methods=["GET", "POST"], allow_headers=["*"])

for r in (bigdata, optimization, dashboard, sales, products, customers, inventory, suppliers, etl, schema, olap, sql_lab, reports,
          predictive, meta):
    app.include_router(r.router, prefix="/api")


@app.exception_handler(OperationalError)
async def db_down(_: Request, exc: OperationalError):
    log.error("database unavailable: %s", exc)
    return JSONResponse(status_code=503, content={"detail": "Database unavailable. Check that MySQL is running and "
                                                            "the .env credentials are correct."})


@app.exception_handler(SQLAlchemyError)
async def db_error(_: Request, exc: SQLAlchemyError):
    log.exception("database error")
    msg = str(getattr(exc, "orig", exc))
    if "doesn't exist" in msg:
        return JSONResponse(status_code=503, content={"detail": "Warehouse tables not found — run the ETL "
                                                                "(python -m etl.run_etl --init-db --mode full)."})
    return JSONResponse(status_code=500, content={"detail": f"Database error: {msg[:300]}"})


@app.get("/api/health", tags=["Meta"])
def health():
    from .db import fetch_one
    try:
        fetch_one("SELECT 1 AS ok")
        return {"status": "ok", "database": "connected"}
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={"status": "degraded", "database": str(exc)[:200]})
