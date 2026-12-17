"""Predictive analytics endpoints."""
from __future__ import annotations

from typing import Literal, Optional

from ..cache import cached
from fastapi import APIRouter, Query

from ..services import predictive_service as P

router = APIRouter(prefix="/predictive", tags=["Predictive Analytics"])


@router.get("/forecast", summary="Monthly sales forecast (Linear Regression: trend + seasonality)")
@cached
def forecast(horizon: int = Query(6, ge=1, le=12), test_months: int = Query(6, ge=3, le=9),
             category: Optional[str] = None, target: Literal["revenue", "units"] = "revenue"):
    return P.forecast(horizon, test_months, category, target)


@router.get("/segments", summary="K-Means customer segmentation (RFM)")
@cached
def segments(k: Optional[int] = Query(None, ge=2, le=8)):
    return P.segments(k)


@router.get("/demand-trends", summary="Category demand trend analysis")
@cached
def demand():
    return P.demand_trends()


@router.get("/inventory-risk", summary="Stock-out and dead-stock risk indicators")
@cached
def inventory_risk(limit: int = Query(50, ge=1, le=500)):
    return P.inventory_risk(limit)
