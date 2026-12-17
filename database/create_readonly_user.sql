-- Optional hardening: a least-privilege account for the BI API.
-- The ETL needs write access (use your normal DW user for it);
-- the dashboards / SQL Lab only need SELECT.
CREATE USER IF NOT EXISTS 'dw_reader'@'localhost' IDENTIFIED BY 'change_me';
GRANT SELECT ON retail_dw.* TO 'dw_reader'@'localhost';
FLUSH PRIVILEGES;
