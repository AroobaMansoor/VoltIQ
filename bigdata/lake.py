"""Data-lake export: the warehouse (after ETL) is written to columnar Parquet files
that Spark reads. This is the classic 'warehouse -> lake -> big-data engine' hand-off.

    python -m bigdata.lake
"""
from __future__ import annotations

import time
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.config import PROJECT_ROOT
from backend.app.db import fetch_df

LAKE = PROJECT_ROOT / "datasets" / "lake"
WAREHOUSE_DIR = LAKE / "warehouse"

EXPORTS = {
    "sales_star": """SELECT f.Sales_ID, f.Invoice_No, f.Line_No, d.Full_Date, d.Year, d.Month, d.Month_Label,
            d.Quarter_Label, f.Customer_ID, c.Customer_Code, c.City AS Customer_City, f.Product_ID, p.Product_Code,
            p.Product_Name, p.Category, p.Brand, s.Store_Code, s.Store_Name, s.City AS Store_City, s.Region,
            f.Quantity, f.Unit_Price, f.Discount_Pct, f.Total_Sales, f.Total_Cost, f.Profit, f.Payment_Method
        FROM Fact_Sales f JOIN Dim_Date d ON d.Date_ID=f.Date_ID JOIN Dim_Customer c ON c.Customer_ID=f.Customer_ID
        JOIN Dim_Product p ON p.Product_ID=f.Product_ID JOIN Dim_Store s ON s.Store_ID=f.Store_ID""",
    "dim_product": "SELECT Product_ID, Product_Code, Product_Name, Category, Brand, List_Price, Standard_Cost, Status FROM Dim_Product",
    "dim_customer": "SELECT Customer_ID, Customer_Code, Customer_Name, Gender, City, Region, Customer_Type, Signup_Date FROM Dim_Customer",
    "dim_store": "SELECT Store_ID, Store_Code, Store_Name, City, Region FROM Dim_Store",
}


def export_lake() -> dict:
    WAREHOUSE_DIR.mkdir(parents=True, exist_ok=True)
    out = {}
    for name, sql in EXPORTS.items():
        t = time.time()
        df = fetch_df(sql)
        for col in df.columns:            # dates -> ISO text so every engine reads them the same way
            if df[col].dtype == object and len(df) and hasattr(df[col].iloc[0], "isoformat"):
                df[col] = df[col].astype(str)
        table = pa.Table.from_pandas(df, preserve_index=False)
        path = WAREHOUSE_DIR / f"{name}.parquet"
        pq.write_table(table, path, compression="snappy")
        out[name] = {"rows": len(df), "kb": round(path.stat().st_size / 1024, 1), "seconds": round(time.time() - t, 2)}
    return out


def read_arrow(name: str) -> pa.Table:
    return pq.read_table(WAREHOUSE_DIR / f"{name}.parquet")


if __name__ == "__main__":
    print(export_lake())
