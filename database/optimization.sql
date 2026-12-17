-- =====================================================================
-- Physical optimisation layer of the warehouse (safe to re-run).
-- 1. Composite / covering indexes for the most frequent OLAP access paths
-- 2. Agg_Sales_Monthly   : pre-aggregated summary (materialised) table
-- 3. Fact_Sales_Partitioned : Fact_Sales range-partitioned by year
--    (MySQL does not allow foreign keys on partitioned tables, so the
--     partitioned copy is a read-optimised replica refreshed by the ETL)
-- =====================================================================

DROP TABLE IF EXISTS Agg_Sales_Monthly;
CREATE TABLE Agg_Sales_Monthly (
    Year          SMALLINT NOT NULL,
    Month         TINYINT  NOT NULL,
    Month_Label   CHAR(7)  NOT NULL,
    Quarter_Label CHAR(7)  NOT NULL,
    Category      VARCHAR(60) NOT NULL,
    City          VARCHAR(60) NOT NULL,
    Region        VARCHAR(60) NOT NULL,
    Orders        INT NOT NULL,       -- distinct invoices inside this cell
    Units         INT NOT NULL,
    Revenue       DECIMAL(16,2) NOT NULL,
    Cost          DECIMAL(16,2) NOT NULL,
    Profit        DECIMAL(16,2) NOT NULL,
    Fact_Rows     INT NOT NULL,
    PRIMARY KEY (Year, Month, Category, City),
    INDEX ix_agg_category (Category),
    INDEX ix_agg_city (City)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

DROP TABLE IF EXISTS Fact_Sales_Partitioned;
CREATE TABLE Fact_Sales_Partitioned (
    Sales_ID     BIGINT NOT NULL,
    Date_ID      INT NOT NULL,
    Product_ID   INT NOT NULL,
    Customer_ID  INT NOT NULL,
    Store_ID     INT NOT NULL,
    Invoice_No   VARCHAR(20) NOT NULL,
    Quantity     INT NOT NULL,
    Total_Sales  DECIMAL(14,2) NOT NULL,
    Total_Cost   DECIMAL(14,2) NOT NULL,
    Profit       DECIMAL(14,2) NOT NULL,
    PRIMARY KEY (Sales_ID, Date_ID),
    INDEX ix_part_product (Product_ID),
    INDEX ix_part_store (Store_ID)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
PARTITION BY RANGE (Date_ID) (
    PARTITION p2023 VALUES LESS THAN (20240101),
    PARTITION p2024 VALUES LESS THAN (20250101),
    PARTITION p2025 VALUES LESS THAN (20260101),
    PARTITION p2026 VALUES LESS THAN (20270101),
    PARTITION pmax  VALUES LESS THAN MAXVALUE
);

DROP TABLE IF EXISTS opt_benchmark_results;
CREATE TABLE opt_benchmark_results (
    Result_ID    INT AUTO_INCREMENT PRIMARY KEY,
    Batch_ID     INT NOT NULL,
    Run_At       DATETIME NOT NULL,
    Stage        VARCHAR(30) NOT NULL,
    Name         VARCHAR(120) NOT NULL,
    Technique    VARCHAR(200) NOT NULL,
    Before_Value DOUBLE NOT NULL,
    After_Value  DOUBLE NOT NULL,
    Unit         VARCHAR(20) NOT NULL,
    Details_JSON LONGTEXT,
    INDEX ix_bench_batch (Batch_ID)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
