"""Configuration models and loader for the Data Acquisition Engine."""

from __future__ import annotations

import os
from pathlib import Path
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
import yaml

from processing.common.exceptions import ConfigurationError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STUDY_AREA_CONFIG_PATH = (
    PROJECT_ROOT / "processing" / "config" / "study_area.yaml"
)
VALID_SOURCE_KEYS = frozenset({"gtfs", "osm", "insee", "ign", "other"})
_EPSG_PATTERN = re.compile(r"^EPSG:\d+$")
_VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


class ReferenceBoundsWGS84(BaseModel):
    """Approximate WGS84 envelope used strictly for informational QA statistics.

    Never used for spatial clipping or as a substitute for an authoritative
    territorial boundary polygon.
    """

    model_config = ConfigDict(extra="forbid")

    min_lon: float = Field(..., ge=-180.0, le=180.0)
    min_lat: float = Field(..., ge=-90.0, le=90.0)
    max_lon: float = Field(..., ge=-180.0, le=180.0)
    max_lat: float = Field(..., ge=-90.0, le=90.0)

    def contains(self, lat: float, lon: float) -> bool:
        """Return True if a WGS84 point falls within the reference envelope."""
        return (
            self.min_lat <= lat <= self.max_lat
            and self.min_lon <= lon <= self.max_lon
        )


class StudyAreaConfig(BaseModel):
    """Territorial scope and CRS conventions for data acquisition."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1)
    code: str = Field(..., min_length=1)
    region: str = Field(..., min_length=1)
    country: str = Field(..., min_length=1)
    departments: list[str] = Field(..., min_length=1)
    reference_geographic_vintage: str = Field(..., min_length=4)
    analysis_crs: str = "EPSG:2154"
    storage_crs: str = "EPSG:4326"
    boundary_file: Path | None = None
    allow_bbox_fallback: bool = False
    reference_bounds_wgs84: ReferenceBoundsWGS84 | None = None

    @field_validator("departments")
    @classmethod
    def validate_departments(cls, value: list[str]) -> list[str]:
        cleaned = [dept.strip() for dept in value if dept.strip()]
        if not cleaned:
            raise ValueError("departments must contain at least one department code.")
        return cleaned

    @field_validator("analysis_crs", "storage_crs")
    @classmethod
    def validate_epsg_code(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not _EPSG_PATTERN.match(normalized):
            raise ValueError(
                f"CRS must follow 'EPSG:<code_number>' format; received '{value}'."
            )
        return normalized


class HttpClientConfig(BaseModel):
    """HTTP client timeout, retry, and streaming parameters."""

    model_config = ConfigDict(extra="forbid")

    timeout_seconds: float = Field(default=60.0, gt=0)
    connect_timeout_seconds: float = Field(default=15.0, gt=0)
    max_retries: int = Field(default=3, ge=0, le=10)
    backoff_factor_seconds: float = Field(default=1.5, ge=0)
    chunk_size_bytes: int = Field(default=65536, ge=1024)
    user_agent: str = Field(
        default="GeoMobilityIntelligence/0.1.0",
        min_length=1,
    )


class DataPaths(BaseModel):
    """Resolved local directory paths for the 3-tier data layout + metadata."""

    model_config = ConfigDict(extra="forbid")

    root: Path

    @property
    def raw_dir(self) -> Path:
        return self.root / "raw"

    @property
    def interim_dir(self) -> Path:
        return self.root / "interim"

    @property
    def processed_dir(self) -> Path:
        return self.root / "processed"

    @property
    def metadata_dir(self) -> Path:
        return self.root / "metadata"

    def raw_source_dir(self, source_key: str) -> Path:
        """Return the immutable raw subdirectory for a known data source."""
        normalized = source_key.strip().lower()
        if normalized not in VALID_SOURCE_KEYS:
            raise ConfigurationError(
                f"Unknown source key '{source_key}'. "
                f"Expected one of: {sorted(VALID_SOURCE_KEYS)}."
            )
        return self.raw_dir / normalized

    def ensure_directories(self) -> None:
        """Create standard data directories if they do not exist."""
        for directory in (
            self.raw_dir / "gtfs",
            self.raw_dir / "osm",
            self.raw_dir / "insee",
            self.raw_dir / "ign",
            self.interim_dir,
            self.processed_dir,
            self.metadata_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


class AcquisitionConfig(BaseModel):
    """Top-level configuration object for the Data Acquisition Engine."""

    model_config = ConfigDict(extra="forbid")

    project_root: Path = PROJECT_ROOT
    data_paths: DataPaths
    study_area: StudyAreaConfig
    http: HttpClientConfig = Field(default_factory=HttpClientConfig)
    log_level: str = "INFO"

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in _VALID_LOG_LEVELS:
            raise ValueError(
                f"Invalid log_level '{value}'. Expected one of: {sorted(_VALID_LOG_LEVELS)}."
            )
        return normalized

    def resolve_boundary_file(self, *, must_exist: bool = True) -> Path:
        """Resolve the authoritative study-area boundary path without bbox fallback.

        Raises ``ConfigurationError`` when ``boundary_file`` is unset or absent
        on disk so downstream acquisitions (e.g., OSM) never fall back silently
        to a bounding box.
        """
        if self.study_area.boundary_file is None:
            raise ConfigurationError(
                "Authoritative study_area.boundary_file is not configured "
                "(allow_bbox_fallback is disabled)."
            )
        candidate = self.study_area.boundary_file
        resolved = (
            candidate
            if candidate.is_absolute()
            else (self.project_root / candidate)
        ).resolve()
        if must_exist and not resolved.is_file():
            raise ConfigurationError(
                f"Authoritative study-area boundary file not found: '{resolved}'. "
                "Acquire IGN boundaries first (bounding-box fallback is disabled)."
            )
        return resolved


def load_acquisition_config(
    config_path: Path | None = None,
    *,
    data_root: Path | None = None,
    project_root: Path | None = None,
) -> AcquisitionConfig:
    """Load and validate acquisition configuration from YAML and environment overrides.

    Environment overrides:
    - ``GEOMOBILITY_CONFIG_FILE``: Override path to the YAML configuration file.
    - ``GEOMOBILITY_DATA_DIR``: Override local data root directory.
    - ``GEOMOBILITY_LOG_LEVEL``: Override engine logging level.
    """
    resolved_project_root = (project_root or PROJECT_ROOT).resolve()

    env_config_file = os.getenv("GEOMOBILITY_CONFIG_FILE")
    resolved_config_path = (
        config_path
        if config_path is not None
        else (Path(env_config_file) if env_config_file else DEFAULT_STUDY_AREA_CONFIG_PATH)
    )

    if not resolved_config_path.exists():
        raise ConfigurationError(
            f"Configuration file not found: '{resolved_config_path}'."
        )

    try:
        raw_text = resolved_config_path.read_text(encoding="utf-8")
        raw_payload = yaml.safe_load(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(
            f"Unable to read YAML configuration '{resolved_config_path}': {exc}"
        ) from exc

    if not isinstance(raw_payload, dict):
        raise ConfigurationError(
            f"Configuration file '{resolved_config_path}' must contain a YAML mapping."
        )

    env_data_dir = os.getenv("GEOMOBILITY_DATA_DIR")
    resolved_data_root = (
        data_root
        if data_root is not None
        else (
            Path(env_data_dir)
            if env_data_dir
            else resolved_project_root / "data"
        )
    ).resolve()

    log_level = os.getenv("GEOMOBILITY_LOG_LEVEL", "INFO")

    try:
        return AcquisitionConfig(
            project_root=resolved_project_root,
            data_paths=DataPaths(root=resolved_data_root),
            study_area=StudyAreaConfig.model_validate(raw_payload.get("study_area")),
            http=HttpClientConfig.model_validate(raw_payload.get("http") or {}),
            log_level=log_level,
        )
    except ValidationError as exc:
        raise ConfigurationError(
            f"Invalid configuration in '{resolved_config_path}': {exc}"
        ) from exc
