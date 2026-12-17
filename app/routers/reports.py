"""Business Intelligence report endpoints."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from ..config import PROJECT_ROOT
from ..filters import Filters, get_filters
from ..services import reports_service as R

router = APIRouter(prefix="/reports", tags=["BI Reports"])
MEDIA = {"csv": "text/csv", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "pdf": "application/pdf"}


@router.get("", summary="Available reports")
def list_reports():
    return [{"id": k, "title": t, "description": d} for k, (t, d) in R.REPORTS.items()]


@router.get("/{report_id}", summary="Report preview (JSON)")
def preview(report_id: str, f: Filters = Depends(get_filters)):
    return R.build(report_id, f)


@router.get("/{report_id}/export", summary="Download report as CSV, Excel or PDF")
def export(report_id: str, format: Literal["csv", "xlsx", "pdf"] = "pdf", save_copy: bool = False,
           f: Filters = Depends(get_filters)):
    rep = R.build(report_id, f)
    data = {"csv": R.to_csv, "xlsx": R.to_xlsx, "pdf": R.to_pdf}[format](rep)
    name = f"{report_id}_{datetime.now():%Y%m%d_%H%M%S}.{format}"
    if save_copy:
        out = PROJECT_ROOT / "reports" / "generated"
        out.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(data)
    return Response(content=data, media_type=MEDIA[format],
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
