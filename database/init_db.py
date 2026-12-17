"""Create the database and apply schema.sql + views.sql (drops existing warehouse tables).

    python -m database.init_db
"""
from backend.app.db import init_database

if __name__ == "__main__":
    init_database(drop=True)
    print("retail_dw schema created (12 tables + 4 views).")
