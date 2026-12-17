"""Data Warehouse Architecture: live schema metadata read from information_schema."""
from __future__ import annotations

from fastapi import APIRouter

from ..db import fetch_all, fetch_one

router = APIRouter(prefix="/schema", tags=["Schema Metadata"])

TABLE_INFO = {
    "Fact_Sales": {"role": "fact", "grain": "One row per invoice line — one product on one invoice "
                   "(Invoice_No + Line_No).", "description": "Sales transactions with additive measures Quantity, "
                   "Total_Sales, Total_Cost and Profit."},
    "Fact_Purchases": {"role": "fact", "grain": "One row per purchase-order line — one product ordered from one "
                       "supplier for one store (PO_Number + PO_Line).", "description": "Procurement transactions; "
                       "Received_Date_ID is NULL while the order is in transit."},
    "Fact_Inventory_Snapshot": {"role": "fact", "grain": "One row per product per store per month-end "
                                "(periodic snapshot).", "description": "Semi-additive stock levels: quantities can be "
                                "summed across products/stores but NOT across time — use the latest snapshot."},
    "Dim_Date": {"role": "dimension", "description": "Calendar dimension 2023-2027 with Day → Month → Quarter → Year "
                 "hierarchy (smart key YYYYMMDD)."},
    "Dim_Product": {"role": "dimension", "description": "Product catalogue; Category and Brand are denormalised "
                    "(star) and also linked to Dim_Category / Dim_Brand (snowflake)."},
    "Dim_Customer": {"role": "dimension", "description": "Customers from the CRM with standardised gender and city."},
    "Dim_Store": {"role": "dimension", "description": "Retail stores; Store → City → Region hierarchy."},
    "Dim_Supplier": {"role": "dimension", "description": "Suppliers and their promised lead times."},
    "Dim_Category": {"role": "snowflake", "description": "Normalised product categories."},
    "Dim_Brand": {"role": "snowflake", "description": "Normalised brands."},
    "Dim_City": {"role": "snowflake", "description": "Normalised cities, each belonging to a region."},
    "Dim_Region": {"role": "snowflake", "description": "Normalised provinces / regions of Pakistan."},
}

STAR = {
    "facts": ["Fact_Sales", "Fact_Purchases", "Fact_Inventory_Snapshot"],
    "dimensions": ["Dim_Date", "Dim_Product", "Dim_Customer", "Dim_Store", "Dim_Supplier"],
}
SNOWFLAKE = {
    "facts": ["Fact_Sales", "Fact_Purchases", "Fact_Inventory_Snapshot"],
    "dimensions": ["Dim_Date", "Dim_Product", "Dim_Customer", "Dim_Store", "Dim_Supplier"],
    "sub_dimensions": ["Dim_Category", "Dim_Brand", "Dim_City", "Dim_Region"],
}
COMPARISON = [
    {"aspect": "Structure", "star": "Fact table surrounded by denormalised dimension tables",
     "snowflake": "Dimensions are normalised into further sub-dimension tables"},
    {"aspect": "Joins per query", "star": "Fewer (one hop from fact to each dimension)",
     "snowflake": "More (e.g. Store → City → Region)"},
    {"aspect": "Redundancy", "star": "Some repeated text (Category name stored on every product)",
     "snowflake": "Low — each category / city name stored once"},
    {"aspect": "Query speed", "star": "Usually faster and simpler for BI tools",
     "snowflake": "Slightly slower because of extra joins"},
    {"aspect": "Maintenance", "star": "Updating a category name touches many rows",
     "snowflake": "Update in one place"},
    {"aspect": "Used here", "star": "vw_sales_star — dashboards and OLAP queries",
     "snowflake": "vw_sales_snowflake — Region/Brand analysis through sub-dimensions"},
]


@router.get("/metadata", summary="Tables, columns, keys, relationships and row counts")
def metadata():
    cols = fetch_all("""SELECT TABLE_NAME AS t, COLUMN_NAME AS name, COLUMN_TYPE AS type, IS_NULLABLE AS nullable,
        COLUMN_KEY AS col_key, ORDINAL_POSITION AS pos FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN :tables ORDER BY TABLE_NAME, ORDINAL_POSITION""".replace(
        ":tables", "(" + ",".join(f"'{t}'" for t in TABLE_INFO) + ")"))
    fks = fetch_all("""SELECT TABLE_NAME AS from_table, COLUMN_NAME AS from_column, REFERENCED_TABLE_NAME AS to_table,
        REFERENCED_COLUMN_NAME AS to_column, CONSTRAINT_NAME AS name FROM information_schema.KEY_COLUMN_USAGE
        WHERE TABLE_SCHEMA = DATABASE() AND REFERENCED_TABLE_NAME IS NOT NULL
          AND TABLE_NAME IN """ + "(" + ",".join(f"'{t}'" for t in TABLE_INFO) + ")")
    idx = fetch_all("""SELECT TABLE_NAME AS t, INDEX_NAME AS name, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) AS cols,
        MIN(NON_UNIQUE) AS non_unique FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE()
        GROUP BY TABLE_NAME, INDEX_NAME""")
    fk_cols = {(f["from_table"], f["from_column"]): f for f in fks}
    tables = []
    for t, info in TABLE_INFO.items():
        n = fetch_one(f"SELECT COUNT(*) AS n FROM {t}")["n"]
        tcols = [{**c, "pk": c["col_key"] == "PRI", "fk": (t, c["name"]) in fk_cols,
                  "references": (f"{fk_cols[(t, c['name'])]['to_table']}.{fk_cols[(t, c['name'])]['to_column']}"
                                 if (t, c["name"]) in fk_cols else None)}
                 for c in cols if c["t"] == t]
        tables.append({"name": t, **info, "row_count": n, "columns": tcols,
                       "indexes": [i for i in idx if i["t"] == t]})
    return {"tables": tables, "relationships": fks, "star": STAR, "snowflake": SNOWFLAKE, "comparison": COMPARISON,
            "architecture": [
                {"stage": "Data Sources", "detail": "7 operational systems: POS CSV, CRM Excel, Catalogue CSV, "
                 "Supplier CSV, Store SQLite DB, Purchase CSV, Inventory CSV"},
                {"stage": "Staging Area", "detail": "stg_* tables in MySQL hold raw extracted rows as text"},
                {"stage": "ETL Pipeline", "detail": "Python/Pandas: dedupe, impute, standardise, validate FKs, "
                 "compute measures, quarantine invalid rows"},
                {"stage": "Data Warehouse", "detail": "MySQL star schema (3 facts, 5 dimensions) + 4 snowflake "
                 "sub-dimensions, views"},
                {"stage": "OLAP Layer", "detail": "ROLAP SQL GROUP BY on MySQL + Pandas multidimensional cube "
                 "simulation (Time × Product × Location)"},
                {"stage": "BI Dashboard", "detail": "FastAPI REST → React dashboards, reports, SQL lab, forecasts"},
            ]}
