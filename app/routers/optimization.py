"""Optimisation Center endpoints."""
from __future__ import annotations

from fastapi import APIRouter

from .. import cache
from ..services import optimization_service as O

router = APIRouter(prefix="/optimization", tags=["Optimization"])


@router.post("/run", summary="Run all before/after benchmarks (takes ~10-30 s)")
def run():
    return O.run_all()


@router.get("/results", summary="Latest benchmark results")
def results():
    return {**O.latest(), "cache": cache.info()}
