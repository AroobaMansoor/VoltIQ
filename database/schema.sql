-- =====================================================================
-- Electronics Retail Data Warehouse  —  MySQL 8 / MariaDB 10.6+ schema
-- Database: retail_dw
-- Design: Kimball dimensional model.
--   * Star schema   : Fact tables -> denormalised Dim_* tables
--   * Snowflake view: Dim_Product -> Dim_Category / Dim_Brand,
--                     Dim_Store & Dim_Customer -> Dim_City -> Dim_Region
-- All keys named *_ID follow the naming used in the course brief.
-- Surrogate keys are INT; source/natural keys are kept as *_Code.
-- =====================================================================

SET FOREIGN_KEY_CHECKS = 0;

DROP VIEW IF EXISTS vw_sales_star;
DROP VIEW IF EXISTS vw_sales_snowflake;
DROP VIEW IF EXISTS vw_monthly_sales;
DROP VIEW IF EXISTS vw_current_inventory;

DROP TABLE IF EXISTS Fact_Sales;
DROP TABLE IF EXISTS Fact_Purchases;
DROP TABLE IF EXISTS Fact_Inventory_Snapshot;
DROP TABLE IF EXISTS Dim_Product;
DROP TABLE IF EXISTS Dim_Customer;
DROP TABLE IF EXISTS Dim_Store;
DROP TABLE IF EXISTS Dim_Supplier;
DROP TABLE IF EXISTS Dim_Date;
DROP TABLE IF EXISTS Dim_Category;
DROP TABLE IF EXISTS Dim_Brand;
DROP TABLE IF EXISTS Dim_City;
DROP TABLE IF EXISTS Dim_Region;
DROP TABLE IF EXISTS etl_rejected_records;
DROP TABLE IF EXISTS etl_step_log;
DROP TABLE IF EXISTS etl_file_registry;
DROP TABLE IF EXISTS etl_run_log;

SET FOREIGN_KEY_CHECKS = 1;

-- ---------------------------------------------------------------------
-- Snowflake (normalised) sub-dimensions
-- ---------------------------------------------------------------------
CREATE TABLE Dim_Region (
    Region_ID     INT AUTO_INCREMENT PRIMARY KEY,
    Region_Name   VARCHAR(60) NOT NULL,
    CONSTRAINT uq_region_name UNIQUE (Region_Name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE Dim_City (
    City_ID       INT AUTO_INCREMENT PRIMARY KEY,
    City_Name     VARCHAR(60) NOT NULL,
    Region_ID     INT NOT NULL,
    CONSTRAINT uq_city_name UNIQUE (City_Name),
    CONSTRAINT fk_city_region FOREIGN KEY (Region_ID) REFERENCES Dim_Region(Region_ID)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE Dim_Category (
    Category_ID   INT AUTO_INCREMENT PRIMARY KEY,
    Category_Name VARCHAR(60) NOT NULL,
    CONSTRAINT uq_category_name UNIQUE (Category_Name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE Dim_Brand (
    Brand_ID      INT AUTO_INCREMENT PRIMARY KEY,
    Brand_Name    VARCHAR(60) NOT NULL,
    CONSTRAINT uq_brand_name UNIQUE (Brand_Name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------------
-- Conformed dimensions (star schema, denormalised attributes)
-- ---------------------------------------------------------------------
CREATE TABLE Dim_Date (
    Date_ID        INT PRIMARY KEY,               -- smart key YYYYMMDD
    Full_Date      DATE NOT NULL,
    Day            TINYINT NOT NULL,              -- day of month
    Day_Name       VARCHAR(10) NOT NULL,
    Day_Of_Week    TINYINT NOT NULL,              -- 1 = Monday
    Week_Of_Year   TINYINT NOT NULL,
    Month          TINYINT NOT NULL,
    Month_Name     VARCHAR(10) NOT NULL,
    Month_Label    CHAR(7) NOT NULL,              -- 2026-01 (YEAR_MONTH is reserved)
    Quarter        TINYINT NOT NULL,
    Quarter_Label  CHAR(7) NOT NULL,              -- 2026-Q1
    Year           SMALLINT NOT NULL,
    Is_Weekend     TINYINT(1) NOT NULL,
    Is_Month_End   TINYINT(1) NOT NULL,
    CONSTRAINT uq_full_date UNIQUE (Full_Date),
    INDEX ix_date_year_month (Year, Month),
    INDEX ix_date_year_quarter (Year, Quarter)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE Dim_Supplier (
    Supplier_ID     INT AUTO_INCREMENT PRIMARY KEY,
    Supplier_Code   VARCHAR(10) NOT NULL,
    Supplier_Name   VARCHAR(120) NOT NULL,
    Country         VARCHAR(60),
    City            VARCHAR(60),
    Contact_Email   VARCHAR(120),
    Phone           VARCHAR(30),
    Lead_Time_Days  SMALLINT,
    Payment_Terms   VARCHAR(30),
    CONSTRAINT uq_supplier_code UNIQUE (Supplier_Code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE Dim_Product (
    Product_ID      INT AUTO_INCREMENT PRIMARY KEY,
    Product_Code    VARCHAR(20) NOT NULL,          -- natural key from catalog
    Product_Name    VARCHAR(150) NOT NULL,
    Category        VARCHAR(60) NOT NULL,          -- denormalised (star)
    Brand           VARCHAR(60) NOT NULL,          -- denormalised (star)
    Category_ID     INT NOT NULL,                  -- snowflake link
    Brand_ID        INT NOT NULL,                  -- snowflake link
    Standard_Cost   DECIMAL(12,2) NOT NULL,
    List_Price      DECIMAL(12,2) NOT NULL,
    Reorder_Level   INT NOT NULL,
    Primary_Supplier_ID INT,
    Launch_Date     DATE,
    Status          VARCHAR(15) NOT NULL DEFAULT 'Active',
    CONSTRAINT uq_product_code UNIQUE (Product_Code),
    CONSTRAINT fk_product_category FOREIGN KEY (Category_ID) REFERENCES Dim_Category(Category_ID),
    CONSTRAINT fk_product_brand    FOREIGN KEY (Brand_ID)    REFERENCES Dim_Brand(Brand_ID),
    CONSTRAINT fk_product_supplier FOREIGN KEY (Primary_Supplier_ID) REFERENCES Dim_Supplier(Supplier_ID),
    INDEX ix_product_category (Category),
    INDEX ix_product_brand (Brand)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE Dim_Customer (
    Customer_ID     INT AUTO_INCREMENT PRIMARY KEY,
    Customer_Code   VARCHAR(12) NOT NULL,
    Customer_Name   VARCHAR(120) NOT NULL,
    Gender          VARCHAR(10) NOT NULL,
    City            VARCHAR(60) NOT NULL,
    Region          VARCHAR(60) NOT NULL,
    City_ID         INT,
    Customer_Type   VARCHAR(20) NOT NULL,
    Email           VARCHAR(120),
    Phone           VARCHAR(30),
    Signup_Date     DATE,
    CONSTRAINT uq_customer_code UNIQUE (Customer_Code),
    CONSTRAINT fk_customer_city FOREIGN KEY (City_ID) REFERENCES Dim_City(City_ID),
    INDEX ix_customer_city (City)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE Dim_Store (
    Store_ID        INT AUTO_INCREMENT PRIMARY KEY,
    Store_Code      VARCHAR(10) NOT NULL,
    Store_Name      VARCHAR(120) NOT NULL,
    Store_Type      VARCHAR(30),
    City            VARCHAR(60) NOT NULL,
    Region          VARCHAR(60) NOT NULL,
    City_ID         INT NOT NULL,
    Opened_Date     DATE,
    Area_Sqft       INT,
    CONSTRAINT uq_store_code UNIQUE (Store_Code),
    CONSTRAINT fk_store_city FOREIGN KEY (City_ID) REFERENCES Dim_City(City_ID),
    INDEX ix_store_city (City)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------------
-- FACT_SALES   grain: ONE ROW PER INVOICE LINE (invoice x product)
-- ---------------------------------------------------------------------
CREATE TABLE Fact_Sales (
    Sales_ID        BIGINT AUTO_INCREMENT PRIMARY KEY,
    Invoice_No      VARCHAR(20) NOT NULL,          -- degenerate dimension
    Line_No         SMALLINT NOT NULL,
    Date_ID         INT NOT NULL,
    Product_ID      INT NOT NULL,
    Customer_ID     INT NOT NULL,
    Store_ID        INT NOT NULL,
    Quantity        INT NOT NULL,
    Unit_Price      DECIMAL(12,2) NOT NULL,        -- list price at time of sale
    Discount_Pct    DECIMAL(5,2) NOT NULL DEFAULT 0,
    Net_Unit_Price  DECIMAL(12,2) NOT NULL,        -- after discount
    Unit_Cost       DECIMAL(12,2) NOT NULL,        -- standard cost
    Total_Sales     DECIMAL(14,2) NOT NULL,        -- Quantity * Net_Unit_Price
    Total_Cost      DECIMAL(14,2) NOT NULL,        -- Quantity * Unit_Cost
    Profit          DECIMAL(14,2) NOT NULL,        -- Total_Sales - Total_Cost
    Payment_Method  VARCHAR(20) NOT NULL,
    ETL_Run_ID      INT,
    CONSTRAINT uq_sales_invoice_line UNIQUE (Invoice_No, Line_No),
    CONSTRAINT fk_sales_date     FOREIGN KEY (Date_ID)     REFERENCES Dim_Date(Date_ID),
    CONSTRAINT fk_sales_product  FOREIGN KEY (Product_ID)  REFERENCES Dim_Product(Product_ID),
    CONSTRAINT fk_sales_customer FOREIGN KEY (Customer_ID) REFERENCES Dim_Customer(Customer_ID),
    CONSTRAINT fk_sales_store    FOREIGN KEY (Store_ID)    REFERENCES Dim_Store(Store_ID),
    INDEX ix_sales_date (Date_ID),
    INDEX ix_sales_product (Product_ID),
    INDEX ix_sales_customer (Customer_ID),
    INDEX ix_sales_store (Store_ID)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------------
-- FACT_PURCHASES   grain: ONE ROW PER PURCHASE-ORDER LINE
--                  (PO x product, delivered to one store by one supplier)
-- ---------------------------------------------------------------------
CREATE TABLE Fact_Purchases (
    Purchase_ID       BIGINT AUTO_INCREMENT PRIMARY KEY,
    PO_Number         VARCHAR(20) NOT NULL,
    PO_Line           SMALLINT NOT NULL,
    Order_Date_ID     INT NOT NULL,
    Received_Date_ID  INT NULL,                    -- NULL = still in transit
    Product_ID        INT NOT NULL,
    Supplier_ID       INT NOT NULL,
    Store_ID          INT NOT NULL,
    Quantity          INT NOT NULL,
    Unit_Cost         DECIMAL(12,2) NOT NULL,
    Total_Cost        DECIMAL(14,2) NOT NULL,
    Lead_Time_Days    SMALLINT NULL,
    PO_Status         VARCHAR(12) NOT NULL,        -- Received / Open
    ETL_Run_ID        INT,
    CONSTRAINT uq_purchase_po_line UNIQUE (PO_Number, PO_Line),
    CONSTRAINT fk_pur_order_date FOREIGN KEY (Order_Date_ID)    REFERENCES Dim_Date(Date_ID),
    CONSTRAINT fk_pur_recv_date  FOREIGN KEY (Received_Date_ID) REFERENCES Dim_Date(Date_ID),
    CONSTRAINT fk_pur_product    FOREIGN KEY (Product_ID)       REFERENCES Dim_Product(Product_ID),
    CONSTRAINT fk_pur_supplier   FOREIGN KEY (Supplier_ID)      REFERENCES Dim_Supplier(Supplier_ID),
    CONSTRAINT fk_pur_store      FOREIGN KEY (Store_ID)         REFERENCES Dim_Store(Store_ID),
    INDEX ix_pur_order_date (Order_Date_ID),
    INDEX ix_pur_supplier (Supplier_ID),
    INDEX ix_pur_product (Product_ID)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------------
-- FACT_INVENTORY_SNAPSHOT  grain: ONE ROW PER PRODUCT x STORE x MONTH-END
-- Periodic snapshot (semi-additive: quantities must NOT be summed across
-- time; use the latest snapshot for "current stock").
-- Closing_Qty = Opening_Qty + Received_Qty - Sold_Qty
-- ---------------------------------------------------------------------
CREATE TABLE Fact_Inventory_Snapshot (
    Snapshot_ID     BIGINT AUTO_INCREMENT PRIMARY KEY,
    Date_ID         INT NOT NULL,                  -- month-end date
    Product_ID      INT NOT NULL,
    Store_ID        INT NOT NULL,
    Opening_Qty     INT NOT NULL,
    Received_Qty    INT NOT NULL,
    Sold_Qty        INT NOT NULL,
    Closing_Qty     INT NOT NULL,
    Reorder_Level   INT NOT NULL,
    Unit_Cost       DECIMAL(12,2) NOT NULL,
    Stock_Value     DECIMAL(16,2) NOT NULL,        -- Closing_Qty * Unit_Cost
    ETL_Run_ID      INT,
    CONSTRAINT uq_inv_snapshot UNIQUE (Date_ID, Product_ID, Store_ID),
    CONSTRAINT fk_inv_date    FOREIGN KEY (Date_ID)    REFERENCES Dim_Date(Date_ID),
    CONSTRAINT fk_inv_product FOREIGN KEY (Product_ID) REFERENCES Dim_Product(Product_ID),
    CONSTRAINT fk_inv_store   FOREIGN KEY (Store_ID)   REFERENCES Dim_Store(Store_ID),
    INDEX ix_inv_product (Product_ID),
    INDEX ix_inv_store (Store_ID)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------------
-- ETL metadata / audit tables
-- ---------------------------------------------------------------------
CREATE TABLE etl_run_log (
    Run_ID         INT AUTO_INCREMENT PRIMARY KEY,
    Started_At     DATETIME NOT NULL,
    Finished_At    DATETIME NULL,
    Status         VARCHAR(15) NOT NULL,           -- RUNNING / SUCCESS / FAILED
    Mode           VARCHAR(15) NOT NULL,           -- incremental / full
    Triggered_By   VARCHAR(30) NOT NULL,
    Summary_JSON   LONGTEXT,
    Error_Message  TEXT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE etl_step_log (
    Step_ID        INT AUTO_INCREMENT PRIMARY KEY,
    Run_ID         INT NOT NULL,
    Logged_At      DATETIME NOT NULL,
    Phase          VARCHAR(12) NOT NULL,           -- EXTRACT / TRANSFORM / LOAD
    Source         VARCHAR(40) NOT NULL,
    Level          VARCHAR(8) NOT NULL,
    Message        TEXT NOT NULL,
    Records        INT NULL,
    INDEX ix_step_run (Run_ID),
    CONSTRAINT fk_step_run FOREIGN KEY (Run_ID) REFERENCES etl_run_log(Run_ID) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE etl_rejected_records (
    Reject_ID      BIGINT AUTO_INCREMENT PRIMARY KEY,
    Run_ID         INT NOT NULL,
    Source         VARCHAR(40) NOT NULL,
    Source_Row     INT,
    Reason         VARCHAR(200) NOT NULL,
    Record_JSON    TEXT,
    INDEX ix_rej_run (Run_ID),
    CONSTRAINT fk_rej_run FOREIGN KEY (Run_ID) REFERENCES etl_run_log(Run_ID) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE etl_file_registry (
    Registry_ID    INT AUTO_INCREMENT PRIMARY KEY,
    Source         VARCHAR(40) NOT NULL,
    File_Name      VARCHAR(200) NOT NULL,
    File_Hash      CHAR(64) NOT NULL,
    Row_Count      INT,
    Run_ID         INT NOT NULL,
    Loaded_At      DATETIME NOT NULL,
    INDEX ix_registry_source (Source, File_Hash)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
