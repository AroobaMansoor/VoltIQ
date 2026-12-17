"""OLAP engine — Time × Product × Location cube over Fact_Sales.

Two independent implementations are run side by side for every operation:
  * ROLAP  : a generated SQL GROUP BY executed by MySQL on the star schema.
  * Pandas : the same aggregation on an in-memory DataFrame (a cube *simulation*,
             in the spirit of MOLAP — it is NOT an enterprise MOLAP server).
The API returns both results plus a reconciliation check so the viva can show
that the two engines agree.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import pandas as pd
from fastapi import HTTPException

from ..db import fetch_all, fetch_df, fetch_one

# dimension -> ordered levels (coarse -> fine). Each level lists the GROUP BY columns
# (all ancestors included so the hierarchy is preserved) and the label column.
HIERARCHIES = {
    "time": [
        {"level": "all", "cols": [], "label": None},
        {"level": "year", "cols": [("Year", "d.Year")], "label": "Year"},
        {"level": "quarter", "cols": [("Year", "d.Year"), ("Quarter", "d.Quarter_Label")], "label": "Quarter"},
        {"level": "month", "cols": [("Year", "d.Year"), ("Quarter", "d.Quarter_Label"), ("Month", "d.Month_Label")],
         "label": "Month"},
        {"level": "day", "cols": [("Year", "d.Year"), ("Quarter", "d.Quarter_Label"), ("Month", "d.Month_Label"),
                                  ("Day", "d.Full_Date")], "label": "Day"},
    ],
    "product": [
        {"level": "all", "cols": [], "label": None},
        {"level": "category", "cols": [("Category", "p.Category")], "label": "Category"},
        {"level": "brand", "cols": [("Category", "p.Category"), ("Brand", "p.Brand")], "label": "Brand"},
        {"level": "product", "cols": [("Category", "p.Category"), ("Brand", "p.Brand"),
                                      ("Product", "p.Product_Name")], "label": "Product"},
    ],
    "location": [
        {"level": "all", "cols": [], "label": None},
        {"level": "region", "cols": [("Region", "s.Region")], "label": "Region"},
        {"level": "city", "cols": [("Region", "s.Region"), ("City", "s.City")], "label": "City"},
        {"level": "store", "cols": [("Region", "s.Region"), ("City", "s.City"), ("Store", "s.Store_Name")],
         "label": "Store"},
    ],
}
# filterable attributes: name -> (dimension, SQL column, pandas column)
ATTRIBUTES = {
    "Year": ("time", "d.Year", "Year"), "Quarter": ("time", "d.Quarter_Label", "Quarter"),
    "Month": ("time", "d.Month_Label", "Month"), "Day": ("time", "d.Full_Date", "Day"),
    "Category": ("product", "p.Category", "Category"), "Brand": ("product", "p.Brand", "Brand"),
    "Product": ("product", "p.Product_Name", "Product"),
    "Region": ("location", "s.Region", "Region"), "City": ("location", "s.City", "City"),
    "Store": ("location", "s.Store_Name", "Store"),
}
MEASURES = {
    "total_sales": ("SUM(f.Total_Sales)", "Total_Sales", "sum", "Total Sales (PKR)"),
    "total_quantity": ("SUM(f.Quantity)", "Quantity", "sum", "Total Quantity"),
    "total_profit": ("SUM(f.Profit)", "Profit", "sum", "Total Profit (PKR)"),
    "total_cost": ("SUM(f.Total_Cost)", "Total_Cost", "sum", "Total Cost (PKR)"),
    "orders": ("COUNT(DISTINCT f.Invoice_No)", "Invoice_No", "nunique", "Number of Orders"),
}
BASE_FROM = """FROM Fact_Sales f
JOIN Dim_Date d    ON d.Date_ID = f.Date_ID
JOIN Dim_Product p ON p.Product_ID = f.Product_ID
JOIN Dim_Store s   ON s.Store_ID = f.Store_ID"""

# ----------------------------------------------------------------------------- pandas cube cache
_cube_cache: dict = {"run_id": None, "df": None}


def latest_run_id() -> int | None:
    r = fetch_one("SELECT MAX(Run_ID) AS r FROM etl_run_log WHERE Status='SUCCESS'")
    return r.get("r")


def cube_frame() -> pd.DataFrame:
    """Flattened star join loaded once per successful ETL run (the in-memory 'cube')."""
    rid = latest_run_id()
    if _cube_cache["df"] is None or _cube_cache["run_id"] != rid:
        df = fetch_df(f"""SELECT d.Year, d.Quarter_Label AS Quarter, d.Month_Label AS Month, d.Full_Date AS Day,
                   p.Category, p.Brand, p.Product_Name AS Product, s.Region, s.City, s.Store_Name AS Store,
                   f.Invoice_No, f.Quantity, f.Total_Sales, f.Total_Cost, f.Profit {BASE_FROM}""")
        for c in ("Total_Sales", "Total_Cost", "Profit"):
            df[c] = df[c].astype(float)
        df["Day"] = pd.to_datetime(df["Day"]).dt.strftime("%Y-%m-%d")
        df["Year"] = df["Year"].astype(int)
        _cube_cache.update(run_id=rid, df=df)
    return _cube_cache["df"]


def invalidate_cache():
    _cube_cache.update(run_id=None, df=None)


# ----------------------------------------------------------------------------- query model
@dataclass
class Axis:
    dimension: str
    level: str

    def spec(self) -> dict:
        levels = HIERARCHIES.get(self.dimension)
        if not levels:
            raise HTTPException(422, f"Unknown dimension '{self.dimension}'")
        for i, l in enumerate(levels):
            if l["level"] == self.level:
                return {**l, "index": i}
        raise HTTPException(422, f"Unknown level '{self.level}' for {self.dimension}")


def _norm_filters(filters: dict | None) -> dict[str, list]:
    out: dict[str, list] = {}
    for k, v in (filters or {}).items():
        if k not in ATTRIBUTES:
            raise HTTPException(422, f"Unknown filter attribute '{k}'. Allowed: {sorted(ATTRIBUTES)}")
        vals = v if isinstance(v, list) else [v]
        vals = [x for x in vals if x not in (None, "", "All")]
        if vals:
            if k == "Year":
                try:
                    vals = [int(x) for x in vals]
                except (TypeError, ValueError):
                    raise HTTPException(422, "Year filter must be numeric") from None
            out[k] = vals
    return out


# ---- aggregate-aware routing (optimisation) -------------------------------------
# Queries whose every attribute exists in the pre-aggregated summary table and whose
# measures are fully additive are answered from Agg_Sales_Monthly (~13x fewer rows)
# instead of joining Fact_Sales to three dimensions. COUNT(DISTINCT) orders is NOT
# additive across cells, so it always goes to the base fact table.
AGG_COLS = {"d.Year": "a.Year", "d.Quarter_Label": "a.Quarter_Label", "d.Month_Label": "a.Month_Label",
            "p.Category": "a.Category", "s.City": "a.City", "s.Region": "a.Region"}
AGG_MEASURES = {"total_sales": "SUM(a.Revenue)", "total_quantity": "SUM(a.Units)", "total_profit": "SUM(a.Profit)",
                "total_cost": "SUM(a.Cost)"}
AGG_FROM = "FROM Agg_Sales_Monthly a"


def can_use_aggregate(axes: list[Axis], measures: list[str], filters: dict[str, list]) -> bool:
    cols = [c for ax in axes for _, c in ax.spec()["cols"]] + [ATTRIBUTES[k][1] for k in filters]
    return all(c in AGG_COLS for c in cols) and all(m in AGG_MEASURES for m in measures)


def build_sql(axes: list[Axis], measures: list[str], filters: dict[str, list],
              use_agg: bool = False) -> tuple[str, dict, list[str]]:
    sel, grp, out_cols, seen = [], [], [], set()
    col_of = (lambda c: AGG_COLS[c]) if use_agg else (lambda c: c)
    for ax in axes:
        for alias, col in ax.spec()["cols"]:
            if alias in seen:
                continue
            seen.add(alias)
            sel.append(f"{col_of(col)} AS {alias}")
            grp.append(col_of(col))
            out_cols.append(alias)
    for m in measures:
        if m not in MEASURES:
            raise HTTPException(422, f"Unknown measure '{m}'")
        sel.append(f"{AGG_MEASURES[m] if use_agg else MEASURES[m][0]} AS {m}")
    where, params = [], {}
    for k, vals in filters.items():
        col = col_of(ATTRIBUTES[k][1])
        names = []
        for i, v in enumerate(vals):
            pn = f"{k.lower()}_{i}"
            params[pn] = v
            names.append(f":{pn}")
        where.append(f"{col} = {names[0]}" if len(names) == 1 else f"{col} IN ({', '.join(names)})")
    sql = "SELECT " + ",\n       ".join(sel) + "\n" + (AGG_FROM if use_agg else BASE_FROM)
    if where:
        sql += "\nWHERE " + "\n  AND ".join(where)
    if grp:
        sql += "\nGROUP BY " + ", ".join(grp) + "\nORDER BY " + ", ".join(grp)
    return sql + ";", params, out_cols


def render_sql(sql: str, params: dict) -> str:
    out = sql
    for k in sorted(params, key=len, reverse=True):
        v = params[k]
        out = out.replace(f":{k}", str(v) if isinstance(v, (int, float)) else "'" + str(v).replace("'", "''") + "'")
    return out


def pandas_aggregate(axes: list[Axis], measures: list[str], filters: dict[str, list]) -> tuple[pd.DataFrame, str]:
    df = cube_frame()
    code = ["cube = df  # flattened Fact_Sales ⋈ Dim_Date ⋈ Dim_Product ⋈ Dim_Store"]
    mask = pd.Series(True, index=df.index)
    for k, vals in filters.items():
        pc = ATTRIBUTES[k][2]
        mask &= df[pc].isin(vals)
        code.append(f"cube = cube[cube['{pc}'].isin({vals!r})]")
    sub = df[mask]
    keys = []
    for ax in axes:
        for alias, _ in ax.spec()["cols"]:
            if alias not in keys:
                keys.append(alias)
    agg = {m: (MEASURES[m][1], MEASURES[m][2]) for m in measures}
    if keys:
        res = sub.groupby(keys, sort=True).agg(**agg).reset_index()
        code.append(f"result = cube.groupby({keys!r}).agg(" +
                    ", ".join(f"{m}=('{c}', '{f}')" for m, (c, f) in agg.items()) + ").reset_index()")
    else:
        res = pd.DataFrame([{m: (sub[c].sum() if f == "sum" else sub[c].nunique()) for m, (c, f) in agg.items()}])
        code.append("result = cube.agg(" + ", ".join(f"{m}=('{c}', '{f}')" for m, (c, f) in agg.items()) + ")")
    return res, "\n".join(code)


def _jsonable(records: list[dict]) -> list[dict]:
    out = []
    for r in records:
        o = {}
        for k, v in r.items():
            if hasattr(v, "item"):
                v = v.item()
            if isinstance(v, float):
                v = round(v, 2)
            o[k] = v
        out.append(o)
    return out


def execute(axes: list[Axis], measures: list[str], filters: dict | None, allow_agg: bool = True) -> dict:
    f = _norm_filters(filters)
    use_agg = allow_agg and can_use_aggregate(axes, measures, f)
    sql, params, out_cols = build_sql(axes, measures, f, use_agg)
    t0 = time.perf_counter()
    try:
        rows = fetch_all(sql, params)
    except Exception:  # noqa: BLE001 — summary table missing (old warehouse): fall back to the base fact
        if not use_agg:
            raise
        use_agg = False
        sql, params, out_cols = build_sql(axes, measures, f, False)
        rows = fetch_all(sql, params)
    sql_ms = round((time.perf_counter() - t0) * 1000, 1)
    t1 = time.perf_counter()
    pdf, pcode = pandas_aggregate(axes, measures, f)
    pd_ms = round((time.perf_counter() - t1) * 1000, 1)
    m0 = measures[0]
    sql_total = round(sum(float(r[m0] or 0) for r in rows), 2)
    pd_total = round(float(pdf[m0].sum()) if len(pdf) else 0.0, 2)
    for r in rows:
        for k in out_cols:
            if k == "Year" and r.get(k) is not None:
                r[k] = int(r[k])
    return {
        "sql": render_sql(sql, params), "pandas_code": pcode, "columns": out_cols + measures, "rows": _jsonable(rows),
        "row_count": len(rows),
        "check": {"measure": m0, "rolap_total": sql_total, "pandas_total": pd_total,
                  "rolap_cells": len(rows), "pandas_cells": int(len(pdf)),
                  "match": abs(sql_total - pd_total) < 0.01 and len(rows) == len(pdf),
                  "rolap_ms": sql_ms, "pandas_ms": pd_ms},
        "filters": f,
        "source": "Agg_Sales_Monthly (pre-aggregated summary table)" if use_agg else "Fact_Sales star join",
    }


def to_matrix(rows: list[dict], row_key: str, col_key: str, measure: str) -> dict:
    rlabels = sorted({str(r[row_key]) for r in rows})
    clabels = sorted({str(r[col_key]) for r in rows})
    idx = {(str(r[row_key]), str(r[col_key])): r[measure] for r in rows}
    values = [[round(float(idx.get((a, b), 0) or 0), 2) for b in clabels] for a in rlabels]
    return {"row_dim": row_key, "col_dim": col_key, "row_labels": rlabels, "col_labels": clabels,
            "values": values, "row_totals": [round(sum(v), 2) for v in values],
            "col_totals": [round(sum(values[i][j] for i in range(len(rlabels))), 2) for j in range(len(clabels))]}


def label_of(axis: Axis) -> str | None:
    return axis.spec()["label"]


# ----------------------------------------------------------------------------- 3-D cube for visualisation
def cube_cells(measure: str, time_level: str, product_level: str, location_level: str, filters: dict | None) -> dict:
    axes = [Axis("time", time_level), Axis("product", product_level), Axis("location", location_level)]
    res = execute(axes, [measure], filters)
    tl, pl, ll = (label_of(a) for a in axes)
    cells = [{"time": str(r[tl]), "product": str(r[pl]), "location": str(r[ll]), "value": r[measure]}
             for r in res["rows"]]
    return {"measure": measure, "measure_label": MEASURES[measure][3],
            "axes": {"time": sorted({c["time"] for c in cells}), "product": sorted({c["product"] for c in cells}),
                     "location": sorted({c["location"] for c in cells})},
            "levels": {"time": time_level, "product": product_level, "location": location_level},
            "cells": cells, "sql": res["sql"], "check": res["check"]}


# ----------------------------------------------------------------------------- the five operations
EXPLAIN = {
    "rollup": "Roll-up climbs a dimension hierarchy (e.g. Day → Month → Quarter → Year). Detailed rows are "
              "re-aggregated from the base facts into fewer, more summarised rows. Totals stay the same; detail is lost.",
    "drilldown": "Drill-down is the reverse of roll-up: it descends the hierarchy (Year → Quarter → Month → Day) to "
                 "reveal the detail hidden inside a summary value. Optionally it stays inside one parent "
                 "(e.g. only the quarters of 2026).",
    "slice": "Slice fixes ONE dimension to a single value (e.g. Year = 2026). The 3-D cube becomes a 2-D plane of the "
             "remaining two dimensions.",
    "dice": "Dice applies conditions on TWO OR MORE dimensions (e.g. Category = Laptops AND City = Lahore AND "
            "Year = 2026), cutting a smaller sub-cube out of the full cube.",
    "pivot": "Pivot (rotate) swaps the axes of the view — rows become columns and columns become rows. The numbers do "
             "not change; only the perspective does (Product × City → City × Product).",
}


def _neighbour(dimension: str, level: str, step: int) -> str:
    levels = [l["level"] for l in HIERARCHIES[dimension]]
    if level not in levels:
        raise HTTPException(422, f"Unknown level '{level}' for {dimension}")
    i = levels.index(level) + step
    if i < 0:
        raise HTTPException(422, f"'{level}' is already the top of the {dimension} hierarchy")
    if i >= len(levels):
        raise HTTPException(422, f"'{level}' is already the most detailed level of {dimension}")
    return levels[i]


def operation(op: str, p: dict) -> dict:
    measure = p.get("measure", "total_sales")
    if measure not in MEASURES:
        raise HTTPException(422, f"Unknown measure '{measure}'")
    measures = [measure] + [m for m in ("total_quantity", "total_profit") if m != measure]
    base_filters = dict(p.get("filters") or {})

    if op in ("rollup", "drilldown"):
        dim = p.get("dimension", "time")
        if dim not in HIERARCHIES:
            raise HTTPException(422, f"Unknown dimension '{dim}'")
        frm = p.get("from_level") or ("day" if op == "rollup" and dim == "time" else
                                       "month" if op == "rollup" else "year" if dim == "time" else
                                       HIERARCHIES[dim][1]["level"])
        to = p.get("to_level") or _neighbour(dim, frm, -1 if op == "rollup" else 1)
        levels = [l["level"] for l in HIERARCHIES[dim]]
        if op == "rollup" and levels.index(to) >= levels.index(frm):
            raise HTTPException(422, "Roll-up target must be a coarser (higher) level than the source level")
        if op == "drilldown" and levels.index(to) <= levels.index(frm):
            raise HTTPException(422, "Drill-down target must be a finer (lower) level than the source level")
        before = execute([Axis(dim, frm)], measures, base_filters)
        after = execute([Axis(dim, to)], measures, base_filters)
        return {"operation": op, "explanation": EXPLAIN[op],
                "description": f"{dim.title()}: {frm} → {to}" + (f" within {base_filters}" if base_filters else ""),
                "before": {"level": frm, "row_count": before["row_count"], "rows": before["rows"][:400],
                           "sql": before["sql"]},
                "result": after, "view": {"type": "series", "x": label_of(Axis(dim, to)) or "All", "y": measure},
                "next": {"rollup": _safe(dim, to, -1), "drilldown": _safe(dim, to, 1)}}

    if op == "slice":
        attr = p.get("attribute", "Year")
        value = p.get("value", 2026)
        if attr not in ATTRIBUTES:
            raise HTTPException(422, f"Unknown attribute '{attr}'")
        sliced_dim = ATTRIBUTES[attr][0]
        rest = [d for d in ("time", "product", "location") if d != sliced_dim]
        default_lv = {"time": "year", "product": "category", "location": "city"}
        axes = [Axis(d, p.get(f"{d}_level", default_lv[d])) for d in rest]
        res = execute(axes, measures, {**base_filters, attr: value})
        matrix = to_matrix(res["rows"], label_of(axes[0]), label_of(axes[1]), measure)
        return {"operation": op, "explanation": EXPLAIN[op],
                "description": f"Slice on {attr} = {value}: remaining plane {rest[0]} × {rest[1]}",
                "result": res, "matrix": matrix, "view": {"type": "heatmap"}}

    if op == "dice":
        dice = {k: v for k, v in (p.get("conditions") or {"Category": ["Laptops"], "City": ["Lahore"], "Year": [2026]}).items()}
        dims = {ATTRIBUTES[k][0] for k in dice if k in ATTRIBUTES}
        if len(dice) < 2:
            raise HTTPException(422, "Dice needs conditions on at least two attributes")
        if len(dims) < 2:
            raise HTTPException(422, "Dice conditions must cover at least two different dimensions")
        rows_axis = Axis(*p.get("rows", ("time", "month")))
        cols_axis = Axis(*p.get("cols", ("product", "brand")))
        res = execute([rows_axis, cols_axis], measures, {**base_filters, **dice})
        matrix = to_matrix(res["rows"], label_of(rows_axis), label_of(cols_axis), measure) if res["rows"] else None
        return {"operation": op, "explanation": EXPLAIN[op],
                "description": "Dice: " + " AND ".join(f"{k} ∈ {v}" for k, v in dice.items()),
                "result": res, "matrix": matrix, "view": {"type": "heatmap"},
                "empty_warning": None if res["rows"] else "No facts match all dice conditions."}

    if op == "pivot":
        rows_axis = Axis(*p.get("rows", ("product", "category")))
        cols_axis = Axis(*p.get("cols", ("location", "city")))
        if rows_axis.dimension == cols_axis.dimension:
            raise HTTPException(422, "Pivot needs two different dimensions")
        res = execute([rows_axis, cols_axis], measures, base_filters)
        rk, ck = label_of(rows_axis), label_of(cols_axis)
        original = to_matrix(res["rows"], rk, ck, measure)
        pivoted = to_matrix(res["rows"], ck, rk, measure)
        return {"operation": op, "explanation": EXPLAIN[op],
                "description": f"Pivot: {rk} × {ck} → {ck} × {rk}", "result": res,
                "matrix_before": original, "matrix": pivoted, "view": {"type": "heatmap"},
                "pandas_pivot_code": f"cube.pivot_table(index='{ck}', columns='{rk}', values='{MEASURES[measure][1]}', "
                                     f"aggfunc='{MEASURES[measure][2]}', fill_value=0)"}

    raise HTTPException(422, f"Unknown OLAP operation '{op}'. Use rollup, drilldown, slice, dice or pivot.")


def _safe(dim: str, level: str, step: int):
    try:
        return _neighbour(dim, level, step)
    except HTTPException:
        return None


def dimension_members() -> dict:
    df = cube_frame()
    return {"Year": sorted(df["Year"].unique().tolist()), "Quarter": sorted(df["Quarter"].unique().tolist()),
            "Category": sorted(df["Category"].unique().tolist()), "Brand": sorted(df["Brand"].unique().tolist()),
            "Region": sorted(df["Region"].unique().tolist()), "City": sorted(df["City"].unique().tolist()),
            "Store": sorted(df["Store"].unique().tolist())}
