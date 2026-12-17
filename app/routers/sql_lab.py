"""SQL Analytics Lab — predefined read-only queries (+ validated custom SELECT)."""
from __future__ import annotations

import io
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..services.sql_registry import QUERIES, QUERY_INDEX
from ..services.sql_runner import run_readonly, validate_select

router = APIRouter(prefix="/sql-lab", tags=["SQL Analytics Lab"])


class RunBody(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


class CustomBody(BaseModel):
    sql: str


def _params(q: dict, given: dict) -> dict:
    allowed = q.get("params", {})
    out = dict(allowed)
    for k, v in (given or {}).items():
        if k not in allowed:
            raise HTTPException(422, f"Unknown parameter '{k}' for query {q['id']}")
        if isinstance(allowed[k], int):
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise HTTPException(422, f"Parameter '{k}' must be an integer") from None
        elif not isinstance(v, str) or len(v) > 60:
            raise HTTPException(422, f"Parameter '{k}' must be a short string")
        out[k] = v
    return out


@router.get("/queries", summary="List of predefined analytical queries")
def list_queries():
    return [{k: q.get(k) for k in ("id", "title", "group", "description", "sql", "params")} for q in QUERIES]


@router.post("/queries/{qid}/run", summary="Execute a predefined query (read-only transaction)")
def run_query(qid: str, body: RunBody | None = None):
    q = QUERY_INDEX.get(qid)
    if not q:
        raise HTTPException(404, "Unknown query id")
    params = _params(q, body.params if body else {})
    res = run_readonly(q["sql"].rstrip().rstrip(";"), params)
    return {"id": qid, "title": q["title"], "sql": q["sql"], "params": params, **res}


@router.post("/custom", summary="Run a validated custom SELECT (read-only, time & row limited)")
def run_custom(body: CustomBody):
    sql = validate_select(body.sql)
    return {"sql": sql, **run_readonly(sql)}


@router.get("/queries/{qid}/export", summary="Export a query result as CSV or Excel")
def export(qid: str, format: Literal["csv", "xlsx"] = "csv", year: int | None = Query(None),
           category: str | None = None, city: str | None = None):
    q = QUERY_INDEX.get(qid)
    if not q:
        raise HTTPException(404, "Unknown query id")
    given = {k: v for k, v in {"year": year, "category": category, "city": city}.items()
             if v is not None and k in q.get("params", {})}
    res = run_readonly(q["sql"].rstrip().rstrip(";"), _params(q, given), max_rows=100000)
    df = pd.DataFrame(res["rows"], columns=res["columns"])
    buf = io.BytesIO()
    if format == "csv":
        buf.write(df.to_csv(index=False).encode("utf-8"))
        media = "text/csv"
    else:
        with pd.ExcelWriter(buf, engine="openpyxl") as xw:
            df.to_excel(xw, index=False, sheet_name=qid[:31])
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    buf.seek(0)
    return StreamingResponse(buf, media_type=media,
                             headers={"Content-Disposition": f'attachment; filename="{qid}.{format}"'})
