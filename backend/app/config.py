"""Application configuration loaded from environment variables and root .env."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE_PATH = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """Typed application settings."""

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE_PATH),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "GeoMobility Intelligence"
    app_env: str = "development"

    postgres_host: str = "localhost"
    postgres_port: int = 5433
    postgres_db: str = "geomobility"
    postgres_user: str = "geoapp"
    postgres_password: SecretStr

    backend_port: int = 8000
    frontend_port: int = 5173

    @property
    def database_url(self) -> URL:
        """Build a SQLAlchemy connection URL without exposing credentials in logs."""
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )

    @property
    def cors_origins(self) -> list[str]:
        """Allowed local frontend origins for development."""
        return [
            f"http://localhost:{self.frontend_port}",
            f"http://127.0.0.1:{self.frontend_port}",
        ]


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
