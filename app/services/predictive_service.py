"""Predictive analytics (scikit-learn). Every metric shown is computed here from the
warehouse data — nothing is hard-coded. When the data is too short for a reliable
model, a warning is returned instead of a prediction."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score, silhouette_score
from sklearn.preprocessing import StandardScaler

from ..db import fetch_df, fetch_one

MIN_MONTHS = 24  # need two full seasonal cycles to learn month-of-year effects + a holdout


def _monthly_series(category: str | None = None) -> pd.DataFrame:
    w, p = "", {}
    if category:
        w, p = "WHERE p.Category = :c", {"c": category}
    df = fetch_df(f"""SELECT d.Year, d.Month, SUM(f.Total_Sales) AS revenue, SUM(f.Quantity) AS units
        FROM Fact_Sales f JOIN Dim_Date d ON d.Date_ID = f.Date_ID JOIN Dim_Product p ON p.Product_ID = f.Product_ID
        {w} GROUP BY d.Year, d.Month ORDER BY d.Year, d.Month""", p)
    if df.empty:
        return df
    df["revenue"] = df["revenue"].astype(float)
    # drop a trailing partial month (last sales date not at month end)
    last = fetch_one("SELECT MAX(d.Full_Date) AS m FROM Fact_Sales f JOIN Dim_Date d ON d.Date_ID = f.Date_ID")["m"]
    last = pd.Timestamp(last)
    if not last.is_month_end:
        df = df[~((df["Year"] == last.year) & (df["Month"] == last.month))]
    df["period"] = df["Year"].astype(str) + "-" + df["Month"].astype(int).map("{:02d}".format)
    return df.reset_index(drop=True)


def _features(t: np.ndarray, months: np.ndarray) -> np.ndarray:
    dummies = np.zeros((len(t), 11))
    for i, m in enumerate(months):
        if m > 1:
            dummies[i, int(m) - 2] = 1.0
    return np.column_stack([t, dummies])


def forecast(horizon: int = 6, test_months: int = 6, category: str | None = None, target: str = "revenue") -> dict:
    df = _monthly_series(category)
    n = len(df)
    model_desc = ("Multiple Linear Regression: target = b0 + b1·t + Σ month-of-year dummies (trend + seasonality). "
                  "Trained on the first months, evaluated on the most recent hold-out months, then refit on all data.")
    if n < MIN_MONTHS + test_months // 2:
        return {"status": "insufficient_data", "warning": f"Only {n} complete months available; at least "
                f"{MIN_MONTHS + test_months // 2} are needed for a trustworthy seasonal forecast. No forecast generated.",
                "history": df.to_dict("records") if n else [], "model": model_desc}
    y = df[target].astype(float).to_numpy()
    t = np.arange(n, dtype=float)
    X = _features(t, df["Month"].to_numpy())
    tr, te = slice(0, n - test_months), slice(n - test_months, n)
    m = LinearRegression().fit(X[tr], y[tr])
    pred_te = m.predict(X[te])
    # seasonal-naive baseline (same month last year) for honest comparison
    naive = y[n - test_months - 12: n - 12]
    mape = lambda a, b: float(np.mean(np.abs((a - b) / a)) * 100)  # noqa: E731
    metrics = {"mae": round(float(mean_absolute_error(y[te], pred_te)), 2),
               "rmse": round(float(np.sqrt(mean_squared_error(y[te], pred_te))), 2),
               "mape_pct": round(mape(y[te], pred_te), 2),
               "r2_holdout": round(float(r2_score(y[te], pred_te)), 3),
               "r2_train": round(float(m.score(X[tr], y[tr])), 3),
               "baseline_seasonal_naive_mape_pct": round(mape(y[te], naive), 2) if len(naive) == test_months else None,
               "train_months": n - test_months, "test_months": test_months}
    full = LinearRegression().fit(X, y)
    resid_sd = float(np.std(y - full.predict(X), ddof=X.shape[1] + 1)) if n > X.shape[1] + 1 else None
    last_y, last_m = int(df["Year"].iloc[-1]), int(df["Month"].iloc[-1])
    fut = []
    for h in range(1, horizon + 1):
        mm = (last_m - 1 + h) % 12 + 1
        yy = last_y + (last_m - 1 + h) // 12
        fut.append((yy, mm))
    Xf = _features(np.arange(n, n + horizon, dtype=float), np.array([mm for _, mm in fut]))
    yf = full.predict(Xf)
    history = [{"period": r.period, "actual": round(float(r[target]), 2),
                "fitted": round(float(v), 2)} for (_, r), v in zip(df.iterrows(), full.predict(X))]
    for i, idx in enumerate(range(n - test_months, n)):
        history[idx]["holdout_prediction"] = round(float(pred_te[i]), 2)
    future = [{"period": f"{yy}-{mm:02d}", "forecast": round(float(v), 2),
               "lower": round(float(v - 1.96 * resid_sd), 2) if resid_sd else None,
               "upper": round(float(v + 1.96 * resid_sd), 2) if resid_sd else None} for (yy, mm), v in zip(fut, yf)]
    coefs = {"intercept": round(float(full.intercept_), 2), "trend_per_month": round(float(full.coef_[0]), 2),
             "month_effects_vs_jan": {pd.Timestamp(2000, i + 2, 1).strftime("%b"): round(float(c), 2)
                                      for i, c in enumerate(full.coef_[1:])}}
    return {"status": "ok", "model": model_desc, "target": target, "category": category, "metrics": metrics,
            "coefficients": coefs, "history": history, "forecast": future,
            "training_data": df[["period", "revenue", "units"]].to_dict("records"),
            "interval_note": "Band = forecast ± 1.96 × residual std-dev of the full-data fit (approximate 95%)."}


def _name_segments(centroids_z: pd.DataFrame) -> dict[int, str]:
    names = {}
    for k, r in centroids_z.iterrows():
        if r["recency_days"] > 0.6:
            n = "Dormant / At-Risk"
        elif r["monetary"] > 0.8 and r["frequency"] > 0.5:
            n = "High-Value Loyal"
        elif r["monetary"] > 0.8:
            n = "Big-Ticket Buyers"
        elif r["frequency"] > 0.3:
            n = "Regular Buyers"
        elif r["recency_days"] < -0.4:
            n = "Recent Low-Spend"
        else:
            n = "Occasional Buyers"
        base, i = n, 2
        while n in names.values():
            n = f"{base} {i}"; i += 1
        names[k] = n
    return names


def segments(k: int | None = None) -> dict:
    df = fetch_df("""SELECT c.Customer_Code AS code, c.Customer_Name AS name, c.City AS city,
        DATEDIFF((SELECT MAX(d2.Full_Date) FROM Fact_Sales f2 JOIN Dim_Date d2 ON d2.Date_ID = f2.Date_ID),
                 MAX(d.Full_Date)) AS recency_days,
        COUNT(DISTINCT f.Invoice_No) AS frequency, SUM(f.Total_Sales) AS monetary
        FROM Fact_Sales f JOIN Dim_Date d ON d.Date_ID = f.Date_ID JOIN Dim_Customer c ON c.Customer_ID = f.Customer_ID
        GROUP BY c.Customer_ID, c.Customer_Code, c.Customer_Name, c.City""")
    if len(df) < 30:
        return {"status": "insufficient_data", "warning": f"Only {len(df)} customers with purchases; K-Means needs at "
                "least 30 for meaningful clusters."}
    df["monetary"] = df["monetary"].astype(float)
    feats = pd.DataFrame({"recency_days": df["recency_days"].astype(float), "frequency": np.log1p(df["frequency"]),
                          "monetary": np.log1p(df["monetary"])})
    scaler = StandardScaler()
    X = scaler.fit_transform(feats)
    sil = {}
    for kk in range(2, 7):
        lab = KMeans(n_clusters=kk, n_init=10, random_state=42).fit_predict(X)
        sil[kk] = round(float(silhouette_score(X, lab)), 4)
    chosen = int(k) if k else max(sil, key=sil.get)
    km = KMeans(n_clusters=chosen, n_init=10, random_state=42).fit(X)
    df["cluster"] = km.labels_
    cz = pd.DataFrame(km.cluster_centers_, columns=feats.columns)
    names = _name_segments(cz)
    df["segment"] = df["cluster"].map(names)
    tot = df["monetary"].sum()
    prof = df.groupby(["cluster", "segment"]).agg(customers=("code", "count"), avg_recency_days=("recency_days", "mean"),
                                                   avg_orders=("frequency", "mean"), avg_revenue=("monetary", "mean"),
                                                   revenue=("monetary", "sum")).reset_index()
    prof["revenue_share_pct"] = (100 * prof["revenue"] / tot).round(2)
    prof = prof.round(2).sort_values("avg_revenue", ascending=False)
    return {"status": "ok", "algorithm": "K-Means (k-means++, n_init=10, random_state=42) on standardised RFM "
            "features: Recency (days since last purchase), log(1+Frequency), log(1+Monetary).",
            "silhouette_by_k": sil, "chosen_k": chosen, "chosen_by": "user" if k else "highest silhouette score",
            "inertia": round(float(km.inertia_), 2), "profiles": prof.to_dict("records"),
            "naming_note": "Segment names are assigned after clustering by simple rules on the standardised centroids.",
            "points": df[["code", "name", "city", "recency_days", "frequency", "monetary", "cluster", "segment"]]
            .assign(monetary=lambda x: x["monetary"].round(0)).to_dict("records")}


def demand_trends() -> dict:
    df = _monthly_category()
    out = []
    for cat, g in df.groupby("category"):
        g = g.sort_values("period")
        last12 = g.tail(12)
        if len(last12) < 6:
            continue
        slope = float(np.polyfit(np.arange(len(last12)), last12["units"].astype(float), 1)[0])
        r6, p6 = g.tail(6)["units"].sum(), g.iloc[-12:-6]["units"].sum() if len(g) >= 12 else np.nan
        chg = float(100 * (r6 / p6 - 1)) if p6 and not np.isnan(p6) else None
        trend = "Rising" if chg is not None and chg > 5 else "Declining" if chg is not None and chg < -5 else "Stable"
        out.append({"category": cat, "units_last_6m": int(r6), "units_prior_6m": int(p6) if not np.isnan(p6) else None,
                    "change_pct": round(chg, 2) if chg is not None else None, "slope_units_per_month": round(slope, 2),
                    "trend": trend, "series": g[["period", "units"]].tail(18).to_dict("records")})
    out.sort(key=lambda r: -(r["change_pct"] or -999))
    return {"method": "Compares units sold in the latest 6 complete months with the 6 months before, plus the "
                      "least-squares slope over the last 12 months.", "categories": out}


def _monthly_category() -> pd.DataFrame:
    df = fetch_df("""SELECT d.Month_Label AS period, p.Category AS category, SUM(f.Quantity) AS units
        FROM Fact_Sales f JOIN Dim_Date d ON d.Date_ID = f.Date_ID JOIN Dim_Product p ON p.Product_ID = f.Product_ID
        GROUP BY d.Month_Label, p.Category""")
    df["units"] = df["units"].astype(float)
    last = fetch_one("SELECT MAX(d.Full_Date) AS m FROM Fact_Sales f JOIN Dim_Date d ON d.Date_ID = f.Date_ID")["m"]
    last = pd.Timestamp(last)
    if not last.is_month_end:
        df = df[df["period"] != last.strftime("%Y-%m")]
    return df


def inventory_risk(limit: int = 50, window_days: int = 180) -> dict:
    """Product-level risk (stock pooled across stores): store-level demand for an electronics SKU is too sparse
    (a few units a year) to estimate a reliable daily rate per store."""
    df = fetch_df(f"""SELECT p.Product_Code AS code, p.Product_Name AS product, p.Category AS category,
        p.Status AS status, COALESCE(su.Lead_Time_Days, 7) AS lead_days,
        SUM(i.Closing_Qty) AS on_hand, SUM(i.Stock_Value) AS stock_value, COUNT(*) AS stores_carrying,
        SUM(i.Closing_Qty = 0) AS stores_out, COALESCE(MAX(x.units_w), 0) AS units_window
        FROM Fact_Inventory_Snapshot i
        JOIN Dim_Product p ON p.Product_ID = i.Product_ID
        LEFT JOIN Dim_Supplier su ON su.Supplier_ID = p.Primary_Supplier_ID
        LEFT JOIN (SELECT f.Product_ID, SUM(f.Quantity) AS units_w FROM Fact_Sales f
                   JOIN Dim_Date d ON d.Date_ID = f.Date_ID
                   WHERE d.Full_Date > DATE_SUB((SELECT MAX(d2.Full_Date) FROM Fact_Sales f2
                                                 JOIN Dim_Date d2 ON d2.Date_ID = f2.Date_ID), INTERVAL {int(window_days)} DAY)
                   GROUP BY f.Product_ID) x ON x.Product_ID = i.Product_ID
        WHERE i.Date_ID = (SELECT MAX(Date_ID) FROM Fact_Inventory_Snapshot)
        GROUP BY p.Product_ID, p.Product_Code, p.Product_Name, p.Category, p.Status, su.Lead_Time_Days""")
    if df.empty:
        return {"status": "insufficient_data", "warning": "No inventory snapshot loaded."}
    for c in ("on_hand", "stock_value", "units_window", "stores_out", "stores_carrying"):
        df[c] = df[c].astype(float)
    df["daily_demand"] = df["units_window"] / float(window_days)
    df["days_of_cover"] = np.where(df["daily_demand"] > 0, df["on_hand"] / df["daily_demand"].replace(0, np.nan), np.nan)

    def level(r):
        if r.daily_demand > 0 and r.on_hand == 0:
            return "Critical"
        if r.daily_demand > 0 and r.days_of_cover < r.lead_days:
            return "High"
        if r.daily_demand > 0 and (r.days_of_cover < r.lead_days + 21 or r.stores_out >= r.stores_carrying / 2):
            return "Medium"
        if r.daily_demand == 0 and r.on_hand > 0:
            return "No sales in window"
        if r.on_hand == 0:
            return "Inactive (no stock, no demand)"
        return "Low"
    df["risk"] = df.apply(level, axis=1)
    order = ["Critical", "High", "Medium", "Low", "No sales in window", "Inactive (no stock, no demand)"]
    counts = df["risk"].value_counts().reindex(order).fillna(0).astype(int).to_dict()
    top = df[df["risk"].isin(["Critical", "High", "Medium", "No sales in window"])].copy()
    top["rank"] = top["risk"].map({k: i for i, k in enumerate(order)})
    top = top.sort_values(["rank", "days_of_cover", "stock_value"], ascending=[True, True, False]).head(limit)
    top["days_of_cover"] = top["days_of_cover"].round(1)
    top["daily_demand"] = top["daily_demand"].round(3)
    return {"status": "ok", "window_days": window_days,
            "method": f"Product level (stock pooled across stores). Days of cover = units on hand ÷ average daily units "
                      f"sold in the last {window_days} days. High = cover shorter than supplier lead time; Medium = "
                      f"cover within lead time + 21 days or half of carrying stores already out of stock.",
            "counts": counts,
            "idle_stock_value": round(float(df.loc[df["risk"] == "No sales in window", "stock_value"].sum()), 2),
            "items": top.drop(columns=["rank"]).replace({np.nan: None}).to_dict("records")}
