# Optimization at Every Step & Big Data Analytics

## Part A — Optimization at every step

Every optimisation is **applied in the real pipeline** and **measured** on the Optimization Center page
(`POST /api/optimization/run`). Each benchmark does the same work the simple way ("before") and the optimised
way ("after"). Numbers below are one run on the development machine; your laptop will give different values.

| # | Stage | Optimisation (applied) | Before | After |
|---|---|---|---|---|
| 1 | Extract | Columnar Parquet instead of CSV (data lake) | 18.5 ms · 1,172 KB | 3.4 ms · 217 KB |
| 1 | Extract | Column pruning (read only needed columns) | 16.4 ms | 9.1 ms |
| 1 | Extract | Incremental loads: SHA-256 file registry skips unchanged sources | — | — |
| 2 | Transform | Vectorised NumPy instead of row-by-row `apply` (156k rows) | 8,941 ms | 2.3 ms |
| 2 | Transform | `category` dtype for repeating text | 7.7 MB | 0.6 MB |
| 2 | Transform | Explicit date formats instead of guessing | 2,500 ms | 264 ms |
| 3 | Load | Batched `executemany` in one transaction (5,000-row batches) | 804 ms | 15 ms |
| 3 | Load | `INSERT IGNORE` / UPSERT on natural keys (idempotent loads) | — | — |
| 4 | Warehouse | B-tree index on foreign key (150 look-ups) | 374 ms | 27 ms |
| 4 | Warehouse | Covering composite index `(Date_ID, Product_ID, Store_ID, measures)` | 15,250 rows | 1,293 rows |
| 4 | Warehouse | Summary table `Agg_Sales_Monthly` (6× fewer rows) | 49 ms | 11 ms |
| 4 | Warehouse | RANGE partitioning by year — partition pruning | 5 partitions | 1 partition |
| 5 | OLAP | Aggregate-aware routing: cube queries answered from the summary table | 60 ms | 15 ms |
| 5 | OLAP | In-memory cube cached until the next ETL run | 218 ms | 0.3 ms |
| 6 | API | Response cache keyed by ETL run id (auto-invalidated) | 355 ms | 4 ms |
| 6 | API | GZip compression of JSON | 10.4 KB | 2.8 KB |
| 7 | Frontend | Route-level code splitting (React.lazy) | 1,051 KB first load | 438 KB |
| 7 | Frontend | Debounced search, server-side pagination, request cancellation | | |
| 8 | Big data | Parquet + month partitions, AQE, tuned shuffle partitions, broadcast joins, caching, HyperLogLog | | |

**Correctness is never traded for speed:** tests prove the summary table and the partitioned table give the
same totals as `Fact_Sales`, the OLAP engine still reconciles SQL and Pandas results, and the API cache is
invalidated by every new ETL run. `COUNT(DISTINCT)` orders is non-additive, so those queries are never routed to
the summary table.

Files: `database/optimization.sql`, `database/optimization_refresh.sql`, `etl/pipeline.py (_optimise)`,
`backend/app/cache.py`, `backend/app/services/olap_engine.py (aggregate-aware routing)`,
`backend/app/services/optimization_service.py`.

## Part B — Big Data Analytics with Apache Spark

**Where it sits:** Data Sources → ETL → **Data Warehouse (MySQL)** → **Data Lake (Parquet)** → **Spark** → results
back into MySQL (`bd_category_funnel`, `bd_basket_rules`, `bd_city_engagement`) and the Big Data page.

### Steps (`bigdata/spark_job.py`)
1. **Lake export** — warehouse tables written to `datasets/lake/warehouse/*.parquet` (snappy).
2. **Spark session** — local mode on all cores, Adaptive Query Execution on, shuffle partitions tuned.
3. **Clickstream generation** — 2,000,000 (up to 20M) synthetic web/app events generated *inside Spark*
   (deterministic hashes, seed 42), linked to the warehouse's real customers and products with broadcast joins.
   Popular products get more traffic, cheaper products convert better, evening hours are busiest.
   Written as month-partitioned Parquet (`datasets/lake/clickstream/year_month=…`, ~44 MB).
4. **Analytics**
   * Conversion funnel by category (view → cart → purchase) using `pivot`
   * Traffic by hour × device and monthly traffic
   * Product interest vs actual store sales ("high interest, low sales" products)
   * City engagement (events per session)
   * **Market basket analysis — FP-Growth (Spark MLlib)** on the real invoices: e.g. *Televisions → Gaming Consoles*
     (lift ≈ 2.7), *Smartwatches + Headphones → Smartphones*
   * **Window functions** — `lag` month-over-month growth, 3-month moving average, running total, `dense_rank`
     top-3 products per category
   * **Cohort retention in Spark SQL**
   * Exact vs approximate distinct counts (HyperLogLog, ~1 % error, faster)
   * Spark vs pandas timing on the same data, with an honest explanation
5. **Outputs** — `datasets/lake/results/results.json` + MySQL `bd_*` tables.

### Honest notes for the viva
* The clickstream is **synthetic**; sales analyses (basket, windows, cohorts) use the real warehouse data. A test
  checks that Spark's revenue totals equal the warehouse's.
* On one laptop, pandas can be as fast as Spark for a few million rows because Spark has start-up costs. Spark's
  value is that the same code scales to a cluster and to data larger than memory.
* The generator now includes realistic cross-selling (laptop → accessories, TV → console…), which is why FP-Growth
  finds rules with lift > 1.

### Installing Java on Windows (needed only for Spark)
1. Download **Eclipse Temurin JDK 21** (MSI) from adoptium.net and install it; tick **"Set JAVA_HOME"** and
   **"Add to PATH"** in the installer.
2. Close and reopen the terminal; `java -version` must show 17 or newer.
3. `pip install pyspark pyarrow` (already in requirements.txt).
4. Open the **Big Data (Spark)** page → *Run Spark job*, or run `python -m bigdata.spark_job --events 2000000`.

If Spark on Windows cannot *write* Parquet (it needs Hadoop `winutils.exe`), the job keeps the clickstream in
memory, finishes every analysis and says so on the page. Results already saved are always shown.
