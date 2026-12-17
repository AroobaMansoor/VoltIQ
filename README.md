# VoltIQ — Electronics Retail Data Warehouse & Business Intelligence System

A complete university DWBI semester project: **7 operational data sources → Python ETL → MySQL star/snowflake
warehouse → ROLAP + Pandas OLAP cube (5 operations) → FastAPI → React BI platform** with SQL lab, exportable
reports and scikit-learn predictive analytics.

> **Data notice:** the dataset is **synthetic** (generated with a fixed seed for academic demonstration). Company,
> store, customer and supplier names are fictional. It is never presented as real business records.

![Executive dashboard](documentation/screenshots/home.png)

## Stack

| Layer | Technology |
|---|---|
| Database | MySQL 8 (also tested on MariaDB 10.11) · SQLAlchemy 2 · PyMySQL |
| ETL | Python, Pandas, NumPy — CSV, Excel and SQLite sources, staging tables, quarantine, JSON logs |
| OLAP | ROLAP SQL generated per operation + Pandas multidimensional aggregation (reconciled) |
| API | FastAPI (OpenAPI docs at `/docs`) |
| Frontend | React 19 + Vite, Tailwind CSS 4, Framer Motion, Recharts, Lucide icons |
| ML | scikit-learn: Linear Regression forecast, K-Means segmentation |
| Reports | CSV · Excel (openpyxl) · PDF (ReportLab) |

## New: Optimization at every step + Big Data Analytics (Spark)

* **Optimization Center** page — 16 live before/after benchmarks across Extract, Transform, Load, Warehouse, OLAP
  and API (Parquet, vectorisation, category dtype, batched inserts, indexes, covering index, summary table
  `Agg_Sales_Monthly`, partitioned table `Fact_Sales_Partitioned`, aggregate-aware OLAP routing, cube cache,
  API response cache, GZip) plus frontend code-splitting and Spark optimisations.
* **Big Data (Spark)** page — after the warehouse is built it is exported to a Parquet data lake and processed with
  **PySpark**: a 2-million-event synthetic clickstream (month-partitioned Parquet), conversion funnel, traffic
  patterns, market-basket analysis with **FP-Growth (Spark MLlib)**, window-function trends, cohort retention in
  **Spark SQL**, and Spark-vs-pandas timing. Results go to `datasets/lake/results/` and MySQL `bd_*` tables.

Big data needs **Java 17+** (e.g. Eclipse Temurin JDK 21) — see `documentation/OPTIMIZATION_AND_BIG_DATA.md`.
Run it from the page or with `python -m bigdata.spark_job --events 2000000`.

## Quick start

Prerequisites: **Python 3.11+**, **Node 18+**, **MySQL 8** running locally.

```bash
# 1. MySQL user (run once in the MySQL shell as root)
CREATE USER 'dw_user'@'localhost' IDENTIFIED BY 'your_password';
GRANT ALL PRIVILEGES ON retail_dw.* TO 'dw_user'@'localhost';
GRANT ALL PRIVILEGES ON retail_dw_test.* TO 'dw_user'@'localhost';   -- for the test suite

# 2. Configuration (credentials are never hard-coded)
cp .env.example .env          # then edit DB_USER / DB_PASSWORD

# 3. Python
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 4. Create the warehouse and load it (the raw source files are already in datasets/raw)
python -m etl.run_etl --init-db --mode full
#    optional: regenerate the synthetic sources first  ->  python -m etl.run_etl --generate --init-db --mode full

# 5. API  (http://localhost:8000/docs)
uvicorn backend.app.main:app --reload --port 8000

# 6. Frontend (new terminal)  ->  http://localhost:5173
cd frontend && npm install && npm run dev
```

Run all commands from the project root (the folder containing this README). On Windows PowerShell use
`copy .env.example .env`.

## Tests

```bash
pytest -q            # 133 tests; integration tests use a separate database  retail_dw_test
```

Covers database connection, every ETL transformation rule, duplicate prevention (hash registry *and* unique
natural keys), referential integrity, sales/profit/inventory calculations, reconciliation with the generator's
ground truth, inventory ↔ sales consistency, all five OLAP operations (SQL vs Pandas), every API endpoint,
filters, invalid and empty inputs, SQL-lab write blocking, and CSV/Excel/PDF report exports.

## Project structure

```
electronics-retail-dw/
├── backend/app/            FastAPI app: config, db, filters, routers/, services/
│   ├── routers/            dashboard, sales, products, customers, inventory, suppliers,
│   │                       etl, schema, olap, sql_lab, reports, predictive, meta
│   └── services/           olap_engine, sql_registry, sql_runner, reports_service, predictive_service
├── database/               schema.sql (12 tables), views.sql (4 views), optimization.sql, optimization_refresh.sql, init_db.py, create_readonly_user.sql
├── datasets/raw/           7 source files + dataset_manifest.json (ground-truth totals)
├── datasets/reference/     per-line reference totals used for reconciliation
├── etl/                    generate_dataset.py, transform.py, pipeline.py, run_etl.py
├── bigdata/                lake.py (Parquet export), spark_job.py (PySpark analytics)
├── datasets/lake/          Parquet data lake + Spark results
├── sql/analytics_queries.sql   20 analytical queries (generated from the registry)
├── frontend/               React app (13 pages)
├── reports/                generated report copies (reports/generated/)
├── diagrams/               Mermaid ERD, star, snowflake, architecture, ETL flow
├── documentation/          PROJECT_REPORT.md, VIVA_GUIDE.md, POWER_BI.md, screenshots/
├── tests/                  pytest suite
├── requirements.txt · .env.example · README.md
```

## Pages

1 Executive Command Center · 2 Sales Intelligence · 3 Product Intelligence · 4 Customer Intelligence ·
5 Inventory Control Center · 6 Supplier & Purchasing · 7 DW Architecture (star ⇄ snowflake) · 8 ETL Pipeline Studio ·
9 OLAP Cube Lab · 10 SQL Analytics Lab · Optimization Center · 11 BI Reports · Big Data (Spark) · 12 Predictive Analytics · Docs & Viva Guide.

## Key numbers (seed 42)

| | |
|---|---|
| Period | 2024-01-01 → 2026-10-31 |
| Sales lines / invoices | 15,250 / 9,744 |
| Customers / products / suppliers / stores | 800 / 300 / 15 / 10 (8 cities) |
| Purchase-order lines | 10,162 |
| Inventory snapshot rows | 76,649 |
| Revenue / gross profit | PKR 2,580,728,181.95 / PKR 331,383,011.95 |

Injected data-quality issues (all handled by the ETL): 225 duplicate sales rows, 130 invalid sales rows
(orphan keys, negative / missing quantity, invalid dates), three date formats, category / brand / gender / city
spelling variants, blanks, thousand separators.

## Notes and limits

* The Pandas cube is an in-memory *simulation* for teaching (MOLAP idea); it is not an enterprise MOLAP server.
* The P&L report is a **gross** P&L — operating expenses are not part of the source systems.
* The forecast uses 34 months of data; metrics on the 6-month hold-out are shown next to a seasonal-naïve baseline.
* Power BI is optional — see `documentation/POWER_BI.md` to connect it to the same views.
