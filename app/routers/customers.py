"""Customer Intelligence endpoints."""
from __future__ import annotations

from typing import Literal, Optional

from ..cache import cached
from fastapi import APIRouter, Depends, HTTPException, Query

from ..db import fetch_all, fetch_one
from ..filters import SALES_FROM, Filters, get_filters

router = APIRouter(prefix="/customers", tags=["Customer Intelligence"])


def _per_customer(f: Filters) -> tuple[str, dict]:
    w, p = f.where()
    return (f"""SELECT f.Customer_ID, COUNT(DISTINCT f.Invoice_No) AS orders, SUM(f.Total_Sales) AS revenue,
        SUM(f.Profit) AS profit, SUM(f.Quantity) AS units, MIN(d.Full_Date) AS first_purchase,
        MAX(d.Full_Date) AS last_purchase {SALES_FROM} {w} GROUP BY f.Customer_ID""", p)


@router.get("/summary", summary="Customer KPIs: active, repeat rate, average CLV")
@cached
def summary(f: Filters = Depends(get_filters)):
    sub, p = _per_customer(f)
    k = fetch_one(f"""SELECT COUNT(*) AS active_customers, SUM(pc.orders > 1) AS repeat_customers,
        SUM(pc.orders = 1) AS one_time_customers, AVG(pc.revenue) AS avg_clv, AVG(pc.orders) AS avg_orders,
        SUM(pc.revenue) AS revenue, AVG(pc.profit) AS avg_profit_per_customer FROM ({sub}) pc""", p)
    k["total_customers"] = fetch_one("SELECT COUNT(*) AS n FROM Dim_Customer")["n"]
    k["repeat_rate_pct"] = round(100 * (k["repeat_customers"] or 0) / k["active_customers"], 2) if k["active_customers"] else 0
    gap = fetch_one(f"""SELECT AVG(DATEDIFF(pc.last_purchase, pc.first_purchase) / (pc.orders - 1)) AS days
        FROM ({sub}) pc WHERE pc.orders > 1""", p)
    k["avg_days_between_orders"] = round(float(gap["days"]), 1) if gap.get("days") is not None else None
    return k


@router.get("/top", summary="Top customers by revenue")
def top(limit: int = Query(10, ge=1, le=100), f: Filters = Depends(get_filters)):
    sub, p = _per_customer(f)
    return fetch_all(f"""SELECT c.Customer_Code AS code, c.Customer_Name AS name, c.City AS city,
        c.Customer_Type AS type, pc.orders, pc.units, pc.revenue, pc.profit, pc.last_purchase
        FROM ({sub}) pc JOIN Dim_Customer c ON c.Customer_ID = pc.Customer_ID
        ORDER BY pc.revenue DESC LIMIT {int(limit)}""", p)


@router.get("/by-city", summary="Customer distribution by home city")
@cached
def by_city(f: Filters = Depends(get_filters)):
    sub, p = _per_customer(f)
    return fetch_all(f"""SELECT c.City AS name, c.Region AS region, COUNT(*) AS customers,
        SUM(pc.revenue) AS revenue, ROUND(AVG(pc.revenue),0) AS avg_clv
        FROM ({sub}) pc JOIN Dim_Customer c ON c.Customer_ID = pc.Customer_ID
        GROUP BY c.City, c.Region ORDER BY customers DESC""", p)


@router.get("/repeat", summary="Order-frequency distribution (repeat customer analysis)")
@cached
def repeat(f: Filters = Depends(get_filters)):
    sub, p = _per_customer(f)
    rows = fetch_all(f"""SELECT CASE WHEN pc.orders = 1 THEN '1 order' WHEN pc.orders = 2 THEN '2 orders'
            WHEN pc.orders = 3 THEN '3 orders' WHEN pc.orders <= 5 THEN '4-5 orders'
            WHEN pc.orders <= 10 THEN '6-10 orders' ELSE '11+ orders' END AS bucket,
            MIN(pc.orders) AS sort_key, COUNT(*) AS customers, SUM(pc.revenue) AS revenue
        FROM ({sub}) pc GROUP BY bucket ORDER BY sort_key""", p)
    return rows


@router.get("/clv", summary="Customer Lifetime Value distribution (historical CLV)")
@cached
def clv(f: Filters = Depends(get_filters)):
    sub, p = _per_customer(f)
    rows = fetch_all(f"""SELECT CASE WHEN pc.revenue < 100000 THEN '< 100K'
            WHEN pc.revenue < 250000 THEN '100K-250K' WHEN pc.revenue < 500000 THEN '250K-500K'
            WHEN pc.revenue < 1000000 THEN '500K-1M' WHEN pc.revenue < 2500000 THEN '1M-2.5M' ELSE '2.5M+' END AS bucket,
            MIN(pc.revenue) AS sort_key, COUNT(*) AS customers, SUM(pc.revenue) AS revenue, SUM(pc.profit) AS profit
        FROM ({sub}) pc GROUP BY bucket ORDER BY sort_key""", p)
    return {"definition": "Historical CLV = total net revenue a customer has generated in the selected period; "
                          "profit CLV uses gross profit.", "buckets": rows}


@router.get("/behavior", summary="Purchasing behaviour patterns")
@cached
def behavior(f: Filters = Depends(get_filters)):
    w, p = f.where()
    gender = fetch_all(f"""SELECT c.Gender AS name, COUNT(DISTINCT f.Customer_ID) AS customers,
        SUM(f.Total_Sales) AS revenue, COUNT(DISTINCT f.Invoice_No) AS orders {SALES_FROM} {w}
        GROUP BY c.Gender ORDER BY revenue DESC""", p)
    ctype = fetch_all(f"""SELECT c.Customer_Type AS name, COUNT(DISTINCT f.Customer_ID) AS customers,
        SUM(f.Total_Sales) AS revenue, SUM(f.Total_Sales)/COUNT(DISTINCT f.Invoice_No) AS aov {SALES_FROM} {w}
        GROUP BY c.Customer_Type""", p)
    payment = fetch_all(f"""SELECT f.Payment_Method AS name, COUNT(DISTINCT f.Invoice_No) AS orders,
        SUM(f.Total_Sales) AS revenue {SALES_FROM} {w} GROUP BY f.Payment_Method ORDER BY orders DESC""", p)
    weekday = fetch_all(f"""SELECT d.Day_Of_Week AS dow, d.Day_Name AS name, COUNT(DISTINCT f.Invoice_No) AS orders,
        SUM(f.Total_Sales) AS revenue {SALES_FROM} {w} GROUP BY d.Day_Of_Week, d.Day_Name ORDER BY d.Day_Of_Week""", p)
    basket = fetch_one(f"""SELECT AVG(x.n_lines) AS avg_lines, AVG(x.units) AS avg_units, AVG(x.value) AS avg_value FROM (
        SELECT f.Invoice_No, COUNT(*) AS n_lines, SUM(f.Quantity) AS units, SUM(f.Total_Sales) AS value
        {SALES_FROM} {w} GROUP BY f.Invoice_No) x""", p)
    gender_cat = fetch_all(f"""SELECT c.Gender AS gender, p.Category AS category, SUM(f.Total_Sales) AS revenue
        {SALES_FROM} {w} GROUP BY c.Gender, p.Category""", p)
    return {"gender": gender, "customer_type": ctype, "payment": payment, "weekday": weekday, "basket": basket,
            "gender_category": gender_cat}


@router.get("/list", summary="Customer directory with lifetime metrics")
def customer_list(page: int = Query(1, ge=1), page_size: int = Query(25, ge=5, le=200),
                  search: Optional[str] = Query(None, max_length=80),
                  sort: Literal["revenue", "orders", "recent", "name"] = "revenue", f: Filters = Depends(get_filters)):
    sub, p = _per_customer(f)
    cond = ""
    if search:
        cond = "WHERE (c.Customer_Name LIKE :q OR c.Customer_Code LIKE :q OR c.City LIKE :q)"
        p["q"] = f"%{search}%"
    total = fetch_one(f"SELECT COUNT(*) AS n FROM Dim_Customer c {cond}", p)["n"]
    order = {"revenue": "revenue DESC", "orders": "orders DESC", "recent": "last_purchase DESC",
             "name": "c.Customer_Name"}[sort]
    rows = fetch_all(f"""SELECT c.Customer_Code AS code, c.Customer_Name AS name, c.Gender AS gender, c.City AS city,
        c.Customer_Type AS type, c.Signup_Date AS signup, COALESCE(pc.orders,0) AS orders,
        COALESCE(pc.revenue,0) AS revenue, pc.last_purchase
        FROM Dim_Customer c LEFT JOIN ({sub}) pc ON pc.Customer_ID = c.Customer_ID {cond}
        ORDER BY {order} LIMIT {int(page_size)} OFFSET {int((page - 1) * page_size)}""", p)
    return {"page": page, "page_size": page_size, "total": total, "pages": (total + page_size - 1) // page_size,
            "rows": rows}


@router.get("/{code}", summary="Customer profile and purchase history")
def customer_detail(code: str):
    c = fetch_one("SELECT * FROM Dim_Customer WHERE Customer_Code = :c", {"c": code})
    if not c:
        raise HTTPException(404, "Customer not found")
    history = fetch_all(f"""SELECT f.Invoice_No AS invoice, d.Full_Date AS date, s.Store_Name AS store,
        COUNT(*) AS n_lines, SUM(f.Quantity) AS units, SUM(f.Total_Sales) AS revenue, SUM(f.Profit) AS profit,
        GROUP_CONCAT(p.Product_Name ORDER BY f.Line_No SEPARATOR ' | ') AS products
        {SALES_FROM} WHERE c.Customer_Code = :c GROUP BY f.Invoice_No, d.Full_Date, s.Store_Name
        ORDER BY d.Full_Date DESC""", {"c": code})
    cats = fetch_all(f"""SELECT p.Category AS name, SUM(f.Total_Sales) AS revenue, SUM(f.Quantity) AS units
        {SALES_FROM} WHERE c.Customer_Code = :c GROUP BY p.Category ORDER BY revenue DESC""", {"c": code})
    tot = {"orders": len(history), "revenue": sum(h["revenue"] for h in history),
           "profit": sum(h["profit"] for h in history), "units": sum(h["units"] for h in history)}
    return {"customer": c, "history": history, "categories": cats, "totals": tot}
