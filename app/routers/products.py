"""Product Intelligence endpoints."""
from __future__ import annotations

from typing import Literal, Optional

from ..cache import cached
from fastapi import APIRouter, Depends, HTTPException, Query

from ..db import fetch_all, fetch_one
from ..filters import SALES_FROM, Filters, get_filters

router = APIRouter(prefix="/products", tags=["Product Intelligence"])
MEAS = """SUM(f.Total_Sales) AS revenue, SUM(f.Profit) AS profit, SUM(f.Quantity) AS units,
          COUNT(DISTINCT f.Invoice_No) AS orders,
          ROUND(100*SUM(f.Profit)/NULLIF(SUM(f.Total_Sales),0),2) AS margin_pct"""


@router.get("/summary", summary="Category and brand performance")
@cached
def summary(f: Filters = Depends(get_filters)):
    w, p = f.where()
    cats = fetch_all(f"""SELECT p.Category AS name, COUNT(DISTINCT p.Product_ID) AS products_sold, {MEAS},
        ROUND(SUM(f.Total_Sales)/NULLIF(SUM(f.Quantity),0),0) AS avg_selling_price
        {SALES_FROM} {w} GROUP BY p.Category ORDER BY revenue DESC""", p)
    brands = fetch_all(f"""SELECT p.Brand AS name, COUNT(DISTINCT p.Product_ID) AS products_sold, {MEAS}
        {SALES_FROM} {w} GROUP BY p.Brand ORDER BY revenue DESC""", p)
    catalog = fetch_one("""SELECT COUNT(*) AS products, SUM(Status='Active') AS active,
        SUM(Status='Discontinued') AS discontinued, COUNT(DISTINCT Category) AS categories,
        COUNT(DISTINCT Brand) AS brands FROM Dim_Product""")
    return {"categories": cats, "brands": brands, "catalog": catalog}


@router.get("/category-trend", summary="Monthly (or quarterly) demand per category")
@cached
def category_trend(grain: Literal["month", "quarter"] = "quarter",
                   metric: Literal["revenue", "units", "profit"] = "units", f: Filters = Depends(get_filters)):
    w, p = f.where()
    col = "d.Month_Label" if grain == "month" else "d.Quarter_Label"
    rows = fetch_all(f"SELECT {col} AS period, p.Category AS category, {MEAS} {SALES_FROM} {w} "
                     f"GROUP BY {col}, p.Category ORDER BY {col}", p)
    periods = sorted({r["period"] for r in rows})
    cats = sorted({r["category"] for r in rows})
    table = []
    for per in periods:
        row = {"period": per}
        for r in rows:
            if r["period"] == per:
                row[r["category"]] = r[metric]
        table.append(row)
    return {"grain": grain, "metric": metric, "categories": cats, "rows": table}


@router.get("/brand-category", summary="Brand × category revenue matrix")
@cached
def brand_category(f: Filters = Depends(get_filters)):
    w, p = f.where()
    return fetch_all(f"SELECT p.Brand AS brand, p.Category AS category, SUM(f.Total_Sales) AS revenue "
                     f"{SALES_FROM} {w} GROUP BY p.Brand, p.Category ORDER BY revenue DESC", p)


@router.get("/list", summary="Product catalogue with lifetime metrics and current stock")
def product_list(page: int = Query(1, ge=1), page_size: int = Query(25, ge=5, le=200),
                 search: Optional[str] = Query(None, max_length=80),
                 sort: Literal["revenue", "units", "margin_pct", "price", "name"] = "revenue",
                 f: Filters = Depends(get_filters)):
    w, p = f.where()
    cond, params = [], {}
    if f.category:
        cond.append("dp.Category = :c"); params["c"] = f.category
    if f.brand:
        cond.append("dp.Brand = :b"); params["b"] = f.brand
    if search:
        cond.append("(dp.Product_Name LIKE :q OR dp.Product_Code LIKE :q)"); params["q"] = f"%{search}%"
    where = ("WHERE " + " AND ".join(cond)) if cond else ""
    params.update(p)
    total = fetch_one(f"SELECT COUNT(*) AS n FROM Dim_Product dp {where}", params)["n"]
    order = {"revenue": "revenue DESC", "units": "units DESC", "margin_pct": "margin_pct DESC",
             "price": "dp.List_Price DESC", "name": "dp.Product_Name"}[sort]
    rows = fetch_all(f"""SELECT dp.Product_Code AS code, dp.Product_Name AS name, dp.Category AS category,
        dp.Brand AS brand, dp.List_Price AS list_price, dp.Standard_Cost AS cost, dp.Status AS status,
        dp.Reorder_Level AS reorder_level,
        COALESCE(sx.revenue,0) AS revenue, COALESCE(sx.units,0) AS units, COALESCE(sx.profit,0) AS profit,
        ROUND(100*COALESCE(sx.profit,0)/NULLIF(sx.revenue,0),2) AS margin_pct,
        COALESCE(inv.on_hand,0) AS on_hand
        FROM Dim_Product dp
        LEFT JOIN (SELECT f.Product_ID, SUM(f.Total_Sales) revenue, SUM(f.Quantity) units, SUM(f.Profit) profit
                   {SALES_FROM} {w} GROUP BY f.Product_ID) sx ON sx.Product_ID = dp.Product_ID
        LEFT JOIN (SELECT Product_ID, SUM(Closing_Qty) on_hand FROM Fact_Inventory_Snapshot
                   WHERE Date_ID = (SELECT MAX(Date_ID) FROM Fact_Inventory_Snapshot) GROUP BY Product_ID) inv
               ON inv.Product_ID = dp.Product_ID
        {where} ORDER BY {order} LIMIT {int(page_size)} OFFSET {int((page - 1) * page_size)}""", params)
    return {"page": page, "page_size": page_size, "total": total, "pages": (total + page_size - 1) // page_size,
            "rows": rows}


@router.get("/{code}", summary="Single product profile")
def product_detail(code: str):
    prod = fetch_one("""SELECT dp.*, su.Supplier_Name FROM Dim_Product dp
        LEFT JOIN Dim_Supplier su ON su.Supplier_ID = dp.Primary_Supplier_ID WHERE dp.Product_Code = :c""", {"c": code})
    if not prod:
        raise HTTPException(404, "Product not found")
    monthly = fetch_all(f"SELECT d.Month_Label AS period, {MEAS} {SALES_FROM} WHERE p.Product_Code = :c "
                        f"GROUP BY d.Month_Label ORDER BY d.Month_Label", {"c": code})
    stores = fetch_all("""SELECT s.Store_Name AS store, s.City AS city, i.Closing_Qty AS on_hand, i.Reorder_Level AS reorder_level
        FROM Fact_Inventory_Snapshot i JOIN Dim_Store s ON s.Store_ID = i.Store_ID JOIN Dim_Product p ON p.Product_ID = i.Product_ID
        WHERE p.Product_Code = :c AND i.Date_ID = (SELECT MAX(Date_ID) FROM Fact_Inventory_Snapshot) ORDER BY s.Store_Code""",
                       {"c": code})
    totals = fetch_one(f"SELECT {MEAS} {SALES_FROM} WHERE p.Product_Code = :c", {"c": code})
    return {"product": prod, "monthly": monthly, "stores": stores, "totals": totals}
