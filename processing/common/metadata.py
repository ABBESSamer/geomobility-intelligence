"""Dataset governance metadata model and JSON persistence utilities."""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from pathlib import Path
import re
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from processing.common.exceptions import MetadataError, VintageMismatchError

_HEX_LENGTH_BY_ALGO: dict[str, int] = {
    "md5": 32,
    "sha256": 64,
    "sha512": 128,
}
_HEX_PATTERN = re.compile(r"^[0-9a-f]+$")


class LicenseStatus(str, Enum):
    """Explicit verification state for dataset licensing."""

    VERIFIED = "verified"
    REQUIRES_VERIFICATION = "requires_verification"


class ValidationStatus(str, Enum):
    """Lifecycle validation status for an acquired dataset."""

    PENDING = "pending"
    PASSED = "passed"
    PASSED_WITH_WARNINGS = "passed_with_warnings"
    FAILED = "failed"


class LicenseInfo(BaseModel):
    """License and attribution metadata.

    Never invents a license: when licensing is uncertain, ``status`` remains
    ``requires_verification``.
    """

    model_config = ConfigDict(extra="forbid")

    status: LicenseStatus = LicenseStatus.REQUIRES_VERIFICATION
    name: str | None = None
    url: str | None = None
    attribution: str | None = None

    @model_validator(mode="after")
    def validate_verified_license_has_name(self) -> LicenseInfo:
        if self.status == LicenseStatus.VERIFIED and not (
            self.name and self.name.strip()
        ):
            raise ValueError(
                "A verified license must include a non-empty license name."
            )
        return self


class ProcessingEvent(BaseModel):
    """Single immutable audit entry in a dataset's processing history."""

    model_config = ConfigDict(extra="forbid")

    step: str = Field(..., min_length=1)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    status: str = Field(..., min_length=1)
    details: str | None = None

    @field_validator("timestamp")
    @classmethod
    def ensure_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class DatasetMetadata(BaseModel):
    """Canonical governance manifest generated for every acquired dataset."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0.0"
    dataset_name: str = Field(..., min_length=1)
    dataset_version: str = Field(..., min_length=1)
    source_key: Literal["gtfs", "osm", "insee", "ign", "other"]
    source_organization: str = Field(..., min_length=1)
    official_source_url: str = Field(..., min_length=1)
    download_url: str | None = None
    final_url: str | None = None

    downloaded_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    publication_date: date | None = None
    validity_start: date | None = None
    validity_end: date | None = None
    geographic_vintage: str | None = None

    file_name: str = Field(..., min_length=1)
    file_path: str = Field(..., min_length=1)
    file_format: str = Field(..., min_length=1)
    content_type: str | None = None
    file_size_bytes: int = Field(..., ge=0)
    checksum_algorithm: Literal["sha256", "sha512", "md5"] = "sha256"
    checksum: str = Field(..., min_length=32)

    license: LicenseInfo = Field(default_factory=LicenseInfo)
    geographic_coverage: str = Field(..., min_length=1)
    crs: str | None = None

    validation_status: ValidationStatus = ValidationStatus.PENDING
    processing_history: list[ProcessingEvent] = Field(default_factory=list)

    @field_validator("official_source_url", "download_url", "final_url")
    @classmethod
    def validate_source_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not (trimmed.startswith("https://") or trimmed.startswith("http://")):
            raise ValueError(
                "URL fields must start with 'https://' or 'http://'."
            )
        return trimmed

    @field_validator("downloaded_at")
    @classmethod
    def ensure_utc_downloaded_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @field_validator("file_path")
    @classmethod
    def normalize_posix_path(cls, value: str) -> str:
        return value.replace("\\", "/").strip()

    @field_validator("file_format")
    @classmethod
    def normalize_file_format(cls, value: str) -> str:
        return value.strip().lower().lstrip(".")

    @model_validator(mode="after")
    def validate_checksum_and_dates(self) -> DatasetMetadata:
        expected_len = _HEX_LENGTH_BY_ALGO[self.checksum_algorithm]
        normalized = self.checksum.strip().lower()
        if len(normalized) != expected_len or not _HEX_PATTERN.match(normalized):
            raise ValueError(
                f"Invalid {self.checksum_algorithm} checksum: expected "
                f"{expected_len} lowercase hexadecimal characters."
            )
        self.checksum = normalized

        if (
            self.validity_start is not None
            and self.validity_end is not None
            and self.validity_end < self.validity_start
        ):
            raise ValueError("validity_end cannot be earlier than validity_start.")
        return self

    def record_event(
        self,
        step: str,
        status: str,
        details: str | None = None,
    ) -> ProcessingEvent:
        """Append a timestamped event to the dataset's processing history."""
        event = ProcessingEvent(step=step, status=status, details=details)
        self.processing_history.append(event)
        return event


def save_metadata(metadata: DatasetMetadata, output_path: Path) -> Path:
    """Serialize a ``DatasetMetadata`` record as formatted UTF-8 JSON."""
    target = Path(output_path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(metadata.model_dump_json(indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        raise MetadataError(
            f"Failed to write metadata file '{target}': {exc}"
        ) from exc
    return target


def load_metadata(metadata_path: Path) -> DatasetMetadata:
    """Load and validate a ``DatasetMetadata`` record from a JSON file."""
    path = Path(metadata_path)
    if not path.is_file():
        raise MetadataError(f"Metadata file not found: '{path}'.")
    try:
        raw_json = path.read_text(encoding="utf-8")
        return DatasetMetadata.model_validate_json(raw_json)
    except (OSError, ValidationError) as exc:
        raise MetadataError(
            f"Failed to load metadata file '{path}': {exc}"
        ) from exc


def assert_matching_vintage(
    source_meta: DatasetMetadata,
    target_meta: DatasetMetadata,
) -> None:
    """Guard against silently joining datasets with mismatched geographic vintages."""
    if not source_meta.geographic_vintage or not target_meta.geographic_vintage:
        raise VintageMismatchError(
            source_dataset=source_meta.dataset_name,
            source_vintage=source_meta.geographic_vintage or "UNKNOWN",
            target_dataset=target_meta.dataset_name,
            target_vintage=target_meta.geographic_vintage or "UNKNOWN",
        )
    if source_meta.geographic_vintage != target_meta.geographic_vintage:
        raise VintageMismatchError(
            source_dataset=source_meta.dataset_name,
            source_vintage=source_meta.geographic_vintage,
            target_dataset=target_meta.dataset_name,
            target_vintage=target_meta.geographic_vintage,
        )
