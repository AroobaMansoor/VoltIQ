# Diagrams (Mermaid)

Paste any block into https://mermaid.live (or view on GitHub) to render / export as PNG or SVG.
The DW Architecture page of the app draws the same star and snowflake schemas live from `information_schema`.

## 1. Overall architecture

```mermaid
flowchart LR
  subgraph S[Operational data sources]
    A1[POS Sales CSV]
    A2[CRM Customers Excel]
    A3[Product Catalogue CSV]
    A4[Supplier CSV]
    A5[(Store Ops SQLite DB)]
    A6[Purchase Orders CSV]
    A7[Inventory Snapshots CSV]
  end
  S --> STG[(Staging area<br/>stg_* tables)]
  STG --> T[ETL Transform<br/>dedupe · impute · standardise<br/>FK validation · measures]
  T -->|valid| DW[(MySQL Data Warehouse<br/>star + snowflake)]
  T -->|invalid| Q[(etl_rejected_records)]
  DW --> OLAP[OLAP layer<br/>ROLAP SQL + Pandas cube]
  DW --> API[FastAPI REST]
  OLAP --> API
  API --> UI[React BI dashboards<br/>reports · SQL lab · ML]
```

## 2. Star schema

```mermaid
erDiagram
  Dim_Date ||--o{ Fact_Sales : Date_ID
  Dim_Product ||--o{ Fact_Sales : Product_ID
  Dim_Customer ||--o{ Fact_Sales : Customer_ID
  Dim_Store ||--o{ Fact_Sales : Store_ID
  Dim_Date ||--o{ Fact_Purchases : Order_Date_ID
  Dim_Product ||--o{ Fact_Purchases : Product_ID
  Dim_Supplier ||--o{ Fact_Purchases : Supplier_ID
  Dim_Store ||--o{ Fact_Purchases : Store_ID
  Dim_Date ||--o{ Fact_Inventory_Snapshot : Date_ID
  Dim_Product ||--o{ Fact_Inventory_Snapshot : Product_ID
  Dim_Store ||--o{ Fact_Inventory_Snapshot : Store_ID
  Fact_Sales {
    bigint Sales_ID PK
    varchar Invoice_No "degenerate dim"
    smallint Line_No
    int Date_ID FK
    int Product_ID FK
    int Customer_ID FK
    int Store_ID FK
    int Quantity
    decimal Unit_Price
    decimal Discount_Pct
    decimal Total_Sales
    decimal Total_Cost
    decimal Profit
  }
  Fact_Purchases {
    bigint Purchase_ID PK
    varchar PO_Number
    int Order_Date_ID FK
    int Received_Date_ID FK
    int Product_ID FK
    int Supplier_ID FK
    int Store_ID FK
    int Quantity
    decimal Total_Cost
  }
  Fact_Inventory_Snapshot {
    bigint Snapshot_ID PK
    int Date_ID FK
    int Product_ID FK
    int Store_ID FK
    int Opening_Qty
    int Received_Qty
    int Sold_Qty
    int Closing_Qty
    decimal Stock_Value
  }
  Dim_Date { int Date_ID PK date Full_Date int Day int Month int Quarter int Year }
  Dim_Product { int Product_ID PK varchar Product_Code varchar Product_Name varchar Category varchar Brand }
  Dim_Customer { int Customer_ID PK varchar Customer_Code varchar Customer_Name varchar Gender varchar City }
  Dim_Store { int Store_ID PK varchar Store_Code varchar Store_Name varchar City varchar Region }
  Dim_Supplier { int Supplier_ID PK varchar Supplier_Code varchar Supplier_Name }
```

## 3. Snowflake extension

```mermaid
erDiagram
  Dim_Category ||--o{ Dim_Product : Category_ID
  Dim_Brand ||--o{ Dim_Product : Brand_ID
  Dim_Supplier ||--o{ Dim_Product : Primary_Supplier_ID
  Dim_Region ||--o{ Dim_City : Region_ID
  Dim_City ||--o{ Dim_Store : City_ID
  Dim_City ||--o{ Dim_Customer : City_ID
  Dim_Product ||--o{ Fact_Sales : Product_ID
  Dim_Store ||--o{ Fact_Sales : Store_ID
  Dim_Customer ||--o{ Fact_Sales : Customer_ID
```

## 4. ETL flow

```mermaid
flowchart TB
  E[Extract: read file / DB → validate columns → stg_ table] --> D[Remove exact duplicates]
  D --> P[Parse 3 date formats · strip separators · cast types]
  P --> N[Normalise category / brand / gender / city · impute blanks]
  N --> V{Valid? FK exists, qty > 0, date valid, stock balances}
  V -- no --> R[(Quarantine with reason)]
  V -- yes --> K[Remove natural-key duplicates · compute Total_Sales, Total_Cost, Profit]
  K --> H{File hash already loaded? incremental mode}
  H -- yes --> S[Skip load]
  H -- no --> L[UPSERT dimensions → INSERT IGNORE facts → refresh views]
```

## 5. OLAP cube

```mermaid
flowchart LR
  T[Time: Day → Month → Quarter → Year] --- C((Sales Cube<br/>Sales · Quantity · Profit · Cost · Orders))
  P[Product: Product → Brand → Category] --- C
  L[Location: Store → City → Region] --- C
```
