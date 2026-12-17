-- Refreshed by the ETL after every successful load (incremental-safe: full rebuild).

-- (The covering index ix_sales_date_product_store is created by etl/pipeline.py
--  only if it is missing, because MySQL 8 has no CREATE INDEX IF NOT EXISTS.)

TRUNCATE TABLE Agg_Sales_Monthly;

INSERT INTO Agg_Sales_Monthly
SELECT d.Year, d.Month, d.Month_Label, d.Quarter_Label, p.Category, s.City, s.Region,
       COUNT(DISTINCT f.Invoice_No), SUM(f.Quantity), SUM(f.Total_Sales), SUM(f.Total_Cost), SUM(f.Profit), COUNT(*)
FROM Fact_Sales f
JOIN Dim_Date d    ON d.Date_ID = f.Date_ID
JOIN Dim_Product p ON p.Product_ID = f.Product_ID
JOIN Dim_Store s   ON s.Store_ID = f.Store_ID
GROUP BY d.Year, d.Month, d.Month_Label, d.Quarter_Label, p.Category, s.City, s.Region;

TRUNCATE TABLE Fact_Sales_Partitioned;

INSERT INTO Fact_Sales_Partitioned
SELECT Sales_ID, Date_ID, Product_ID, Customer_ID, Store_ID, Invoice_No, Quantity, Total_Sales, Total_Cost, Profit
FROM Fact_Sales;

ANALYZE TABLE Fact_Sales, Agg_Sales_Monthly, Fact_Sales_Partitioned;
