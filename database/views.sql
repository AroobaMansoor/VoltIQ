-- =====================================================================
-- Analytical views (safe to re-run)
-- =====================================================================

-- Star-schema flattened view: one row per sales line, joined to every
-- dimension.  All joins are many-to-one, so no measure is duplicated.
CREATE OR REPLACE VIEW vw_sales_star AS
SELECT  f.Sales_ID, f.Invoice_No, f.Line_No,
        d.Full_Date, d.Day, d.Month, d.Month_Name, d.Month_Label,
        d.Quarter, d.Quarter_Label, d.Year,
        p.Product_Code, p.Product_Name, p.Category, p.Brand,
        c.Customer_Code, c.Customer_Name, c.Gender, c.City AS Customer_City,
        s.Store_Code, s.Store_Name, s.City AS Store_City, s.Region AS Store_Region,
        f.Quantity, f.Unit_Price, f.Discount_Pct, f.Net_Unit_Price, f.Unit_Cost,
        f.Total_Sales, f.Total_Cost, f.Profit, f.Payment_Method
FROM Fact_Sales f
JOIN Dim_Date     d ON d.Date_ID     = f.Date_ID
JOIN Dim_Product  p ON p.Product_ID  = f.Product_ID
JOIN Dim_Customer c ON c.Customer_ID = f.Customer_ID
JOIN Dim_Store    s ON s.Store_ID    = f.Store_ID;

-- Snowflake path: attributes come from the normalised sub-dimensions.
CREATE OR REPLACE VIEW vw_sales_snowflake AS
SELECT  f.Sales_ID, d.Full_Date, d.Year, d.Quarter, d.Month,
        p.Product_Name, cat.Category_Name, br.Brand_Name,
        s.Store_Name, ci.City_Name, rg.Region_Name,
        f.Quantity, f.Total_Sales, f.Total_Cost, f.Profit
FROM Fact_Sales f
JOIN Dim_Date     d   ON d.Date_ID      = f.Date_ID
JOIN Dim_Product  p   ON p.Product_ID   = f.Product_ID
JOIN Dim_Category cat ON cat.Category_ID = p.Category_ID
JOIN Dim_Brand    br  ON br.Brand_ID    = p.Brand_ID
JOIN Dim_Store    s   ON s.Store_ID     = f.Store_ID
JOIN Dim_City     ci  ON ci.City_ID     = s.City_ID
JOIN Dim_Region   rg  ON rg.Region_ID   = ci.Region_ID;

CREATE OR REPLACE VIEW vw_monthly_sales AS
SELECT  d.Year, d.Month, d.Month_Label,
        COUNT(DISTINCT f.Invoice_No) AS Orders,
        SUM(f.Quantity)    AS Units,
        SUM(f.Total_Sales) AS Revenue,
        SUM(f.Total_Cost)  AS Cost,
        SUM(f.Profit)      AS Profit
FROM Fact_Sales f
JOIN Dim_Date d ON d.Date_ID = f.Date_ID
GROUP BY d.Year, d.Month, d.Month_Label;

-- Current stock = the latest month-end snapshot (semi-additive measure).
CREATE OR REPLACE VIEW vw_current_inventory AS
SELECT  i.Date_ID AS Snapshot_Date_ID, p.Product_ID, p.Product_Code, p.Product_Name,
        p.Category, p.Brand, s.Store_ID, s.Store_Code, s.Store_Name, s.City,
        i.Closing_Qty AS On_Hand, i.Reorder_Level, i.Unit_Cost, i.Stock_Value,
        CASE WHEN i.Closing_Qty = 0 THEN 'Out of Stock'
             WHEN i.Closing_Qty <= i.Reorder_Level THEN 'Low Stock'
             ELSE 'Healthy' END AS Stock_Status
FROM Fact_Inventory_Snapshot i
JOIN Dim_Product p ON p.Product_ID = i.Product_ID
JOIN Dim_Store   s ON s.Store_ID   = i.Store_ID
WHERE i.Date_ID = (SELECT MAX(Date_ID) FROM Fact_Inventory_Snapshot);
