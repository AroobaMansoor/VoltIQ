"""Interactive OLAP Cube Lab endpoints."""
from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from ..services import olap_engine as E

router = APIRouter(prefix="/olap", tags=["OLAP Cube"])


class CubeQuery(BaseModel):
    rows: tuple[str, str] = ("product", "category")
    cols: Optional[tuple[str, str]] = ("location", "city")
    measure: str = "total_sales"
    filters: dict[str, Any] = Field(default_factory=dict)


class OperationRequest(BaseModel):
    operation: Literal["rollup", "drilldown", "slice", "dice", "pivot"]
    params: dict[str, Any] = Field(default_factory=dict)


@router.get("/metadata", summary="Cube design: dimensions, hierarchies, measures, members")
def metadata():
    return {
        "dimensions": {d: [l["level"] for l in levels] for d, levels in E.HIERARCHIES.items()},
        "hierarchies": {"time": "All → Year → Quarter → Month → Day", "product": "All → Category → Brand → Product",
                        "location": "All → Region → City → Store"},
        "measures": {k: v[3] for k, v in E.MEASURES.items()},
        "attributes": {k: v[0] for k, v in E.ATTRIBUTES.items()},
        "members": E.dimension_members(),
        "notes": ["Number of Orders is a COUNT DISTINCT (non-additive) measure: it is always recomputed from the "
                  "base facts, never by adding child cells.",
                  "The Pandas cube is an in-memory simulation for teaching, not an enterprise MOLAP server."],
    }


@router.get("/cube", summary="3-D cube cells for the visualisation (Time × Product × Location)")
def cube(measure: str = "total_sales", time_level: str = "year", product_level: str = "category",
         location_level: str = "region", year: Optional[int] = None, category: Optional[str] = None,
         city: Optional[str] = None, region: Optional[str] = None):
    filters = {k: v for k, v in {"Year": year, "Category": category, "City": city, "Region": region}.items() if v}
    return E.cube_cells(measure, time_level, product_level, location_level, filters)


@router.post("/query", summary="Free cube query: choose row/column axes, a measure and filters")
def query(q: CubeQuery):
    axes = [E.Axis(*q.rows)] + ([E.Axis(*q.cols)] if q.cols else [])
    res = E.execute(axes, [q.measure], q.filters)
    if q.cols:
        res["matrix"] = E.to_matrix(res["rows"], E.label_of(axes[0]), E.label_of(axes[1]), q.measure) if res["rows"] else None
    return res


@router.post("/operation", summary="Run one of the five OLAP operations")
def operation(req: OperationRequest):
    return E.operation(req.operation, req.params)


@router.get("/pandas-cube", summary="Pandas pivot_table cube exactly like the course sample code")
def pandas_cube(index: Literal["Category", "Brand", "Region", "City", "Year"] = "Category",
                year: Optional[int] = Query(None)):
    df = E.cube_frame()
    if year:
        df = df[df["Year"] == year]
    import pandas as pd
    cube = pd.pivot_table(df, values=["Total_Sales", "Quantity", "Profit"], index=[index], columns=["Year"],
                          aggfunc="sum", fill_value=0)
    cube.columns = [f"{m}|{y}" for m, y in cube.columns]
    cube = cube.reset_index()
    return {"code": f"cube = pd.pivot_table(df, values=['Total_Sales','Quantity','Profit'], index=['{index}'], "
                    f"columns=['Year'], aggfunc='sum', fill_value=0)",
            "columns": list(cube.columns), "rows": [{k: (round(v, 2) if isinstance(v, float) else (v.item() if hasattr(v, 'item') else v))
                                                    for k, v in r.items()} for r in cube.to_dict("records")]}
