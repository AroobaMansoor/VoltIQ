"""Central configuration — every value comes from environment variables (.env).

Database credentials are NEVER hard-coded; copy `.env.example` to `.env`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")


def _env(name: str, default: str | None = None, required: bool = False) -> str:
    val = os.getenv(name, default)
    if required and (val is None or val == ""):
        raise RuntimeError(f"Missing required environment variable {name}. Copy .env.example to .env and fill it in.")
    return val or ""


@dataclass(frozen=True)
class Settings:
    db_host: str = field(default_factory=lambda: _env("DB_HOST", "127.0.0.1"))
    db_port: int = field(default_factory=lambda: int(_env("DB_PORT", "3306")))
    db_user: str = field(default_factory=lambda: _env("DB_USER", required=True))
    db_password: str = field(default_factory=lambda: _env("DB_PASSWORD", ""))
    db_name: str = field(default_factory=lambda: _env("DB_NAME", "retail_dw"))
    raw_data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / _env("RAW_DATA_DIR", "datasets/raw"))
    log_dir: Path = field(default_factory=lambda: PROJECT_ROOT / _env("LOG_DIR", "logs"))
    cors_origins: tuple[str, ...] = field(default_factory=lambda: tuple(
        o.strip() for o in _env("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()))
    sql_lab_timeout_ms: int = field(default_factory=lambda: int(_env("SQL_LAB_TIMEOUT_MS", "5000")))
    sql_lab_max_rows: int = field(default_factory=lambda: int(_env("SQL_LAB_MAX_ROWS", "1000")))

    def url(self, database: str | None = None) -> str:
        from urllib.parse import quote_plus
        db = self.db_name if database is None else database
        return (f"mysql+pymysql://{quote_plus(self.db_user)}:{quote_plus(self.db_password)}"
                f"@{self.db_host}:{self.db_port}/{db}?charset=utf8mb4")


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings() -> None:
    """Used by tests after changing env vars."""
    global _settings
    _settings = None
