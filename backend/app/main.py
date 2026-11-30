"""FastAPI entry point for the GeoMobility Intelligence backend."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.database import check_database_health, engine

logger = logging.getLogger(__name__)
settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Manage application lifecycle resources."""
    yield
    engine.dispose()


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="Geospatial Urban Mobility and Accessibility Intelligence API",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", tags=["root"])
def read_root() -> dict[str, str]:
    """Basic API metadata endpoint."""
    return {
        "service": settings.app_name,
        "environment": settings.app_env,
        "version": app.version,
        "status": "running",
        "docs": "/docs",
    }


@app.get("/api/v1/health", tags=["health"])
def health_check() -> dict[str, str]:
    """Application liveness health check."""
    return {
        "status": "ok",
        "service": settings.app_name,
        "environment": settings.app_env,
    }


@app.get("/api/v1/health/database", tags=["health"])
def database_health_check() -> dict[str, object]:
    """Verify live PostgreSQL and PostGIS connectivity without exposing secrets."""
    try:
        return check_database_health()
    except SQLAlchemyError:
        logger.exception("Database health check failed.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "error",
                "database": "unavailable",
                "message": "Spatial database connection failed.",
            },
        ) from None
