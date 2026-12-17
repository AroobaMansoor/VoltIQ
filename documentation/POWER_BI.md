# Optional: Power BI on the same warehouse

The React dashboards are the primary BI layer. If your instructor also wants Power BI, connect it to the
same MySQL views — no extra ETL is needed.

1. Install **MySQL Connector/NET** (required by Power BI Desktop for MySQL).
2. Power BI Desktop → *Get data* → *MySQL database* → server `localhost`, database `retail_dw`.
   Use the read-only account from `database/create_readonly_user.sql`.
3. Select either
   * the **views** `vw_sales_star`, `vw_monthly_sales`, `vw_current_inventory` (simplest), or
   * the **tables** `Fact_Sales`, `Dim_Date`, `Dim_Product`, `Dim_Customer`, `Dim_Store` and let Power BI detect
     the relationships (Model view shows the same star schema).
4. Mark `Dim_Date` as the date table (`Full_Date`).
5. Suggested measures (DAX):

```DAX
Revenue      = SUM ( Fact_Sales[Total_Sales] )
Profit       = SUM ( Fact_Sales[Profit] )
Margin %     = DIVIDE ( [Profit], [Revenue] )
Orders       = DISTINCTCOUNT ( Fact_Sales[Invoice_No] )
AOV          = DIVIDE ( [Revenue], [Orders] )
Revenue YoY% = VAR py = CALCULATE ( [Revenue], SAMEPERIODLASTYEAR ( Dim_Date[Full_Date] ) )
               RETURN DIVIDE ( [Revenue] - py, py )
```

6. A matrix visual with Category on rows, City on columns and Year as a slicer demonstrates slice, dice,
   pivot and drill-down (use the Date hierarchy Year → Quarter → Month → Day).
