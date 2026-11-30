"""Lightweight source-ingestor contract shared by Phase 1.2+ data sources."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from processing.common.config import AcquisitionConfig
from processing.common.metadata import DatasetMetadata
from processing.validation.models import ValidationReport

SourceKey = Literal["gtfs", "osm", "insee", "ign", "other"]


@dataclass(frozen=True)
class AcquisitionResult:
    """Standardized return value from any source-specific ingestor."""

    artifact_path: Path
    metadata_path: Path
    metadata: DatasetMetadata
    validation_report: ValidationReport


class BaseSourceIngestor(ABC):
    """Minimal contract implemented by source-specific ingestors (GTFS, OSM, INSEE, IGN)."""

    source_key: SourceKey

    def __init__(self, config: AcquisitionConfig) -> None:
        self.config = config

    @property
    def raw_dir(self) -> Path:
        """Return the immutable raw storage directory for this source."""
        return self.config.data_paths.raw_source_dir(self.source_key)

    @abstractmethod
    def acquire(self) -> AcquisitionResult:
        """Download, validate, and record provenance metadata for the source dataset."""
