"""Big Data Analytics (PySpark) endpoints.

The Spark job runs as a separate process (python -m bigdata.spark_job) so the API stays
responsive and a JVM crash can never take down the web server. Progress is read from
datasets/lake/results/status.json; results from results.json.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..config import PROJECT_ROOT

router = APIRouter(prefix="/bigdata", tags=["Big Data Analytics"])
RESULTS = PROJECT_ROOT / "datasets" / "lake" / "results"
_proc: dict = {"p": None}


class RunRequest(BaseModel):
    events: int = Field(2_000_000, ge=10_000, le=20_000_000)


def _java() -> dict:
    exe = shutil.which("java")
    home = os.environ.get("JAVA_HOME")
    if not exe and home:
        cand = os.path.join(home, "bin", "java.exe" if os.name == "nt" else "java")
        exe = cand if os.path.exists(cand) else None
    if not exe:
        return {"found": False, "version": None, "major": None}
    try:
        out = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=15)
        text = out.stderr + out.stdout
        m = re.search(r'version "(\d+)(?:\.(\d+))?', text)
        major = int(m.group(1)) if m else None
        if major == 1 and m.group(2):
            major = int(m.group(2))
        line = next((l for l in text.splitlines() if "version" in l), text.strip()[:80])
        return {"found": True, "version": line.strip(), "major": major}
    except Exception as exc:  # noqa: BLE001
        return {"found": False, "version": str(exc)[:120], "major": None}


def _pyspark() -> str | None:
    try:
        import pyspark
        return pyspark.__version__
    except Exception:  # noqa: BLE001
        return None


def _running() -> bool:
    p = _proc["p"]
    return p is not None and p.poll() is None


@router.get("/environment", summary="Is Java / PySpark available?")
def environment():
    j = _java()
    pv = _pyspark()
    ready = bool(j["found"] and (j["major"] or 0) >= 17 and pv)
    problems = []
    if not pv:
        problems.append("PySpark is not installed: run  pip install pyspark pyarrow")
    if not j["found"]:
        problems.append("Java not found: install Java 17 or newer (e.g. Eclipse Temurin JDK 21) and reopen the terminal")
    elif (j["major"] or 0) < 17:
        problems.append(f"Java {j['major']} found but Spark 4 needs Java 17 or newer")
    return {"java": j, "pyspark": pv, "ready": ready, "problems": problems, "os": sys.platform}


@router.post("/run", status_code=202, summary="Start the Spark big-data job")
def run(req: RunRequest):
    if _running():
        raise HTTPException(409, "A Spark job is already running")
    env = environment()
    if not env["ready"]:
        raise HTTPException(400, "Spark cannot start: " + "; ".join(env["problems"]))
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "status.json").write_text(json.dumps({"phase": "starting", "progress": 1, "message": "Launching Spark job",
                                                     "log": []}))
    log = open(RESULTS / "spark_job.log", "w", encoding="utf-8")
    _proc["p"] = subprocess.Popen([sys.executable, "-m", "bigdata.spark_job", "--events", str(req.events)],
                                  cwd=str(PROJECT_ROOT), stdout=log, stderr=subprocess.STDOUT,
                                  env={**os.environ, "PYTHONUNBUFFERED": "1"})
    return {"started": True, "events": req.events}


@router.get("/status", summary="Progress of the current / last Spark job")
def status():
    f = RESULTS / "status.json"
    st = json.loads(f.read_text()) if f.exists() else {"phase": "never-run", "progress": 0, "message": "Not run yet", "log": []}
    st["running"] = _running()
    p = _proc["p"]
    if p is not None and not st["running"] and st.get("phase") not in ("done", "error"):
        tail = (RESULTS / "spark_job.log").read_text(errors="ignore")[-1500:] if (RESULTS / "spark_job.log").exists() else ""
        st.update(phase="error", message=f"Spark process exited with code {p.returncode}", log_tail=tail)
    return st


@router.get("/results", summary="Results of the last successful Spark job")
def results():
    f = RESULTS / "results.json"
    if not f.exists():
        raise HTTPException(404, "No big-data results yet — run the Spark job first")
    return json.loads(f.read_text())
