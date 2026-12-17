"""Executive Command Center endpoints."""
from __future__ import annotations

from ..cache import cached
from fastapi import APIRouter, Depends

from ..db import fetch_all, fetch_one
from ..filters import SALES_FROM, Filters, get_filters

router = APIRouter(prefix="/dashboard", tags=["Executive Dashboard"])

KPI_SQL = """SELECT COALESCE(SUM(f.Total_Sales),0) AS revenue, COALESCE(SUM(f.Profit),0) AS profit,
       COALESCE(SUM(f.Total_Cost),0) AS cost, COUNT(DISTINCT f.Invoice_No) AS orders,
       COUNT(DISTINCT f.Customer_ID) AS customers, COALESCE(SUM(f.Quantity),0) AS units
{frm} {where}"""


def inventory_scope(f: Filters) -> tuple[str, dict]:
    """WHERE for the latest snapshot on/before the end date + non-date filters."""
    w, params = f.where(include_dates=False)
    snap = "(SELECT MAX(Date_ID) FROM Fact_Inventory_Snapshot" + (" WHERE Date_ID <= :snap_end)" if f.end_date else ")")
    if f.end_date:
        params["snap_end"] = int(f.end_date.strftime("%Y%m%d"))
    return f"{w} AND i.Date_ID = {snap}", params


INV_FROM = """FROM Fact_Inventory_Snapshot i
JOIN Dim_Product p ON p.Product_ID = i.Product_ID
JOIN Dim_Store s   ON s.Store_ID = i.Store_ID"""


def kpis_for(f: Filters) -> dict:
    w, params = f.where()
    k = fetch_one(KPI_SQL.format(frm=SALES_FROM, where=w), params)
    iw, ip = inventory_scope(f)
    inv = fetch_one(f"SELECT COALESCE(SUM(i.Stock_Value),0) AS inventory_value, COALESCE(SUM(i.Closing_Qty),0) AS "
                    f"stock_units, MAX(i.Date_ID) AS snapshot {INV_FROM} {iw}", ip)
    rev = float(k["revenue"] or 0)
    k.update({
        "margin_pct": round(100 * float(k["profit"]) / rev, 2) if rev else 0.0,
        "aov": round(rev / k["orders"], 2) if k["orders"] else 0.0,
        "inventory_value": float(inv.get("inventory_value") or 0), "stock_units": int(inv.get("stock_units") or 0),
        "inventory_snapshot": inv.get("snapshot"),
        "total_customers_dim": fetch_one("SELECT COUNT(*) AS n FROM Dim_Customer")["n"],
    })
    return k


@router.get("/kpis", summary="Headline KPIs with previous-period comparison")
@cached
def kpis(f: Filters = Depends(get_filters)):
    cur = kpis_for(f)
    prev_f = f.previous_period()
    prev = kpis_for(prev_f) if prev_f else None
    deltas = {}
    if prev:
        for key in ("revenue", "profit", "orders", "customers", "units", "margin_pct", "aov", "inventory_value"):
            a, b = float(cur[key] or 0), float(prev[key] or 0)
            deltas[key] = None if b == 0 else round(100 * (a - b) / abs(b), 2)
    return {"current": cur, "previous": prev, "deltas": deltas, "filters": f.describe(),
            "previous_period": prev_f.describe() if prev_f else None}


@router.get("/charts", summary="All chart datasets for the executive dashboard")
@cached
def charts(f: Filters = Depends(get_filters)):
    w, params = f.where()
    monthly = fetch_all(f"""SELECT d.Month_Label AS period, SUM(f.Total_Sales) AS revenue, SUM(f.Profit) AS profit,
        SUM(f.Total_Cost) AS cost, COUNT(DISTINCT f.Invoice_No) AS orders, SUM(f.Quantity) AS units
        {SALES_FROM} {w} GROUP BY d.Month_Label ORDER BY d.Month_Label""", params)
    by_label = {m["period"]: m for m in monthly}
    for i, m in enumerate(monthly):
        prev = monthly[i - 1]["revenue"] if i else None
        m["mom_growth_pct"] = round(100 * (m["revenue"] - prev) / prev, 2) if prev else None
        y, mo = m["period"].split("-")
        ly = by_label.get(f"{int(y) - 1}-{mo}")
        m["yoy_growth_pct"] = round(100 * (m["revenue"] - ly["revenue"]) / ly["revenue"], 2) if ly else None
    top_products = fetch_all(f"""SELECT p.Product_Name AS name, p.Category AS category, SUM(f.Quantity) AS units,
        SUM(f.Total_Sales) AS revenue, SUM(f.Profit) AS profit {SALES_FROM} {w}
        GROUP BY p.Product_ID, p.Product_Name, p.Category ORDER BY revenue DESC LIMIT 10""", params)
    categories = fetch_all(f"""SELECT p.Category AS name, SUM(f.Total_Sales) AS revenue, SUM(f.Profit) AS profit,
        SUM(f.Quantity) AS units, ROUND(100*SUM(f.Profit)/NULLIF(SUM(f.Total_Sales),0),2) AS margin_pct
        {SALES_FROM} {w} GROUP BY p.Category ORDER BY revenue DESC""", params)
    cities = fetch_all(f"""SELECT s.City AS name, s.Region AS region, SUM(f.Total_Sales) AS revenue,
        SUM(f.Profit) AS profit, COUNT(DISTINCT f.Invoice_No) AS orders
        {SALES_FROM} {w} GROUP BY s.City, s.Region ORDER BY revenue DESC""", params)
    # customer growth: month of each customer's FIRST purchase (within the non-date filter scope)
    wn, pn = f.where(include_dates=False)
    growth = fetch_all(f"""SELECT fp.first_month AS period, COUNT(*) AS new_customers FROM (
            SELECT f.Customer_ID, MIN(d.Month_Label) AS first_month {SALES_FROM} {wn} GROUP BY f.Customer_ID) fp
        GROUP BY fp.first_month ORDER BY fp.first_month""", pn)
    cum = 0
    for g in growth:
        cum += g["new_customers"]
        g["cumulative_customers"] = cum
    if f.start_date or f.end_date:
        lo = f.start_date.strftime("%Y-%m") if f.start_date else "0000-00"
        hi = f.end_date.strftime("%Y-%m") if f.end_date else "9999-99"
        growth = [g for g in growth if lo <= g["period"] <= hi]
    iw, ip = inventory_scope(f)
    health = fetch_all(f"""SELECT CASE WHEN i.Closing_Qty = 0 THEN 'Out of Stock'
              WHEN i.Closing_Qty <= i.Reorder_Level THEN 'Low Stock'
              WHEN i.Closing_Qty > 4 * i.Reorder_Level THEN 'Overstock' ELSE 'Healthy' END AS stock_status,
            COUNT(*) AS items, SUM(i.Stock_Value) AS value {INV_FROM} {iw} GROUP BY stock_status""", ip)
    for h in health:
        h["status"] = h.pop("stock_status")
    order = ["Healthy", "Low Stock", "Out of Stock", "Overstock"]
    health.sort(key=lambda r: order.index(r["status"]))
    return {"monthly": monthly, "top_products": top_products, "categories": categories, "cities": cities,
            "customer_growth": growth, "inventory_health": health}
