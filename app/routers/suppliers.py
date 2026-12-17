"""Supplier & Purchasing Analytics endpoints (Fact_Purchases)."""
from __future__ import annotations

from typing import Optional

from ..cache import cached
from fastapi import APIRouter, Depends, HTTPException, Query

from ..db import fetch_all, fetch_one
from ..filters import Filters, get_filters

router = APIRouter(prefix="/suppliers", tags=["Supplier & Purchasing"])

PUR_FROM = """FROM Fact_Purchases fp
JOIN Dim_Date d      ON d.Date_ID = fp.Order_Date_ID
JOIN Dim_Product p   ON p.Product_ID = fp.Product_ID
JOIN Dim_Store s     ON s.Store_ID = fp.Store_ID
JOIN Dim_Supplier su ON su.Supplier_ID = fp.Supplier_ID"""


@router.get("/summary", summary="Supplier performance scorecard")
@cached
def summary(f: Filters = Depends(get_filters)):
    w, p = f.where()
    rows = fetch_all(f"""SELECT su.Supplier_Code AS code, su.Supplier_Name AS name, su.Country AS country,
        su.City AS city, su.Lead_Time_Days AS promised_lead_days, su.Payment_Terms AS terms,
        COUNT(DISTINCT fp.PO_Number) AS purchase_orders, COUNT(*) AS po_lines, SUM(fp.Quantity) AS units,
        SUM(fp.Total_Cost) AS spend, COUNT(DISTINCT fp.Product_ID) AS products_supplied,
        ROUND(AVG(fp.Lead_Time_Days),1) AS avg_actual_lead_days,
        ROUND(100*SUM(fp.Lead_Time_Days <= su.Lead_Time_Days)/NULLIF(SUM(fp.Lead_Time_Days IS NOT NULL),0),1) AS on_time_pct,
        SUM(fp.PO_Status = 'Open') AS open_lines
        {PUR_FROM} {w} GROUP BY su.Supplier_ID, su.Supplier_Code, su.Supplier_Name, su.Country, su.City,
                         su.Lead_Time_Days, su.Payment_Terms ORDER BY spend DESC""", p)
    total = sum(r["spend"] or 0 for r in rows)
    for r in rows:
        r["share_pct"] = round(100 * r["spend"] / total, 2) if total else 0
    kpi = fetch_one(f"""SELECT COUNT(DISTINCT fp.PO_Number) AS purchase_orders, SUM(fp.Quantity) AS units,
        SUM(fp.Total_Cost) AS spend, COUNT(DISTINCT fp.Supplier_ID) AS active_suppliers,
        ROUND(AVG(fp.Lead_Time_Days),1) AS avg_lead_days {PUR_FROM} {w}""", p)
    return {"kpis": kpi, "suppliers": rows}


@router.get("/monthly", summary="Monthly purchasing spend and units")
@cached
def monthly(supplier: Optional[str] = None, f: Filters = Depends(get_filters)):
    w, p = f.where()
    if supplier:
        w += " AND su.Supplier_Code = :sc"; p["sc"] = supplier
    return fetch_all(f"""SELECT d.Month_Label AS period, SUM(fp.Total_Cost) AS spend, SUM(fp.Quantity) AS units,
        COUNT(DISTINCT fp.PO_Number) AS purchase_orders {PUR_FROM} {w} GROUP BY d.Month_Label ORDER BY d.Month_Label""", p)


@router.get("/procurement", summary="Procurement by category vs units sold")
@cached
def procurement(f: Filters = Depends(get_filters)):
    w, p = f.where()
    bought = fetch_all(f"""SELECT p.Category AS name, SUM(fp.Quantity) AS units_purchased, SUM(fp.Total_Cost) AS spend,
        ROUND(SUM(fp.Total_Cost)/SUM(fp.Quantity),0) AS avg_unit_cost {PUR_FROM} {w} GROUP BY p.Category""", p)
    sold = {r["name"]: r for r in fetch_all(f"""SELECT p.Category AS name, SUM(f.Quantity) AS units_sold
        FROM Fact_Sales f JOIN Dim_Date d ON d.Date_ID = f.Date_ID JOIN Dim_Product p ON p.Product_ID = f.Product_ID
        JOIN Dim_Store s ON s.Store_ID = f.Store_ID {w} GROUP BY p.Category""", p)}
    for b in bought:
        b["units_sold"] = sold.get(b["name"], {}).get("units_sold", 0)
    bought.sort(key=lambda r: -(r["spend"] or 0))
    supplier_cat = fetch_all(f"""SELECT su.Supplier_Name AS supplier, p.Category AS category, SUM(fp.Total_Cost) AS spend
        {PUR_FROM} {w} GROUP BY su.Supplier_Name, p.Category""", p)
    return {"by_category": bought, "supplier_category": supplier_cat}


@router.get("/history", summary="Purchase order history (paginated)")
def history(page: int = Query(1, ge=1), page_size: int = Query(25, ge=5, le=200), supplier: Optional[str] = None,
            search: Optional[str] = Query(None, max_length=80), f: Filters = Depends(get_filters)):
    w, p = f.where()
    if supplier:
        w += " AND su.Supplier_Code = :sc"; p["sc"] = supplier
    if search:
        w += " AND (fp.PO_Number LIKE :q OR p.Product_Name LIKE :q)"; p["q"] = f"%{search}%"
    total = fetch_one(f"SELECT COUNT(*) AS n {PUR_FROM} {w}", p)["n"]
    rows = fetch_all(f"""SELECT fp.PO_Number AS po, fp.PO_Line AS line, d.Full_Date AS order_date,
        rd.Full_Date AS received_date, su.Supplier_Name AS supplier, p.Product_Name AS product, p.Category AS category,
        s.Store_Name AS store, fp.Quantity AS quantity, fp.Unit_Cost AS unit_cost, fp.Total_Cost AS total_cost,
        fp.Lead_Time_Days AS lead_days, fp.PO_Status AS status
        {PUR_FROM} LEFT JOIN Dim_Date rd ON rd.Date_ID = fp.Received_Date_ID {w}
        ORDER BY d.Full_Date DESC, fp.PO_Number DESC, fp.PO_Line
        LIMIT {int(page_size)} OFFSET {int((page - 1) * page_size)}""", p)
    return {"page": page, "page_size": page_size, "total": total, "pages": (total + page_size - 1) // page_size,
            "rows": rows}


@router.get("/{code}", summary="Supplier profile")
def detail(code: str):
    s = fetch_one("SELECT * FROM Dim_Supplier WHERE Supplier_Code = :c", {"c": code})
    if not s:
        raise HTTPException(404, "Supplier not found")
    products = fetch_all(f"""SELECT p.Product_Name AS product, p.Category AS category, SUM(fp.Quantity) AS units,
        SUM(fp.Total_Cost) AS spend {PUR_FROM} WHERE su.Supplier_Code = :c
        GROUP BY p.Product_ID, p.Product_Name, p.Category ORDER BY spend DESC LIMIT 20""", {"c": code})
    return {"supplier": s, "top_products": products}
