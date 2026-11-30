"""Source-specific data ingestion modules (GTFS, OSM, INSEE, IGN)."""

from processing.ingestion.base import AcquisitionResult, BaseSourceIngestor

__all__ = ["AcquisitionResult", "BaseSourceIngestor"]
