"""Sales Intelligence endpoints."""
from __future__ import annotations

from typing import Literal, Optional

from ..cache import cached
from fastapi import APIRouter, Depends, HTTPException, Query

from ..db import fetch_all, fetch_one
from ..filters import SALES_FROM, Filters, get_filters

router = APIRouter(prefix="/sales", tags=["Sales Intelligence"])

GRAIN = {"day": "d.Full_Date", "month": "d.Month_Label", "quarter": "d.Quarter_Label", "year": "d.Year"}
MEAS = """SUM(f.Total_Sales) AS revenue, SUM(f.Total_Cost) AS cost, SUM(f.Profit) AS profit,
          COUNT(DISTINCT f.Invoice_No) AS orders, SUM(f.Quantity) AS units"""


@router.get("/trend", summary="Sales at day / month / quarter / year grain with growth %")
@cached
def trend(grain: Literal["day", "month", "quarter", "year"] = "month", f: Filters = Depends(get_filters)):
    w, p = f.where()
    col = GRAIN[grain]
    rows = fetch_all(f"SELECT {col} AS period, {MEAS} {SALES_FROM} {w} GROUP BY {col} ORDER BY {col}", p)
    for i, r in enumerate(rows):
        prev = rows[i - 1]["revenue"] if i else None
        r["period"] = str(r["period"])
        r["growth_pct"] = round(100 * (r["revenue"] - prev) / prev, 2) if prev else None
        r["margin_pct"] = round(100 * r["profit"] / r["revenue"], 2) if r["revenue"] else None
    return {"grain": grain, "rows": rows}


@router.get("/comparison", summary="Year-over-year comparison by month")
@cached
def comparison(metric: Literal["revenue", "profit", "units", "orders"] = "revenue", f: Filters = Depends(get_filters)):
    w, p = f.where()
    rows = fetch_all(f"SELECT d.Year AS year, d.Month AS month, {MEAS} {SALES_FROM} {w} "
                     f"GROUP BY d.Year, d.Month ORDER BY d.Year, d.Month", p)
    years = sorted({r["year"] for r in rows})
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    table = []
    for m in range(1, 13):
        row = {"month": names[m - 1]}
        for y in years:
            row[str(y)] = next((r[metric] for r in rows if r["year"] == y and r["month"] == m), None)
        table.append(row)
    yearly = fetch_all(f"SELECT d.Year AS year, {MEAS} {SALES_FROM} {w} GROUP BY d.Year ORDER BY d.Year", p)
    for i, y in enumerate(yearly):
        y["growth_pct"] = round(100 * (y["revenue"] / yearly[i - 1]["revenue"] - 1), 2) if i else None
        y["margin_pct"] = round(100 * y["profit"] / y["revenue"], 2) if y["revenue"] else None
    return {"metric": metric, "years": [str(y) for y in years], "table": table, "yearly": yearly}


@router.get("/by-product", summary="Best or worst performing products")
def by_product(order: Literal["best", "worst"] = "best", metric: Literal["revenue", "profit", "units"] = "revenue",
               limit: int = Query(10, ge=1, le=100), f: Filters = Depends(get_filters)):
    w, p = f.where()
    direction = "DESC" if order == "best" else "ASC"
    return fetch_all(f"""SELECT p.Product_Code AS code, p.Product_Name AS name, p.Category AS category, p.Brand AS brand,
        {MEAS}, ROUND(100*SUM(f.Profit)/NULLIF(SUM(f.Total_Sales),0),2) AS margin_pct
        {SALES_FROM} {w} GROUP BY p.Product_ID, p.Product_Code, p.Product_Name, p.Category, p.Brand
        ORDER BY {metric} {direction} LIMIT {int(limit)}""", p)


@router.get("/by-category", summary="Category-wise sales")
@cached
def by_category(f: Filters = Depends(get_filters)):
    w, p = f.where()
    return fetch_all(f"""SELECT p.Category AS name, {MEAS},
        ROUND(100*SUM(f.Profit)/NULLIF(SUM(f.Total_Sales),0),2) AS margin_pct
        {SALES_FROM} {w} GROUP BY p.Category ORDER BY revenue DESC""", p)


@router.get("/by-payment", summary="Payment method mix")
def by_payment(f: Filters = Depends(get_filters)):
    w, p = f.where()
    return fetch_all(f"SELECT f.Payment_Method AS name, {MEAS} {SALES_FROM} {w} GROUP BY f.Payment_Method "
                     f"ORDER BY revenue DESC", p)


@router.get("/drilldown", summary="Hierarchical drill-down Year → Quarter → Month → Day")
def drilldown(year: Optional[int] = None, quarter: Optional[int] = Query(None, ge=1, le=4),
              month: Optional[int] = Query(None, ge=1, le=12), f: Filters = Depends(get_filters)):
    w, p = f.where()
    crumbs = [{"level": "all", "label": "All years"}]
    if year is None:
        level, col, extra = "year", "d.Year", ""
    elif month is not None:
        level, col, extra = "day", "d.Full_Date", " AND d.Year = :dy AND d.Month = :dm"
        p.update(dy=year, dm=month)
        crumbs += [{"level": "year", "label": str(year), "year": year},
                   {"level": "quarter", "label": f"Q{(month - 1) // 3 + 1}", "year": year, "quarter": (month - 1) // 3 + 1},
                   {"level": "month", "label": f"{year}-{month:02d}", "year": year, "month": month}]
    elif quarter is not None:
        level, col, extra = "month", "d.Month", " AND d.Year = :dy AND d.Quarter = :dq"
        p.update(dy=year, dq=quarter)
        crumbs += [{"level": "year", "label": str(year), "year": year},
                   {"level": "quarter", "label": f"Q{quarter}", "year": year, "quarter": quarter}]
    else:
        level, col, extra = "quarter", "d.Quarter", " AND d.Year = :dy"
        p.update(dy=year)
        crumbs += [{"level": "year", "label": str(year), "year": year}]
    rows = fetch_all(f"SELECT {col} AS member, {MEAS} {SALES_FROM} {w}{extra} GROUP BY {col} ORDER BY {col}", p)
    for r in rows:
        r["member"] = str(r["member"])
    nxt = {"year": "quarter", "quarter": "month", "month": "day", "day": None}[level]
    return {"level": level, "next_level": nxt, "breadcrumb": crumbs, "rows": rows,
            "total": {"revenue": sum(r["revenue"] for r in rows), "profit": sum(r["profit"] for r in rows)}}


SORTABLE = {"date": "d.Full_Date", "invoice": "f.Invoice_No", "revenue": "f.Total_Sales", "profit": "f.Profit",
            "quantity": "f.Quantity", "product": "p.Product_Name", "customer": "c.Customer_Name"}


@router.get("/transactions", summary="Paginated, searchable sales line items")
def transactions(page: int = Query(1, ge=1), page_size: int = Query(25, ge=5, le=200),
                 search: Optional[str] = Query(None, max_length=80),
                 sort: Literal["date", "invoice", "revenue", "profit", "quantity", "product", "customer"] = "date",
                 direction: Literal["asc", "desc"] = "desc", f: Filters = Depends(get_filters)):
    w, p = f.where()
    if search:
        w += " AND (f.Invoice_No LIKE :q OR p.Product_Name LIKE :q OR c.Customer_Name LIKE :q OR c.Customer_Code LIKE :q)"
        p["q"] = f"%{search.strip()}%"
    total = fetch_one(f"SELECT COUNT(*) AS n {SALES_FROM} {w}", p)["n"]
    rows = fetch_all(f"""SELECT f.Invoice_No AS invoice, f.Line_No AS line, d.Full_Date AS date,
        c.Customer_Code AS customer_code, c.Customer_Name AS customer, p.Product_Name AS product, p.Category AS category,
        s.Store_Name AS store, s.City AS city, f.Quantity AS quantity, f.Unit_Price AS unit_price,
        f.Discount_Pct AS discount_pct, f.Total_Sales AS revenue, f.Total_Cost AS cost, f.Profit AS profit,
        f.Payment_Method AS payment {SALES_FROM} {w}
        ORDER BY {SORTABLE[sort]} {direction.upper()}, f.Sales_ID {direction.upper()}
        LIMIT {int(page_size)} OFFSET {int((page - 1) * page_size)}""", p)
    return {"page": page, "page_size": page_size, "total": total, "pages": (total + page_size - 1) // page_size,
            "rows": rows}


@router.get("/invoice/{invoice_no}", summary="All lines of one invoice")
def invoice(invoice_no: str):
    rows = fetch_all(f"""SELECT f.Line_No AS line, p.Product_Name AS product, f.Quantity AS quantity,
        f.Unit_Price AS unit_price, f.Discount_Pct AS discount_pct, f.Net_Unit_Price AS net_unit_price,
        f.Total_Sales AS revenue, f.Profit AS profit, d.Full_Date AS date, c.Customer_Name AS customer,
        s.Store_Name AS store, f.Payment_Method AS payment {SALES_FROM}
        WHERE f.Invoice_No = :inv ORDER BY f.Line_No""", {"inv": invoice_no})
    if not rows:
        raise HTTPException(404, "Invoice not found")
    return {"invoice": invoice_no, "lines": rows, "total": sum(r["revenue"] for r in rows)}
