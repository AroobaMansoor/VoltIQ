"""Filter options, global search, notification centre and system status."""
from __future__ import annotations

from fastapi import APIRouter, Query

from ..db import fetch_all, fetch_one

router = APIRouter(prefix="/meta", tags=["Meta"])

PAGES = [
    ("Executive Command Center", "/"), ("Sales Intelligence", "/sales"), ("Product Intelligence", "/products"),
    ("Customer Intelligence", "/customers"), ("Inventory Control Center", "/inventory"),
    ("Supplier & Purchasing", "/suppliers"), ("Data Warehouse Architecture", "/architecture"),
    ("ETL Pipeline Studio", "/etl"), ("OLAP Cube Lab", "/olap"), ("SQL Analytics Lab", "/sql-lab"),
    ("BI Reports", "/reports"), ("Predictive Analytics", "/predictive"), ("Documentation & Viva Guide", "/docs"),
]


@router.get("/filters", summary="Values for the global filter bar")
def filters():
    rng = fetch_one("SELECT MIN(d.Full_Date) AS min_date, MAX(d.Full_Date) AS max_date FROM Fact_Sales f "
                    "JOIN Dim_Date d ON d.Date_ID = f.Date_ID")
    return {
        **rng,
        "cities": [r["City"] for r in fetch_all("SELECT DISTINCT City FROM Dim_Store ORDER BY City")],
        "categories": [r["Category"] for r in fetch_all("SELECT DISTINCT Category FROM Dim_Product ORDER BY Category")],
        "brands": [r["Brand"] for r in fetch_all("SELECT DISTINCT Brand FROM Dim_Product ORDER BY Brand")],
        "stores": fetch_all("SELECT Store_Code AS code, Store_Name AS name, City AS city FROM Dim_Store ORDER BY Store_Code"),
        "years": [r["Year"] for r in fetch_all("SELECT DISTINCT d.Year FROM Fact_Sales f JOIN Dim_Date d ON d.Date_ID=f.Date_ID ORDER BY 1")],
    }


@router.get("/search", summary="Global search across products, customers, suppliers, invoices and pages")
def search(q: str = Query(..., min_length=2, max_length=60)):
    like = {"q": f"%{q}%"}
    return {
        "pages": [{"title": t, "path": p} for t, p in PAGES if q.lower() in t.lower()],
        "products": fetch_all("SELECT Product_Code AS code, Product_Name AS name, Category AS category FROM Dim_Product "
                              "WHERE Product_Name LIKE :q OR Product_Code LIKE :q ORDER BY Product_Name LIMIT 6", like),
        "customers": fetch_all("SELECT Customer_Code AS code, Customer_Name AS name, City AS city FROM Dim_Customer "
                               "WHERE Customer_Name LIKE :q OR Customer_Code LIKE :q ORDER BY Customer_Name LIMIT 6", like),
        "suppliers": fetch_all("SELECT Supplier_Code AS code, Supplier_Name AS name FROM Dim_Supplier "
                               "WHERE Supplier_Name LIKE :q OR Supplier_Code LIKE :q LIMIT 4", like),
        "invoices": fetch_all("SELECT DISTINCT Invoice_No AS code FROM Fact_Sales WHERE Invoice_No LIKE :q LIMIT 4", like),
    }


@router.get("/notifications", summary="Alerts generated from live warehouse data")
def notifications():
    items = []
    inv = fetch_one("""SELECT SUM(Closing_Qty = 0) AS out_n, SUM(Closing_Qty > 0 AND Closing_Qty <= Reorder_Level) AS low_n,
        MAX(Date_ID) AS snap FROM Fact_Inventory_Snapshot WHERE Date_ID = (SELECT MAX(Date_ID) FROM Fact_Inventory_Snapshot)""")
    if inv.get("out_n"):
        items.append({"id": "stock-out", "level": "danger", "title": f"{int(inv['out_n'])} store-products out of stock",
                      "detail": f"Snapshot {inv['snap']}", "link": "/inventory"})
    if inv.get("low_n"):
        items.append({"id": "stock-low", "level": "warning", "title": f"{int(inv['low_n'])} store-products below reorder level",
                      "detail": "Reorder suggested", "link": "/inventory"})
    last = fetch_one("SELECT Run_ID, Status, Finished_At, Mode FROM etl_run_log ORDER BY Run_ID DESC LIMIT 1")
    if last:
        lvl = {"SUCCESS": "success", "FAILED": "danger"}.get(last["Status"], "info")
        items.append({"id": f"etl-{last['Run_ID']}", "level": lvl, "title": f"ETL run #{last['Run_ID']} {last['Status'].lower()}",
                      "detail": f"{last['Mode']} · {last['Finished_At'] or 'in progress'}", "link": "/etl"})
        rej = fetch_one("SELECT COUNT(*) AS n FROM etl_rejected_records WHERE Run_ID = :r", {"r": last["Run_ID"]})["n"]
        if rej:
            items.append({"id": f"rej-{last['Run_ID']}", "level": "info", "title": f"{rej} records quarantined by ETL",
                          "detail": "Review data-quality issues", "link": "/etl"})
    openpo = fetch_one("SELECT COUNT(DISTINCT PO_Number) AS n FROM Fact_Purchases WHERE PO_Status = 'Open'")["n"]
    if openpo:
        items.append({"id": "open-po", "level": "info", "title": f"{openpo} purchase orders in transit",
                      "detail": "Awaiting delivery", "link": "/suppliers"})
    return items


@router.get("/status", summary="Warehouse status: connection, row counts, last refresh")
def status():
    v = fetch_one("SELECT VERSION() AS v, DATABASE() AS db")
    counts = {t: fetch_one(f"SELECT COUNT(*) AS n FROM {t}")["n"] for t in
              ("Fact_Sales", "Fact_Purchases", "Fact_Inventory_Snapshot", "Dim_Product", "Dim_Customer", "Dim_Store",
               "Dim_Supplier", "Dim_Date")}
    last = fetch_one("SELECT Run_ID, Finished_At, Mode FROM etl_run_log WHERE Status='SUCCESS' ORDER BY Run_ID DESC LIMIT 1")
    return {"database": v.get("db"), "server_version": v.get("v"), "connected": True, "row_counts": counts,
            "last_refresh": last or None, "dataset": "Synthetic academic dataset (seed 42) — not real business records"}
