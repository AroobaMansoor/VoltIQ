"""Big Data Analytics with Apache Spark (PySpark), run AFTER the data warehouse is built.

Pipeline
  1. Export the warehouse to a Parquet data lake          (bigdata/lake.py)
  2. Start Spark (local mode, all CPU cores) with optimisations:
     Adaptive Query Execution, tuned shuffle partitions, broadcast joins, caching
  3. Generate a large SYNTHETIC web/app clickstream (default 2,000,000 events) linked to
     the warehouse's real customers and products, partitioned by month
  4. Analytics:  clickstream funnel, traffic patterns, product interest vs purchase,
     city engagement, market-basket analysis (FP-Growth, Spark MLlib) on real invoices,
     window-function trends, cohort retention (Spark SQL), Spark-vs-pandas timing
  5. Write results to datasets/lake/results/results.json and back into MySQL (bd_* tables)

    python -m bigdata.spark_job --events 2000000

Needs Java 17+ (Spark 4). All event data is synthetic and labelled as such.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
os.environ.setdefault("PYSPARK_DRIVER_PYTHON", sys.executable)

from bigdata.lake import LAKE, WAREHOUSE_DIR, export_lake, read_arrow  # noqa: E402

RESULTS_DIR = LAKE / "results"
EVENTS_DIR = LAKE / "clickstream"
STATUS = RESULTS_DIR / "status.json"
SEED = 42

_t0 = time.time()
_status: dict = {}


def status(phase: str, progress: int, message: str, **extra):
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    _status.update({"phase": phase, "progress": progress, "message": message,
                    "elapsed_sec": round(time.time() - _t0, 1), "updated": datetime.now().isoformat(timespec="seconds"),
                    **extra})
    _status.setdefault("log", []).append({"t": round(time.time() - _t0, 1), "phase": phase, "message": message})
    STATUS.write_text(json.dumps(_status, indent=1, default=str))
    print(f"[{_status['elapsed_sec']:>6}s] {phase}: {message}", flush=True)


def timed(fn):
    t = time.perf_counter()
    v = fn()
    return v, round((time.perf_counter() - t) * 1000, 1)


def rows(df, limit: int | None = None) -> list[dict]:
    """Spark rows -> JSON-safe dicts (no pandas dependency)."""
    data = df.limit(limit).collect() if limit else df.collect()
    out = []
    for r in data:
        d = r.asDict(recursive=True)
        for k, v in d.items():
            if isinstance(v, float):
                d[k] = round(v, 4)
            elif hasattr(v, "isoformat"):
                d[k] = v.isoformat()
        out.append(d)
    return out


def plan_text(df) -> str:
    try:
        return df._jdf.queryExecution().executedPlan().toString()
    except Exception:  # noqa: BLE001
        return "(plan unavailable)"


def load_table(spark, name: str):
    """Read a lake table with Spark; if the local file system blocks it (e.g. Windows without
    Hadoop winutils) fall back to building the DataFrame from Arrow in the driver."""
    try:
        return spark.read.parquet(str(WAREHOUSE_DIR / f"{name}.parquet")), "spark.read.parquet"
    except Exception:  # noqa: BLE001
        tbl = read_arrow(name)
        return spark.createDataFrame(tbl.to_pylist()), "arrow fallback"


def main(n_events: int, write_events: bool = True):
    from pyspark.sql import SparkSession, Window
    from pyspark.sql import functions as F

    status("lake", 5, "Exporting the data warehouse to the Parquet data lake")
    lake_info = export_lake()

    status("spark", 12, "Starting Spark (local mode)")
    cores = os.cpu_count() or 2
    spark = (SparkSession.builder.master(f"local[{cores}]").appName("ElectroMart-BigData")
             .config("spark.ui.enabled", "false")
             .config("spark.ui.showConsoleProgress", "false")
             .config("spark.sql.adaptive.enabled", "true")                       # AQE
             .config("spark.sql.adaptive.coalescePartitions.enabled", "true")
             .config("spark.sql.shuffle.partitions", str(max(4, cores * 2)))      # tuned for one machine
             .config("spark.sql.autoBroadcastJoinThreshold", str(20 * 1024 * 1024))
             .config("spark.driver.memory", os.environ.get("SPARK_DRIVER_MEMORY", "2g"))
             .config("spark.sql.session.timeZone", "UTC")
             .getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    env = {"spark_version": spark.version, "cores": cores, "master": f"local[{cores}]",
           "shuffle_partitions": spark.conf.get("spark.sql.shuffle.partitions"), "aqe": True,
           "python": platform.python_version(), "os": platform.system()}

    sales, how_sales = load_table(spark, "sales_star")
    products, _ = load_table(spark, "dim_product")
    customers, _ = load_table(spark, "dim_customer")
    sales = sales.cache()
    n_sales = sales.count()

    # ------------------------------------------------------------------ clickstream generation
    status("generate", 20, f"Generating {n_events:,} synthetic clickstream events with Spark")
    prod_rank = (sales.groupBy("Product_ID").agg(F.sum("Total_Sales").alias("rev"))
                 .join(products, "Product_ID", "right").fillna({"rev": 0})
                 .withColumn("pidx", F.row_number().over(Window.orderBy(F.desc("rev"), "Product_ID")) - 1)
                 .select("pidx", "Product_ID", "Product_Name", "Category", "Brand", "List_Price"))
    max_price = prod_rank.agg(F.max("List_Price")).first()[0]
    n_prod = prod_rank.count()
    cust_idx = (customers.withColumn("cidx", F.row_number().over(Window.orderBy("Customer_ID")) - 1)
                .select("cidx", "Customer_ID", "Customer_Code", "City"))
    n_cust = cust_idx.count()

    def u(col_seed):  # deterministic uniform [0,1) from the event id
        return (F.pmod(F.xxhash64(F.col("id"), F.lit(col_seed + SEED)), F.lit(1_000_003)) / F.lit(1_000_003.0))

    hours = ([0] * 1 + [1] * 1 + [7] * 2 + [8] * 3 + [9] * 4 + [10] * 5 + [11] * 6 + [12] * 6 + [13] * 6 + [14] * 6 +
             [15] * 6 + [16] * 6 + [17] * 7 + [18] * 8 + [19] * 9 + [20] * 10 + [21] * 9 + [22] * 7 + [23] * 3)
    devices = ["mobile"] * 6 + ["desktop"] * 3 + ["app"] * 1
    span_days = 1035                                     # 2024-01-01 .. 2026-10-31
    ev = (spark.range(0, n_events, numPartitions=max(8, cores * 2))
          .withColumn("cidx", F.floor(u(1) * n_cust).cast("int"))
          .withColumn("pidx", F.floor(F.pow(u(2), F.lit(2.4)) * n_prod).cast("int"))          # popular items get more traffic
          .withColumn("day", F.floor(F.pow(u(3), F.lit(0.85)) * span_days).cast("int"))      # traffic grows over time
          .withColumn("hour", F.element_at(F.array(*[F.lit(h) for h in hours]), (F.floor(u(4) * len(hours)) + 1).cast("int")))
          .withColumn("device", F.element_at(F.array(*[F.lit(d) for d in devices]), (F.floor(u(5) * len(devices)) + 1).cast("int")))
          .withColumn("r", u(6)))
    ev = (ev.join(F.broadcast(prod_rank), "pidx").join(F.broadcast(cust_idx), "cidx")          # broadcast joins
          # cheaper items convert better: p(buy) falls with log(price)
          .withColumn("p_buy", F.lit(0.012) + F.lit(0.07) * (F.lit(1.0) - F.log(F.col("List_Price")) / F.lit(float(__import__("math").log(max_price)))))
          .withColumn("event_type", F.when(F.col("r") < F.col("p_buy"), "purchase")
                      .when(F.col("r") < F.col("p_buy") + 0.13, "add_to_cart").otherwise("view"))
          .withColumn("event_date", F.date_add(F.lit("2024-01-01").cast("date"), F.col("day")))
          .withColumn("event_ts", F.to_timestamp(F.concat(F.col("event_date").cast("string"), F.lit(" "),
                                                          F.lpad(F.col("hour").cast("string"), 2, "0"), F.lit(":00:00"))))
          .withColumn("year_month", F.date_format("event_date", "yyyy-MM"))
          .withColumn("session_id", F.concat_ws("-", "Customer_Code", F.col("day").cast("string"),
                                                (F.col("hour") / 3).cast("int").cast("string")))
          .select(F.col("id").alias("event_id"), "event_ts", "event_date", "year_month", "hour", "device", "event_type",
                  "session_id", "Customer_Code", F.col("City").alias("city"), "Product_ID", "Product_Name", "Category",
                  "Brand", "List_Price"))

    write_note, lake_events_mb = None, None
    if write_events:
        status("write", 32, "Writing clickstream to the lake as month-partitioned Parquet")
        try:
            (ev.write.mode("overwrite").partitionBy("year_month").option("compression", "snappy").parquet(str(EVENTS_DIR)))
            ev = spark.read.parquet(str(EVENTS_DIR))
            lake_events_mb = round(sum(f.stat().st_size for f in EVENTS_DIR.rglob("*.parquet")) / 1e6, 1)
            write_note = f"Written to datasets/lake/clickstream ({lake_events_mb} MB, partitioned by year_month)"
        except Exception as exc:  # noqa: BLE001 — typical on Windows without Hadoop winutils
            write_note = ("Parquet write skipped — Spark on Windows needs Hadoop 'winutils.exe' to write files. "
                          f"Analysis continues in memory. ({type(exc).__name__})")
    ev = ev.cache()                                          # reused by every analysis below
    (n_ev, gen_ms) = timed(ev.count)
    status("analyse", 45, f"{n_ev:,} events ready; running analytics")

    res: dict = {"generated_at": datetime.now().isoformat(timespec="seconds"), "environment": env,
                 "disclaimer": "Clickstream events are SYNTHETIC (seed 42), generated by Spark and linked to the "
                               "warehouse's customers and products. Sales analyses use the warehouse data.",
                 "lake": {"warehouse_tables": lake_info, "events_write": write_note, "events_mb": lake_events_mb,
                          "sales_loaded_via": how_sales}}

    # ---- 1. overview
    exact, ms_exact = timed(lambda: ev.select("Customer_Code").distinct().count())
    approx, ms_approx = timed(lambda: ev.agg(F.approx_count_distinct("session_id", 0.02)).first()[0])
    exact_sess, ms_exact_sess = timed(lambda: ev.select("session_id").distinct().count())
    rng = ev.agg(F.min("event_date"), F.max("event_date")).first()
    res["overview"] = {"events": n_ev, "sales_lines": n_sales, "active_users": exact, "sessions_exact": exact_sess,
                       "sessions_approx_hll": approx, "approx_error_pct": round(100 * abs(approx - exact_sess) / exact_sess, 2),
                       "ms_exact_distinct": ms_exact_sess, "ms_approx_distinct": ms_approx,
                       "partitions": ev.rdd.getNumPartitions(), "first_day": str(rng[0]), "last_day": str(rng[1]),
                       "count_ms": gen_ms}

    # ---- 2. funnel by category
    status("analyse", 52, "Conversion funnel by category")
    funnel_df = (ev.groupBy("Category").pivot("event_type", ["view", "add_to_cart", "purchase"]).count().fillna(0)
                 .withColumn("visits", F.col("view") + F.col("add_to_cart") + F.col("purchase"))
                 .withColumn("cart_rate_pct", F.round(100 * (F.col("add_to_cart") + F.col("purchase")) / F.col("visits"), 2))
                 .withColumn("conversion_pct", F.round(100 * F.col("purchase") / F.col("visits"), 3))
                 .orderBy(F.desc("visits")))
    res["funnel"] = {"rows": rows(funnel_df), "plan": plan_text(funnel_df),
                     "code": "ev.groupBy('Category').pivot('event_type', ['view','add_to_cart','purchase']).count()"}
    tot = ev.groupBy("event_type").count()
    res["funnel_total"] = {r["event_type"]: r["count"] for r in rows(tot)}

    # ---- 3. traffic patterns
    status("analyse", 58, "Traffic by hour and device")
    res["traffic_hour_device"] = rows(ev.groupBy("hour").pivot("device", ["mobile", "desktop", "app"]).count()
                                      .fillna(0).orderBy("hour"))
    res["traffic_monthly"] = rows(ev.groupBy("year_month").agg(F.count("*").alias("events"),
                                                               F.sum(F.when(F.col("event_type") == "purchase", 1).otherwise(0)).alias("purchases"),
                                                               F.countDistinct("Customer_Code").alias("users"))
                                  .orderBy("year_month"))

    # ---- 4. product interest vs purchase
    status("analyse", 64, "Product interest vs purchase")
    prod = (ev.groupBy("Product_ID", "Product_Name", "Category")
            .agg(F.sum(F.when(F.col("event_type") == "view", 1).otherwise(0)).alias("views"),
                 F.sum(F.when(F.col("event_type") == "purchase", 1).otherwise(0)).alias("purchase_events"))
            .join(sales.groupBy("Product_ID").agg(F.sum("Quantity").alias("units_sold_store"),
                                                  F.sum("Total_Sales").alias("store_revenue")), "Product_ID", "left")
            .fillna(0).withColumn("view_to_purchase_pct", F.round(100 * F.col("purchase_events") / F.col("views"), 2)))
    res["top_viewed"] = rows(prod.orderBy(F.desc("views")), 15)
    res["high_interest_low_sales"] = rows(prod.filter(F.col("views") > 0)
                                          .withColumn("interest_rank", F.percent_rank().over(Window.orderBy(F.desc("views"))))
                                          .filter(F.col("interest_rank") < 0.25).orderBy("units_sold_store", F.desc("views")), 10)

    # ---- 5. city engagement
    res["city_engagement"] = rows(ev.groupBy("city").agg(F.count("*").alias("events"),
                                                          F.countDistinct("session_id").alias("sessions"),
                                                          F.sum(F.when(F.col("event_type") == "purchase", 1).otherwise(0)).alias("purchases"))
                                  .withColumn("events_per_session", F.round(F.col("events") / F.col("sessions"), 2))
                                  .orderBy(F.desc("events")))

    # ---- 6. market basket analysis (real invoices) with FP-Growth
    status("analyse", 72, "Market basket analysis with FP-Growth (Spark MLlib)")
    from pyspark.ml.fpm import FPGrowth
    baskets_cat = sales.groupBy("Invoice_No").agg(F.collect_set("Category").alias("items"))
    multi = baskets_cat.filter(F.size("items") > 1).count()
    n_inv = baskets_cat.count()
    (m_cat, ms_fp) = timed(lambda: FPGrowth(itemsCol="items", minSupport=0.004, minConfidence=0.05).fit(baskets_cat))
    rules_cat = (m_cat.associationRules.withColumn("antecedent", F.concat_ws(" + ", "antecedent"))
                 .withColumn("consequent", F.concat_ws(" + ", "consequent"))
                 .select("antecedent", "consequent", F.round("confidence", 4).alias("confidence"),
                         F.round("lift", 3).alias("lift"), F.round("support", 5).alias("support"))
                 .orderBy(F.desc("lift")))
    baskets_prod = sales.groupBy("Invoice_No").agg(F.collect_set("Product_Name").alias("items"))
    m_prod = FPGrowth(itemsCol="items", minSupport=0.0012, minConfidence=0.05).fit(baskets_prod)
    rules_prod = (m_prod.associationRules.withColumn("antecedent", F.concat_ws(" + ", "antecedent"))
                  .withColumn("consequent", F.concat_ws(" + ", "consequent"))
                  .select("antecedent", "consequent", F.round("confidence", 4).alias("confidence"),
                          F.round("lift", 3).alias("lift"), F.round("support", 5).alias("support"))
                  .filter(F.col("lift") > 1).orderBy(F.desc("lift"), F.desc("confidence")))
    res["basket"] = {"invoices": n_inv, "multi_item_invoices": multi, "fit_ms": ms_fp,
                     "category_rules": rows(rules_cat, 20), "product_rules": rows(rules_prod, 15),
                     "frequent_category_sets": rows(m_cat.freqItemsets.filter(F.size("items") > 1)
                                                    .withColumn("items", F.concat_ws(" + ", "items"))
                                                    .orderBy(F.desc("freq")), 15),
                     "params": {"category_min_support": 0.004, "product_min_support": 0.0012, "min_confidence": 0.05},
                     "how_to_read": "Lift > 1 means the two are bought together more often than by chance."}

    # ---- 7. window functions on real sales
    status("analyse", 80, "Window functions: growth, moving average, ranking")
    monthly_cat = sales.groupBy("Category", "Month_Label").agg(F.sum("Total_Sales").alias("revenue"))
    w = Window.partitionBy("Category").orderBy("Month_Label")
    trend = (monthly_cat.withColumn("prev_month", F.lag("revenue").over(w))
             .withColumn("mom_growth_pct", F.round(100 * (F.col("revenue") / F.col("prev_month") - 1), 2))
             .withColumn("moving_avg_3m", F.round(F.avg("revenue").over(w.rowsBetween(-2, 0)), 2))
             .withColumn("running_total", F.round(F.sum("revenue").over(w.rowsBetween(Window.unboundedPreceding, 0)), 2)))
    res["window_trend"] = {"rows": rows(trend.orderBy("Category", "Month_Label")),
                           "code": "lag('revenue').over(w); avg('revenue').over(w.rowsBetween(-2, 0))"}
    rank = (sales.groupBy("Category", "Product_Name").agg(F.sum("Total_Sales").alias("revenue"))
            .withColumn("rank_in_category", F.dense_rank().over(Window.partitionBy("Category").orderBy(F.desc("revenue"))))
            .withColumn("category_share_pct", F.round(100 * F.col("revenue") / F.sum("revenue").over(Window.partitionBy("Category")), 2))
            .filter(F.col("rank_in_category") <= 3).orderBy("Category", "rank_in_category"))
    res["top3_per_category"] = rows(rank)

    # ---- 8. cohort retention with Spark SQL
    status("analyse", 86, "Customer cohort retention (Spark SQL)")
    sales.createOrReplaceTempView("sales")
    cohort_sql = """
WITH first AS (
  SELECT Customer_Code, MIN(Quarter_Label) AS cohort FROM sales GROUP BY Customer_Code),
activity AS (
  SELECT DISTINCT s.Customer_Code, f.cohort, s.Quarter_Label AS active_q FROM sales s JOIN first f USING (Customer_Code))
SELECT cohort, active_q, COUNT(*) AS customers
FROM activity GROUP BY cohort, active_q ORDER BY cohort, active_q"""
    coh = rows(spark.sql(cohort_sql))
    sizes = {r["cohort"]: r["customers"] for r in coh if r["cohort"] == r["active_q"]}
    quarters = sorted({r["cohort"] for r in coh})
    matrix = []
    for c in quarters:
        line = {"cohort": c, "size": sizes.get(c, 0)}
        for r in coh:
            if r["cohort"] == c:
                k = quarters.index(r["active_q"]) - quarters.index(c) if r["active_q"] in quarters else None
                if k is not None and k >= 0:
                    line[f"Q+{k}"] = round(100 * r["customers"] / sizes[c], 1) if sizes.get(c) else None
        matrix.append(line)
    res["cohort"] = {"sql": cohort_sql.strip(), "matrix": matrix,
                     "how_to_read": "Each row is the quarter customers first bought; Q+1, Q+2… show the % who bought again later."}

    # ---- 9. performance: Spark vs pandas on the same aggregation
    status("analyse", 92, "Performance comparison")
    perf = {"spark_groupby_ms": timed(lambda: ev.groupBy("Category", "event_type").count().collect())[1]}
    if lake_events_mb is not None:
        try:
            import pyarrow.parquet as pq
            t = time.perf_counter()
            tbl = pq.read_table(str(EVENTS_DIR), columns=["Category", "event_type"])
            df = tbl.to_pandas()
            df.groupby(["Category", "event_type"]).size()
            perf["pandas_read_and_groupby_ms"] = round((time.perf_counter() - t) * 1000, 1)
            perf["pandas_memory_mb"] = round(df.memory_usage(deep=True).sum() / 1e6, 1)
        except Exception as exc:  # noqa: BLE001
            perf["pandas_note"] = str(exc)[:200]
    perf["spark_read_and_groupby_ms"] = timed(lambda: (spark.read.parquet(str(EVENTS_DIR)).groupBy("Category", "event_type")
                                                       .count().collect()) if lake_events_mb is not None else None)[1]
    perf["note"] = ("On one laptop pandas can be as fast as Spark for a few million rows, because Spark pays start-up and "
                    "scheduling costs. Spark's advantage is that the same code runs unchanged on a cluster and on data "
                    "larger than one machine's memory.")
    perf["optimisations"] = ["Columnar Parquet + snappy compression", "Month partitioning (partition pruning)",
                             "Adaptive Query Execution (AQE)", f"shuffle partitions tuned to {env['shuffle_partitions']}",
                             "Broadcast joins for small dimension tables", "Caching the event DataFrame (reused 8×)",
                             "approx_count_distinct (HyperLogLog) for distinct counts"]
    res["performance"] = perf
    res["elapsed_sec"] = round(time.time() - _t0, 1)

    # ---- outputs
    status("save", 96, "Saving results (JSON + MySQL bd_* tables)")
    (RESULTS_DIR / "results.json").write_text(json.dumps(res, indent=1, default=str))
    try:
        save_to_mysql(res)
        res_db = "saved"
    except Exception as exc:  # noqa: BLE001
        res_db = f"skipped: {exc}"[:200]
    spark.stop()
    status("done", 100, f"Finished — {n_ev:,} events analysed in {res['elapsed_sec']} s (MySQL: {res_db})", ok=True)


def save_to_mysql(res: dict):
    """Write key big-data results back into the warehouse so BI tools can use them."""
    import pandas as pd
    from backend.app.db import get_engine
    eng = get_engine()
    pd.DataFrame(res["funnel"]["rows"]).to_sql("bd_category_funnel", eng, if_exists="replace", index=False)
    pd.DataFrame(res["basket"]["category_rules"] + res["basket"]["product_rules"]).to_sql(
        "bd_basket_rules", eng, if_exists="replace", index=False)
    pd.DataFrame(res["city_engagement"]).to_sql("bd_city_engagement", eng, if_exists="replace", index=False)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", type=int, default=2_000_000)
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    try:
        main(max(10_000, min(a.events, 50_000_000)), write_events=not a.no_write)
    except Exception as exc:  # noqa: BLE001
        msg = f"{type(exc).__name__}: {exc}"
        if "JAVA_HOME" in msg or "Java gateway" in msg or "java" in msg.lower() and "not" in msg.lower():
            msg = "Java was not found. Install Java 17 or newer (e.g. Eclipse Temurin JDK 21) and set JAVA_HOME. " + msg
        status("error", _status.get("progress", 0), msg[:800], ok=False, traceback=traceback.format_exc()[-3000:])
        sys.exit(1)
