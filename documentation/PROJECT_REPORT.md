# Electronics Retail Data Warehouse & Business Intelligence System
### Term Semester Project — Data Warehousing + Business Intelligence (with OLAP Cubes)

*All data in this project is synthetic and generated for academic demonstration (seed 42).*

---

## 1. Project Introduction
VoltIQ is an end-to-end Data Warehouse and Business Intelligence (DWBI) system for a fictional electronics
retailer ("ElectroMart") with 10 stores in 8 Pakistani cities. It collects data from seven independent
operational systems, cleans and integrates it with a Python ETL pipeline, stores it in a MySQL dimensional
warehouse, and turns it into dashboards, OLAP analysis, SQL analytics, management reports and predictive
insights. Prices are in Pakistani Rupees (PKR).

## 2. Problem Statement
The retailer keeps its data in separate systems — Sales (POS), Customers (CRM), Products (catalogue), Inventory,
Suppliers and Purchases. Because nothing is integrated, management cannot answer cross-department questions
quickly and the raw data contains duplicates, inconsistent spellings, mixed date formats and invalid records.
A centralised warehouse with BI tools is required to support decisions.

## 3. Business Requirements
**Departments and data:** Sales (invoice, date, quantity, price) · Customer (ID, name, city) · Product (ID,
name, category) · Inventory (stock quantity, reorder level) · Supplier (ID, name) · Purchase (date, cost, quantity).

**Business questions answered (and where):**

| # | Question | Where in the system |
|---|---|---|
| 1 | Which products generate the highest revenue? | Executive Top 10, Top 10 Products report, SQL `top10_products` |
| 2 | Which cities have the highest sales? | City-wise Revenue chart, City report |
| 3 | Who are the most valuable customers? | Customer Intelligence Top 10 / CLV, Top 10 Customers report |
| 4 | Which products are frequently purchased? | Sales best products by units, Inventory fast movers |
| 5 | Which months have the highest sales? | Monthly Sales report (insight line), Sales trend |
| 6 | Which products have low inventory? | Inventory alerts, Inventory Status report, notifications |
| 7 | What is the monthly and yearly profit? | Monthly / Yearly reports, Profit & Loss report |
| 8 | Which suppliers provide the most products? | Supplier scorecard, SQL `supplier_purchases` |
| 9 | What are the sales trends? | Growth trend chart, YoY comparison, forecasting |
| 10 | Which categories should be promoted? | SQL `promote_categories`, Demand Trend Analysis |

**Non-functional requirements:** all figures from the database; no double counting; reproducible data;
credentials only in `.env`; read-only SQL from the UI; every important feature tested.

## 4. Data Sources
| # | Source system | File | Format | Target |
|---|---|---|---|---|
| 1 | Point-of-Sale | `sales_transactions.csv` | CSV | Fact_Sales |
| 2 | Customer CRM | `customers_crm.xlsx` | Excel | Dim_Customer |
| 3 | Product catalogue | `products_catalog.csv` | CSV | Dim_Product (+ Dim_Category, Dim_Brand) |
| 4 | Supplier management | `suppliers.csv` | CSV | Dim_Supplier |
| 5 | Store operations | `store_operations.db` | SQLite (relational DB) | Dim_Store (+ Dim_City, Dim_Region) |
| 6 | Purchase management | `purchase_orders.csv` | CSV | Fact_Purchases |
| 7 | Inventory management | `inventory_snapshots.csv` | CSV | Fact_Inventory_Snapshot |

**How the data was produced.** `etl/generate_dataset.py` runs a day-by-day simulation (2024-01-01 → 2026-10-31):
customers buy only after sign-up, products sell only after launch and only when the store has stock, stock is
replenished by purchase orders that arrive after the supplier's lead time, and month-end snapshots satisfy
`Opening + Received − Sold = Closing`. Seasonality (November "White Friday", December), weekday effects and
~19 % yearly growth are built in. Afterwards realistic data-quality problems are injected. The true totals are
saved in `dataset_manifest.json` so the warehouse can be reconciled against them.

## 5. Data Warehouse Architecture
`Data Sources → Staging Area (stg_*) → ETL (Python/Pandas) → Centralised DW (MySQL) → OLAP layer → BI layer`

* **Staging:** raw rows copied unchanged (as text) to `stg_sales`, `stg_customers`, … for auditability.
* **Warehouse:** 3 fact tables, 5 conformed dimensions, 4 snowflake sub-dimensions, 4 views.
* **OLAP:** ROLAP (generated SQL on MySQL) and a Pandas multidimensional cube, reconciled on every operation.
* **BI:** FastAPI REST API consumed by a React application; reports exported as CSV/Excel/PDF.

## 6. ERD
See `diagrams/diagrams.md` and the DW Architecture page. MySQL enforces the relationships with foreign keys:
facts → `Dim_Date`, `Dim_Product`, `Dim_Customer`, `Dim_Store`, `Dim_Supplier`; `Dim_Product` → `Dim_Category`,
`Dim_Brand`, `Dim_Supplier`; `Dim_Store` and `Dim_Customer` → `Dim_City` → `Dim_Region`. Natural keys from the
source systems (`Product_Code`, `Customer_Code`, `Invoice_No + Line_No`, `PO_Number + PO_Line`,
`Date_ID + Product_ID + Store_ID`) have UNIQUE constraints.

## 7. Star Schema
Fact tables join directly (one hop) to denormalised dimensions: `Category` and `Brand` are stored on
`Dim_Product`; `City` and `Region` on `Dim_Store`. View `vw_sales_star` flattens the star for BI tools.

## 8. Snowflake Schema
The same dimensions normalised: `Dim_Product → Dim_Category, Dim_Brand` and
`Dim_Store / Dim_Customer → Dim_City → Dim_Region`. View `vw_sales_snowflake` reaches the measures through the
normalised path; a test proves both paths give identical totals.

| Aspect | Star | Snowflake |
|---|---|---|
| Structure | denormalised dimensions | normalised sub-dimensions |
| Joins | fewer | more |
| Redundancy | some | low |
| Query speed | usually faster | slightly slower |
| Maintenance | update many rows | update once |

## 9. ETL Process
**Extract** — read CSV (pandas), Excel (openpyxl) and SQLite; validate required columns (a missing column stops
the run with a clear error); copy into staging; compute a SHA-256 hash of each file.

**Transform** (`etl/transform.py`, pure functions, unit-tested):
1. Remove exact duplicates, then natural-key duplicates.
2. Handle missing values — discount → 0, payment → "Unknown", gender/city → "Unknown", reorder level → category
   median, supplier lead time → median.
3. Standardise dates — three accepted formats (`YYYY-MM-DD`, `DD/MM/YYYY`, `DD-Mon-YYYY`) parsed explicitly
   (day-first, no guessing).
4. Correct data types — strip thousand separators, cast numbers.
5. Normalise names — 30+ category spellings → 10 categories, brand casing, gender codes, city aliases (LHR, KHI,
   ISB, Pindi …).
6. Validate — foreign keys against cleaned dimensions, positive quantities and prices, valid dates, inventory
   balance rule.
7. Calculate — `Net_Unit_Price = Unit_Price × (1 − Discount)`, `Total_Sales = Quantity × Net_Unit_Price`,
   `Total_Cost = Quantity × Standard_Cost`, `Profit = Total_Sales − Total_Cost`, `Stock_Value`.
8. Quarantine invalid rows in `etl_rejected_records` with the reason and the original record.

**Load** — sub-dimensions and dimensions with `INSERT … ON DUPLICATE KEY UPDATE`; facts with `INSERT IGNORE` on
the natural keys; file hashes registered; views refreshed. **Duplicate-load prevention** therefore works at two
levels: unchanged files are skipped in incremental mode, and even a forced reload cannot create duplicate facts.

**Monitoring** — `etl_run_log` (status, mode, duration, JSON summary), `etl_step_log` (every step, also written
to `logs/etl.log` as JSON lines) and the ETL Pipeline Studio page (source counts, valid/rejected, rules fired,
load status, execution log, last successful run). The pipeline runs from the CLI or from the UI via
`POST /api/etl/run`.

**Result of a full load:** 225 duplicate sales rows removed, 130 invalid sales rows quarantined, 15,017 sales lines
loaded; totals equal the generator's ground truth to the paisa.

## 10. Fact and Dimension Tables
| Table | Type | Grain / content |
|---|---|---|
| Fact_Sales | Transaction fact | one invoice line (invoice × product). Additive: Quantity, Total_Sales, Total_Cost, Profit |
| Fact_Purchases | Transaction fact | one purchase-order line (PO × product, for one store from one supplier) |
| Fact_Inventory_Snapshot | Periodic snapshot | product × store × month-end. **Semi-additive** (not across time) |
| Dim_Date | Dimension | one row per calendar day 2023–2027; Day → Month → Quarter → Year |
| Dim_Product | Dimension | 300 products, 10 categories, 30+ brands, standard cost, list price, reorder level |
| Dim_Customer | Dimension | 800 customers, gender, city, region, type |
| Dim_Store | Dimension | 10 stores, city, region, format |
| Dim_Supplier | Dimension | 15 suppliers with promised lead time |
| Dim_Category / Dim_Brand / Dim_City / Dim_Region | Snowflake sub-dimensions | normalised hierarchies |

## 11. SQL Queries
`sql/analytics_queries.sql` contains 20 queries (also runnable in the SQL Lab): Total Revenue, Total Profit,
Monthly Sales, Yearly Sales, Product-wise Revenue, Top 10 Products, Top 10 Customers, City-wise Sales,
Category Performance, Low-stock Products, Supplier-wise Purchases, Revenue vs Cost, Profit Margin, OLAP Roll-Up
(`GROUP BY … WITH ROLLUP`), OLAP Drill-Down, OLAP Slice, OLAP Dice, OLAP Pivot (conditional aggregation),
Snowflake join and Categories to Promote. Margin is always computed as `SUM(Profit) / SUM(Total_Sales)` (never an
average of ratios). Joins are always fact → dimension (many-to-one), so revenue is never double-counted.

**SQL Lab safety:** predefined queries with driver-bound parameters; custom SQL must be a single
`SELECT`/`WITH`, is checked against a deny-list, and runs inside `START TRANSACTION READ ONLY` with a timeout and a
1,000-row cap.

## 12. OLAP Cube
* **Dimensions & hierarchies:** Time (Day → Month → Quarter → Year), Product (Product → Brand → Category),
  Location (Store → City → Region).
* **Measures:** Total Sales, Total Quantity, Total Profit, Total Cost, Number of Orders. Orders is
  `COUNT(DISTINCT Invoice_No)` — non-additive, so it is always recomputed from the base facts.
* **Engines:** ROLAP — SQL generated for every request; Pandas — the warehouse flattened into a DataFrame and
  aggregated with `groupby` / `pivot_table` (the course sample code is reproduced on real data). Each response
  shows the SQL, the Pandas code and a reconciliation check (totals and cell counts).
* **MOLAP / ROLAP / HOLAP:** explained in the OLAP Lab. The Pandas cube is honestly described as a simulation,
  not an enterprise MOLAP server.

## 13. Five OLAP Operations
| Operation | Example executed | What happens |
|---|---|---|
| Roll-up | Day → Month (→ Quarter → Year) | 1,000+ daily rows become 34 monthly rows; grand total unchanged |
| Drill-down | Year 2026 → Quarters (→ Months → Days) | one yearly value split into its quarters |
| Slice | Year = 2026 | 3-D cube → 2-D Category × City plane |
| Dice | Category = Laptops, City = Lahore, Year = 2026 | sub-cube (Month × Brand) |
| Pivot | Category × City → City × Category | axes rotated; values identical (tested as a matrix transpose) |

## 14. BI Dashboards
Executive Command Center (8 KPIs with previous-period comparison; monthly revenue & profit, growth, top 10
products, category performance, city revenue, revenue vs cost, customer growth, inventory health), Sales,
Product, Customer, Inventory and Supplier pages. Global date range, city, category, brand and store filters drive
every query; clicking a chart bar filters the dashboard. Loading skeletons, empty and error states are built in.

## 15. Business Reports
Monthly Sales, Yearly Sales, Top 10 Products, Top 10 Customers, City-wise Sales, Category Performance, Profit &
Loss (gross — operating expenses are not in the sources) and Inventory Status. Each is filterable (date, city,
category), previewed in the browser with computed insights, and exportable to CSV, Excel and PDF.

**Example decision:** the Dice operation shows laptop revenue in Lahore during 2026 by month and brand; if it is
rising, management can increase laptop inventory in the Lahore stores and check the reorder alerts.

## 16. Predictive Analytics
* **Sales forecasting** — Linear Regression with a trend term and month-of-year dummies; trained on the first 28
  months and evaluated on the last 6 (MAE, RMSE, MAPE, R²), compared with a seasonal-naïve baseline, then refit on
  all data to forecast the next 3–12 months with an approximate 95 % band.
* **Customer segmentation** — K-Means on standardised Recency, log Frequency and log Monetary; k chosen by the
  silhouette score (2–6) or set by the user; segment names assigned afterwards by simple rules.
* **Demand trends** — per category, last 6 vs previous 6 complete months plus a 12-month slope.
* **Inventory risk** — days of cover (stock ÷ daily demand) compared with supplier lead time.
* If there is not enough data the API returns a warning instead of a prediction (tested).

## 17. Testing
123 automated tests (`pytest`): transformations, duplicate prevention, referential integrity, calculations,
reconciliation with ground truth, inventory ↔ sales consistency, OLAP operations (SQL = Pandas), API endpoints,
filters, invalid/empty inputs, SQL-lab write blocking and report exports. The UI was additionally exercised in a
headless browser (OLAP operations, SQL lab, report download, ETL run, filters, search).

## 18. Conclusion
The project implements the full DWBI life-cycle with working code — multi-source ETL with real data-quality
handling, a dimensional warehouse in both star and snowflake forms, an OLAP cube with all five operations on two
engines, safe SQL analytics, interactive dashboards, exportable reports and honestly-evaluated predictive models.
**Future work:** real operational data, Slowly Changing Dimensions (Type 2), scheduled ETL (e.g. Airflow),
row-level security, and a dedicated OLAP server (SSAS or Apache Kylin).
