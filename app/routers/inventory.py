"""Inventory Control Center endpoints (all values from Fact_Inventory_Snapshot)."""
from __future__ import annotations

from typing import Literal, Optional

from ..cache import cached
from fastapi import APIRouter, Depends, Query

from ..db import fetch_all, fetch_one
from ..filters import Filters, get_filters
from .dashboard import INV_FROM, inventory_scope

router = APIRouter(prefix="/inventory", tags=["Inventory Control"])

STATUS = """CASE WHEN i.Closing_Qty = 0 THEN 'Out of Stock' WHEN i.Closing_Qty <= i.Reorder_Level THEN 'Low Stock'
              WHEN i.Closing_Qty > 4 * i.Reorder_Level THEN 'Overstock' ELSE 'Healthy' END"""


@router.get("/summary", summary="Stock position at the latest month-end snapshot")
@cached
def summary(f: Filters = Depends(get_filters)):
    w, p = inventory_scope(f)
    k = fetch_one(f"""SELECT MAX(i.Date_ID) AS snapshot_date_id, COUNT(*) AS store_sku_pairs,
        COUNT(DISTINCT i.Product_ID) AS products, SUM(i.Closing_Qty) AS units_on_hand,
        SUM(i.Stock_Value) AS inventory_value, SUM(i.Closing_Qty = 0) AS out_of_stock,
        SUM(i.Closing_Qty > 0 AND i.Closing_Qty <= i.Reorder_Level) AS low_stock,
        SUM(i.Closing_Qty > i.Reorder_Level AND i.Closing_Qty <= 4*i.Reorder_Level) AS healthy,
        SUM(i.Closing_Qty > 4*i.Reorder_Level) AS overstock {INV_FROM} {w}""", p)
    sid = k.get("snapshot_date_id")
    k["snapshot_date"] = f"{str(sid)[:4]}-{str(sid)[4:6]}-{str(sid)[6:]}" if sid else None
    k["open_purchase_orders"] = fetch_one("SELECT COUNT(DISTINCT PO_Number) AS n FROM Fact_Purchases WHERE PO_Status='Open'")["n"]
    return k


@router.get("/alerts", summary="Low-stock and out-of-stock items with reorder suggestion")
def alerts(status: Literal["all", "low", "out"] = "all", limit: int = Query(200, ge=1, le=1000),
           f: Filters = Depends(get_filters)):
    w, p = inventory_scope(f)
    cond = {"all": "i.Closing_Qty <= i.Reorder_Level", "low": "i.Closing_Qty > 0 AND i.Closing_Qty <= i.Reorder_Level",
            "out": "i.Closing_Qty = 0"}[status]
    return fetch_all(f"""SELECT p.Product_Code AS code, p.Product_Name AS product, p.Category AS category,
        s.Store_Code AS store_code, s.Store_Name AS store, s.City AS city, i.Closing_Qty AS on_hand,
        i.Reorder_Level AS reorder_level, GREATEST(2*i.Reorder_Level - i.Closing_Qty, 0) AS suggested_order_qty,
        p.Status AS product_status, {STATUS} AS status,
        COALESCE((SELECT SUM(fp.Quantity) FROM Fact_Purchases fp WHERE fp.Product_ID = i.Product_ID
                  AND fp.Store_ID = i.Store_ID AND fp.PO_Status = 'Open'), 0) AS on_order
        {INV_FROM} {w} AND {cond} ORDER BY i.Closing_Qty, p.Product_Name LIMIT {int(limit)}""", p)


@router.get("/by-category", summary="Inventory valuation by category")
@cached
def by_category(f: Filters = Depends(get_filters)):
    w, p = inventory_scope(f)
    return fetch_all(f"""SELECT p.Category AS name, SUM(i.Closing_Qty) AS units, SUM(i.Stock_Value) AS value,
        SUM(i.Closing_Qty <= i.Reorder_Level) AS at_risk {INV_FROM} {w} GROUP BY p.Category ORDER BY value DESC""", p)


@router.get("/by-store", summary="Inventory valuation by store")
@cached
def by_store(f: Filters = Depends(get_filters)):
    w, p = inventory_scope(f)
    return fetch_all(f"""SELECT s.Store_Name AS name, s.City AS city, SUM(i.Closing_Qty) AS units,
        SUM(i.Stock_Value) AS value, SUM(i.Closing_Qty = 0) AS out_of_stock,
        SUM(i.Closing_Qty > 0 AND i.Closing_Qty <= i.Reorder_Level) AS low_stock
        {INV_FROM} {w} GROUP BY s.Store_ID, s.Store_Name, s.City ORDER BY value DESC""", p)


@router.get("/movement", summary="Fast- and slow-moving products (last 90 days vs stock on hand)")
@cached
def movement(limit: int = Query(15, ge=1, le=100), f: Filters = Depends(get_filters)):
    w, p = inventory_scope(f)
    wn, pn = f.where(include_dates=False)
    p.update(pn)
    snap = fetch_one(f"SELECT MAX(i.Date_ID) AS d {INV_FROM} {w}", p)["d"]
    if not snap:
        return {"fast": [], "slow": [], "window_days": 90, "snapshot": None}
    p["snap"] = snap
    base = f"""SELECT p.Product_Code AS code, p.Product_Name AS product, p.Category AS category,
        SUM(i.Closing_Qty) AS on_hand, SUM(i.Stock_Value) AS stock_value,
        COALESCE(sx.units_90d, 0) AS units_sold_90d,
        ROUND(COALESCE(sx.units_90d,0) / 90, 3) AS daily_velocity,
        CASE WHEN COALESCE(sx.units_90d,0) = 0 THEN NULL
             ELSE ROUND(SUM(i.Closing_Qty) / (sx.units_90d / 90), 0) END AS days_of_cover,
        ROUND(COALESCE(sx.units_90d,0) / NULLIF(SUM(i.Closing_Qty),0), 2) AS turnover_90d
        {INV_FROM}
        LEFT JOIN (SELECT f.Product_ID, SUM(f.Quantity) AS units_90d
                   FROM Fact_Sales f JOIN Dim_Date d ON d.Date_ID = f.Date_ID
                   JOIN Dim_Product p ON p.Product_ID = f.Product_ID JOIN Dim_Store s ON s.Store_ID = f.Store_ID
                   {wn} AND d.Full_Date > DATE_SUB(STR_TO_DATE(:snap, '%Y%m%d'), INTERVAL 90 DAY)
                     AND d.Full_Date <= STR_TO_DATE(:snap, '%Y%m%d')
                   GROUP BY f.Product_ID) sx ON sx.Product_ID = i.Product_ID
        {w} GROUP BY p.Product_ID, p.Product_Code, p.Product_Name, p.Category, sx.units_90d"""
    fast = fetch_all(f"{base} ORDER BY units_sold_90d DESC LIMIT {int(limit)}", p)
    slow = fetch_all(f"{base} HAVING on_hand > 0 ORDER BY units_sold_90d ASC, stock_value DESC LIMIT {int(limit)}", p)
    return {"fast": fast, "slow": slow, "window_days": 90, "snapshot": snap}


@router.get("/trend", summary="Monthly stock movement: opening, received, sold, closing")
@cached
def trend(f: Filters = Depends(get_filters)):
    w, p = f.where(include_dates=False)
    if f.start_date:
        w += " AND i.Date_ID >= :ts"; p["ts"] = int(f.start_date.strftime("%Y%m%d"))
    if f.end_date:
        w += " AND i.Date_ID <= :te"; p["te"] = int(f.end_date.strftime("%Y%m%d"))
    return fetch_all(f"""SELECT d.Month_Label AS period, SUM(i.Opening_Qty) AS opening, SUM(i.Received_Qty) AS received,
        SUM(i.Sold_Qty) AS sold, SUM(i.Closing_Qty) AS closing, SUM(i.Stock_Value) AS value,
        SUM(i.Closing_Qty <= i.Reorder_Level) AS at_risk
        {INV_FROM} JOIN Dim_Date d ON d.Date_ID = i.Date_ID {w} GROUP BY d.Month_Label ORDER BY d.Month_Label""", p)


@router.get("/list", summary="Current stock list (filterable by status)")
def stock_list(status: Literal["all", "Healthy", "Low Stock", "Out of Stock", "Overstock"] = "all",
               search: Optional[str] = Query(None, max_length=80), page: int = Query(1, ge=1),
               page_size: int = Query(25, ge=5, le=200), f: Filters = Depends(get_filters)):
    w, p = inventory_scope(f)
    if status != "all":
        w += f" AND {STATUS} = :st"; p["st"] = status
    if search:
        w += " AND (p.Product_Name LIKE :q OR p.Product_Code LIKE :q)"; p["q"] = f"%{search}%"
    total = fetch_one(f"SELECT COUNT(*) AS n {INV_FROM} {w}", p)["n"]
    rows = fetch_all(f"""SELECT p.Product_Code AS code, p.Product_Name AS product, p.Category AS category,
        s.Store_Name AS store, s.City AS city, i.Opening_Qty AS opening, i.Received_Qty AS received,
        i.Sold_Qty AS sold, i.Closing_Qty AS on_hand, i.Reorder_Level AS reorder_level, i.Unit_Cost AS unit_cost,
        i.Stock_Value AS value, {STATUS} AS status {INV_FROM} {w}
        ORDER BY i.Stock_Value DESC LIMIT {int(page_size)} OFFSET {int((page - 1) * page_size)}""", p)
    return {"page": page, "page_size": page_size, "total": total, "pages": (total + page_size - 1) // page_size,
            "rows": rows}
