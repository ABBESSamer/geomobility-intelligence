"""Database engine setup and spatial database health diagnostics."""

from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.config import get_settings

settings = get_settings()

engine: Engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    connect_args={"connect_timeout": 5},
)


def check_database_health() -> dict[str, Any]:
    """Verify PostgreSQL connectivity and PostGIS extension availability."""
    with engine.connect() as connection:
        pg_version = connection.execute(text("SELECT version();")).scalar_one()
        postgis_version = connection.execute(
            text("SELECT PostGIS_Full_Version();")
        ).scalar_one()

    return {
        "status": "ok",
        "database": "connected",
        "postgresql_version": pg_version,
        "postgis_enabled": True,
        "postgis_version": postgis_version,
    }
