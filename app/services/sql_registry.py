"""Predefined, read-only analytical SQL (SQL Analytics Lab).

These are the canonical analytical queries of the warehouse. `sql/analytics_queries.sql`
is generated from this registry (python -m backend.app.services.sql_registry).
Parameters are bound by the driver (":name"), never string-formatted.
"""
from __future__ import annotations

from pathlib import Path

QUERIES: list[dict] = [
    {"id": "total_revenue", "title": "Total Revenue", "group": "KPIs",
     "description": "Sum of net sales value across every invoice line in Fact_Sales.",
     "sql": "SELECT SUM(f.Total_Sales) AS Total_Revenue\nFROM Fact_Sales f;"},
    {"id": "total_profit", "title": "Total Profit", "group": "KPIs",
     "description": "Profit = Total_Sales - Total_Cost, pre-computed per line during ETL and summed here.",
     "sql": "SELECT SUM(f.Profit) AS Total_Profit,\n       SUM(f.Total_Sales) - SUM(f.Total_Cost) AS Check_Recomputed\nFROM Fact_Sales f;"},
    {"id": "monthly_sales", "title": "Monthly Sales", "group": "Time",
     "description": "Revenue, cost, profit and order count for each calendar month.",
     "sql": """SELECT d.Year, d.Month, d.Month_Name,
       COUNT(DISTINCT f.Invoice_No) AS Orders,
       SUM(f.Quantity)    AS Units,
       SUM(f.Total_Sales) AS Revenue,
       SUM(f.Profit)      AS Profit
FROM Fact_Sales f
JOIN Dim_Date d ON d.Date_ID = f.Date_ID
GROUP BY d.Year, d.Month, d.Month_Name
ORDER BY d.Year, d.Month;"""},
    {"id": "yearly_sales", "title": "Yearly Sales", "group": "Time",
     "description": "Annual revenue and profit (example query from the course brief).",
     "sql": """SELECT d.Year,
       SUM(f.Total_Sales) AS Annual_Sales,
       SUM(f.Profit)      AS Annual_Profit,
       COUNT(DISTINCT f.Invoice_No) AS Orders
FROM Fact_Sales f
JOIN Dim_Date d ON f.Date_ID = d.Date_ID
GROUP BY d.Year
ORDER BY d.Year;"""},
    {"id": "product_revenue", "title": "Product-wise Revenue", "group": "Product",
     "description": "Revenue and units for every product (example query from the course brief).",
     "sql": """SELECT p.Product_Name, p.Category, p.Brand,
       SUM(f.Quantity)    AS Units,
       SUM(f.Total_Sales) AS Revenue
FROM Fact_Sales f
JOIN Dim_Product p ON f.Product_ID = p.Product_ID
GROUP BY p.Product_ID, p.Product_Name, p.Category, p.Brand
ORDER BY Revenue DESC;"""},
    {"id": "top10_products", "title": "Top 10 Products", "group": "Product",
     "description": "Ten products with the highest revenue.",
     "sql": """SELECT p.Product_Name, p.Category, p.Brand,
       SUM(f.Quantity)    AS Units,
       SUM(f.Total_Sales) AS Revenue,
       SUM(f.Profit)      AS Profit
FROM Fact_Sales f
JOIN Dim_Product p ON p.Product_ID = f.Product_ID
GROUP BY p.Product_ID, p.Product_Name, p.Category, p.Brand
ORDER BY Revenue DESC
LIMIT 10;"""},
    {"id": "top10_customers", "title": "Top 10 Customers", "group": "Customer",
     "description": "Most valuable customers by lifetime revenue.",
     "sql": """SELECT c.Customer_Code, c.Customer_Name, c.City,
       COUNT(DISTINCT f.Invoice_No) AS Orders,
       SUM(f.Total_Sales) AS Lifetime_Revenue,
       SUM(f.Profit)      AS Lifetime_Profit
FROM Fact_Sales f
JOIN Dim_Customer c ON c.Customer_ID = f.Customer_ID
GROUP BY c.Customer_ID, c.Customer_Code, c.Customer_Name, c.City
ORDER BY Lifetime_Revenue DESC
LIMIT 10;"""},
    {"id": "city_sales", "title": "City-wise Sales", "group": "Location",
     "description": "Revenue by the city of the store where the sale happened.",
     "sql": """SELECT s.City, s.Region,
       COUNT(DISTINCT f.Invoice_No) AS Orders,
       SUM(f.Total_Sales) AS Revenue,
       SUM(f.Profit)      AS Profit
FROM Fact_Sales f
JOIN Dim_Store s ON s.Store_ID = f.Store_ID
GROUP BY s.City, s.Region
ORDER BY Revenue DESC;"""},
    {"id": "category_performance", "title": "Category-wise Performance", "group": "Product",
     "description": "Revenue, profit and margin by product category.",
     "sql": """SELECT p.Category,
       SUM(f.Quantity)    AS Units,
       SUM(f.Total_Sales) AS Revenue,
       SUM(f.Profit)      AS Profit,
       ROUND(100 * SUM(f.Profit) / SUM(f.Total_Sales), 2) AS Margin_Pct
FROM Fact_Sales f
JOIN Dim_Product p ON p.Product_ID = f.Product_ID
GROUP BY p.Category
ORDER BY Revenue DESC;"""},
    {"id": "low_stock", "title": "Low-stock Products", "group": "Inventory",
     "description": "Store-product pairs whose latest month-end stock is at or below the reorder level.",
     "sql": """SELECT p.Product_Name, s.Store_Name, i.Closing_Qty AS On_Hand, i.Reorder_Level,
       CASE WHEN i.Closing_Qty = 0 THEN 'Out of Stock' ELSE 'Low Stock' END AS Status
FROM Fact_Inventory_Snapshot i
JOIN Dim_Product p ON p.Product_ID = i.Product_ID
JOIN Dim_Store s   ON s.Store_ID = i.Store_ID
WHERE i.Date_ID = (SELECT MAX(Date_ID) FROM Fact_Inventory_Snapshot)
  AND i.Closing_Qty <= i.Reorder_Level
ORDER BY i.Closing_Qty, p.Product_Name;"""},
    {"id": "supplier_purchases", "title": "Supplier-wise Purchases", "group": "Supplier",
     "description": "Units and spend purchased from each supplier (Fact_Purchases).",
     "sql": """SELECT su.Supplier_Code, su.Supplier_Name, su.Country,
       COUNT(DISTINCT fp.PO_Number) AS Purchase_Orders,
       SUM(fp.Quantity)   AS Units_Purchased,
       SUM(fp.Total_Cost) AS Purchase_Cost
FROM Fact_Purchases fp
JOIN Dim_Supplier su ON su.Supplier_ID = fp.Supplier_ID
GROUP BY su.Supplier_ID, su.Supplier_Code, su.Supplier_Name, su.Country
ORDER BY Purchase_Cost DESC;"""},
    {"id": "revenue_vs_cost", "title": "Revenue vs Cost", "group": "Finance",
     "description": "Monthly revenue against cost of goods sold.",
     "sql": """SELECT d.Month_Label,
       SUM(f.Total_Sales) AS Revenue,
       SUM(f.Total_Cost)  AS Cost_Of_Goods,
       SUM(f.Profit)      AS Gross_Profit
FROM Fact_Sales f
JOIN Dim_Date d ON d.Date_ID = f.Date_ID
GROUP BY d.Month_Label
ORDER BY d.Month_Label;"""},
    {"id": "profit_margin", "title": "Profit Margin", "group": "Finance",
     "description": "Gross margin % by year. Margin is a ratio, so it is computed from summed profit and revenue (never averaged).",
     "sql": """SELECT d.Year,
       SUM(f.Total_Sales) AS Revenue,
       SUM(f.Profit)      AS Profit,
       ROUND(100 * SUM(f.Profit) / SUM(f.Total_Sales), 2) AS Margin_Pct
FROM Fact_Sales f
JOIN Dim_Date d ON d.Date_ID = f.Date_ID
GROUP BY d.Year
ORDER BY d.Year;"""},
    {"id": "olap_rollup", "title": "OLAP Roll-Up (Month → Quarter → Year → All)", "group": "OLAP",
     "description": "GROUP BY ... WITH ROLLUP produces subtotal rows: NULL Month = quarter subtotal, NULL Quarter = year subtotal, NULL Year = grand total.",
     "sql": """SELECT d.Year, d.Quarter, d.Month,
       SUM(f.Total_Sales) AS Revenue,
       SUM(f.Quantity)    AS Units
FROM Fact_Sales f
JOIN Dim_Date d ON d.Date_ID = f.Date_ID
GROUP BY d.Year, d.Quarter, d.Month WITH ROLLUP;"""},
    {"id": "olap_drilldown", "title": "OLAP Drill-Down (Year 2026 → Months)", "group": "OLAP",
     "description": "Moves from the yearly total of :year to the more detailed monthly level.",
     "params": {"year": 2026},
     "sql": """SELECT d.Year, d.Quarter, d.Month, d.Month_Name,
       SUM(f.Total_Sales) AS Revenue,
       SUM(f.Profit)      AS Profit
FROM Fact_Sales f
JOIN Dim_Date d ON d.Date_ID = f.Date_ID
WHERE d.Year = :year
GROUP BY d.Year, d.Quarter, d.Month, d.Month_Name
ORDER BY d.Month;"""},
    {"id": "olap_slice", "title": "OLAP Slice (Year = 2026)", "group": "OLAP",
     "description": "Fixes ONE dimension (Time: Year = :year) and shows the remaining Product × Location plane.",
     "params": {"year": 2026},
     "sql": """SELECT p.Category, s.City,
       SUM(f.Total_Sales) AS Revenue
FROM Fact_Sales f
JOIN Dim_Date d    ON d.Date_ID = f.Date_ID
JOIN Dim_Product p ON p.Product_ID = f.Product_ID
JOIN Dim_Store s   ON s.Store_ID = f.Store_ID
WHERE d.Year = :year
GROUP BY p.Category, s.City
ORDER BY p.Category, s.City;"""},
    {"id": "olap_dice", "title": "OLAP Dice (Laptops, Lahore, 2026)", "group": "OLAP",
     "description": "Applies conditions on THREE dimensions at once to cut out a sub-cube.",
     "params": {"category": "Laptops", "city": "Lahore", "year": 2026},
     "sql": """SELECT d.Month_Label, p.Brand,
       SUM(f.Quantity)    AS Units,
       SUM(f.Total_Sales) AS Revenue,
       SUM(f.Profit)      AS Profit
FROM Fact_Sales f
JOIN Dim_Date d    ON d.Date_ID = f.Date_ID
JOIN Dim_Product p ON p.Product_ID = f.Product_ID
JOIN Dim_Store s   ON s.Store_ID = f.Store_ID
WHERE p.Category = :category AND s.City = :city AND d.Year = :year
GROUP BY d.Month_Label, p.Brand
ORDER BY d.Month_Label, p.Brand;"""},
    {"id": "olap_pivot", "title": "OLAP Pivot (City rows × Category columns)", "group": "OLAP",
     "description": "Rotates the Category × City view so cities become rows and categories become columns (conditional aggregation).",
     "sql": """SELECT s.City,
  SUM(CASE WHEN p.Category = 'Laptops'              THEN f.Total_Sales ELSE 0 END) AS Laptops,
  SUM(CASE WHEN p.Category = 'Smartphones'          THEN f.Total_Sales ELSE 0 END) AS Smartphones,
  SUM(CASE WHEN p.Category = 'Tablets'              THEN f.Total_Sales ELSE 0 END) AS Tablets,
  SUM(CASE WHEN p.Category = 'Smartwatches'         THEN f.Total_Sales ELSE 0 END) AS Smartwatches,
  SUM(CASE WHEN p.Category = 'Headphones'           THEN f.Total_Sales ELSE 0 END) AS Headphones,
  SUM(CASE WHEN p.Category = 'Gaming Consoles'      THEN f.Total_Sales ELSE 0 END) AS Gaming_Consoles,
  SUM(CASE WHEN p.Category = 'Televisions'          THEN f.Total_Sales ELSE 0 END) AS Televisions,
  SUM(CASE WHEN p.Category = 'Cameras'              THEN f.Total_Sales ELSE 0 END) AS Cameras,
  SUM(CASE WHEN p.Category = 'Computer Accessories' THEN f.Total_Sales ELSE 0 END) AS Computer_Accessories,
  SUM(CASE WHEN p.Category = 'Home Electronics'     THEN f.Total_Sales ELSE 0 END) AS Home_Electronics,
  SUM(f.Total_Sales) AS Total
FROM Fact_Sales f
JOIN Dim_Product p ON p.Product_ID = f.Product_ID
JOIN Dim_Store s   ON s.Store_ID = f.Store_ID
GROUP BY s.City
ORDER BY Total DESC;"""},
    {"id": "snowflake_region_brand", "title": "Snowflake Join: Region × Brand", "group": "Schema",
     "description": "Same measures reached through the normalised path Store → City → Region and Product → Brand.",
     "sql": """SELECT rg.Region_Name, br.Brand_Name,
       SUM(f.Total_Sales) AS Revenue
FROM Fact_Sales f
JOIN Dim_Store s    ON s.Store_ID = f.Store_ID
JOIN Dim_City ci    ON ci.City_ID = s.City_ID
JOIN Dim_Region rg  ON rg.Region_ID = ci.Region_ID
JOIN Dim_Product p  ON p.Product_ID = f.Product_ID
JOIN Dim_Brand br   ON br.Brand_ID = p.Brand_ID
GROUP BY rg.Region_Name, br.Brand_Name
ORDER BY Revenue DESC
LIMIT 25;"""},
    {"id": "promote_categories", "title": "Categories to Promote (growth)", "group": "Decision",
     "description": "Compares each category's revenue in the latest 6 months with the 6 months before (business question 10).",
     "sql": """WITH m AS (SELECT MAX(Date_ID) AS max_id FROM Fact_Sales),
bounds AS (
  SELECT DATE_SUB(STR_TO_DATE(max_id, '%Y%m%d'), INTERVAL 6 MONTH)  AS recent_start,
         DATE_SUB(STR_TO_DATE(max_id, '%Y%m%d'), INTERVAL 12 MONTH) AS prior_start
  FROM m)
SELECT p.Category,
  SUM(CASE WHEN d.Full_Date >  b.recent_start THEN f.Total_Sales ELSE 0 END) AS Recent_6M,
  SUM(CASE WHEN d.Full_Date >  b.prior_start AND d.Full_Date <= b.recent_start THEN f.Total_Sales ELSE 0 END) AS Prior_6M,
  ROUND(100 * (SUM(CASE WHEN d.Full_Date > b.recent_start THEN f.Total_Sales ELSE 0 END)
       / NULLIF(SUM(CASE WHEN d.Full_Date > b.prior_start AND d.Full_Date <= b.recent_start THEN f.Total_Sales ELSE 0 END), 0) - 1), 2) AS Growth_Pct
FROM Fact_Sales f
JOIN Dim_Date d    ON d.Date_ID = f.Date_ID
JOIN Dim_Product p ON p.Product_ID = f.Product_ID
CROSS JOIN bounds b
GROUP BY p.Category
ORDER BY Growth_Pct DESC;"""},
]

QUERY_INDEX = {q["id"]: q for q in QUERIES}


def export_sql_file(path: Path) -> None:
    out = ["-- Analytical SQL queries for the Electronics Retail Data Warehouse",
           "-- Generated from backend/app/services/sql_registry.py — do not edit by hand.",
           "-- Parameters such as :year are bound by the application; defaults shown in comments.", ""]
    for q in QUERIES:
        out.append(f"-- [{q['group']}] {q['title']}")
        out.append(f"-- {q['description']}")
        if q.get("params"):
            out.append(f"-- params: {q['params']}")
        out.append(q["sql"])
        out.append("")
    path.write_text("\n".join(out))


if __name__ == "__main__":
    from backend.app.config import PROJECT_ROOT
    export_sql_file(PROJECT_ROOT / "sql" / "analytics_queries.sql")
    print("written sql/analytics_queries.sql")
