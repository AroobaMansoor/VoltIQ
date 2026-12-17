"""ETL Pipeline Studio endpoints — run the real pipeline from the UI."""
from __future__ import annotations

import json
import shutil
import threading
from datetime import datetime
from typing import Literal, Optional

import pandas as pd
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

from ..config import get_settings
from ..db import fetch_all, fetch_one
from ..services import olap_engine

router = APIRouter(prefix="/etl", tags=["ETL Pipeline"])
_last_error: dict = {"message": None}


class RunRequest(BaseModel):
    mode: Literal["incremental", "full"] = "incremental"


def _background(mode: str):
    from etl.pipeline import ETLPipeline
    try:
        ETLPipeline(mode=mode, triggered_by="api").run()
        _last_error["message"] = None
    except Exception as exc:  # noqa: BLE001 — recorded in etl_run_log as FAILED
        _last_error["message"] = f"{type(exc).__name__}: {exc}"
    finally:
        olap_engine.invalidate_cache()
        from .. import cache
        cache.clear()


@router.post("/run", status_code=202, summary="Start an ETL run in the background")
def run(req: RunRequest):
    from etl.pipeline import is_running
    if is_running():
        raise HTTPException(409, "An ETL run is already in progress")
    t = threading.Thread(target=_background, args=(req.mode,), daemon=True)
    t.start()
    return {"started": True, "mode": req.mode, "message": "ETL started — poll /api/etl/status"}


@router.get("/status", summary="Is a run in progress? Last run and last successful run")
def status():
    from etl.pipeline import is_running
    last = fetch_one("SELECT Run_ID, Started_At, Finished_At, Status, Mode, Triggered_By FROM etl_run_log "
                     "ORDER BY Run_ID DESC LIMIT 1")
    ok = fetch_one("SELECT Run_ID, Started_At, Finished_At, Mode FROM etl_run_log WHERE Status='SUCCESS' "
                   "ORDER BY Run_ID DESC LIMIT 1")
    steps = fetch_all("SELECT Logged_At, Phase, Source, Level, Message, Records FROM etl_step_log WHERE Run_ID = :r "
                      "ORDER BY Step_ID", {"r": last.get("Run_ID")}) if last else []
    return {"running": is_running(), "last_run": last or None, "last_success": ok or None, "live_steps": steps,
            "last_error": _last_error["message"]}


@router.get("/runs", summary="ETL run history")
def runs(limit: int = Query(20, ge=1, le=200)):
    rows = fetch_all(f"""SELECT r.Run_ID, r.Started_At, r.Finished_At, r.Status, r.Mode, r.Triggered_By, r.Error_Message,
        TIMESTAMPDIFF(SECOND, r.Started_At, r.Finished_At) AS duration_sec,
        (SELECT COUNT(*) FROM etl_rejected_records x WHERE x.Run_ID = r.Run_ID) AS rejected
        FROM etl_run_log r ORDER BY r.Run_ID DESC LIMIT {int(limit)}""")
    return rows


@router.get("/runs/{run_id}", summary="Full summary, step log and rejection breakdown of one run")
def run_detail(run_id: int):
    r = fetch_one("SELECT * FROM etl_run_log WHERE Run_ID = :r", {"r": run_id})
    if not r:
        raise HTTPException(404, "Run not found")
    r["summary"] = json.loads(r.pop("Summary_JSON") or "{}")
    r["steps"] = fetch_all("SELECT Logged_At, Phase, Source, Level, Message, Records FROM etl_step_log "
                           "WHERE Run_ID = :r ORDER BY Step_ID", {"r": run_id})
    r["rejections"] = fetch_all("SELECT Source, Reason, COUNT(*) AS n FROM etl_rejected_records WHERE Run_ID = :r "
                                "GROUP BY Source, Reason ORDER BY Source, n DESC", {"r": run_id})
    return r


@router.get("/runs/{run_id}/rejected", summary="Quarantined records of a run")
def rejected(run_id: int, source: Optional[str] = None, page: int = Query(1, ge=1),
             page_size: int = Query(25, ge=5, le=200)):
    w, p = "WHERE Run_ID = :r", {"r": run_id}
    if source:
        w += " AND Source = :s"; p["s"] = source
    total = fetch_one(f"SELECT COUNT(*) AS n FROM etl_rejected_records {w}", p)["n"]
    rows = fetch_all(f"SELECT Reject_ID, Source, Source_Row, Reason, Record_JSON FROM etl_rejected_records {w} "
                     f"ORDER BY Reject_ID LIMIT {int(page_size)} OFFSET {int((page - 1) * page_size)}", p)
    for x in rows:
        x["record"] = json.loads(x.pop("Record_JSON") or "{}")
    return {"total": total, "page": page, "rows": rows}


@router.get("/sources", summary="The independent operational data sources")
def sources():
    from etl.pipeline import SOURCES, TARGET_TABLE, file_hash
    raw = get_settings().raw_data_dir
    out = []
    for name, m in SOURCES.items():
        path = raw / m["file"]
        reg = fetch_one("SELECT File_Hash, Loaded_At, Run_ID FROM etl_file_registry WHERE Source = :s "
                        "ORDER BY Registry_ID DESC LIMIT 1", {"s": name})
        h = file_hash(path) if path.exists() else None
        out.append({"name": name, **m, "target": TARGET_TABLE[name], "exists": path.exists(),
                    "size_kb": round(path.stat().st_size / 1024, 1) if path.exists() else None,
                    "modified": datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds") if path.exists() else None,
                    "changed_since_last_load": (h != reg.get("File_Hash")) if reg else True,
                    "last_loaded_run": reg.get("Run_ID")})
    return out


@router.get("/sources/{name}/preview", summary="First rows of a raw source (before cleaning)")
def preview(name: str, rows: int = Query(10, ge=1, le=100)):
    from etl.pipeline import SOURCES, ETLPipeline
    if name not in SOURCES:
        raise HTTPException(404, "Unknown source")
    m = SOURCES[name]
    path = get_settings().raw_data_dir / m["file"]
    if m["kind"] == "CSV":
        df = pd.read_csv(path, dtype=str, keep_default_na=False, nrows=rows)
    elif m["kind"] == "Excel":
        df = pd.read_excel(path, dtype=str, keep_default_na=False, nrows=rows)
    else:
        import sqlite3
        con = sqlite3.connect(path)
        df = pd.read_sql(f"SELECT * FROM stores LIMIT {int(rows)}", con).astype(str)
        con.close()
    return {"source": name, "columns": list(df.columns), "rows": df.to_dict("records")}


@router.post("/sources/{name}/upload", summary="Replace a CSV/Excel source file (structure is validated first)")
async def upload(name: str, file: UploadFile = File(...)):
    from etl.pipeline import SOURCES
    from etl.transform import StructureError, validate_structure
    if name not in SOURCES or SOURCES[name]["kind"] not in ("CSV", "Excel"):
        raise HTTPException(400, "Only CSV / Excel sources can be uploaded")
    data = await file.read()
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(413, "File larger than 25 MB")
    import io
    try:
        df = (pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False) if SOURCES[name]["kind"] == "CSV"
              else pd.read_excel(io.BytesIO(data), dtype=str, keep_default_na=False))
        validate_structure(name, df)
    except StructureError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, f"Could not read file: {e}") from e
    dest = get_settings().raw_data_dir / SOURCES[name]["file"]
    backup = dest.with_suffix(dest.suffix + ".bak")
    if dest.exists():
        shutil.copy2(dest, backup)
    dest.write_bytes(data)
    return {"source": name, "rows": len(df), "saved_as": dest.name, "backup": backup.name,
            "next": "Run the ETL to load the new file"}


@router.post("/sources/reset", summary="Regenerate the original synthetic source files (seed 42)")
def reset_sources():
    from etl import generate_dataset
    from etl.pipeline import is_running
    if is_running():
        raise HTTPException(409, "ETL is running")
    meta = generate_dataset.main_quiet()
    return {"regenerated": True, "true_counts": meta["true_counts"]}
