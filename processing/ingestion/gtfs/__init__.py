"""Île-de-France Mobilités static GTFS acquisition module (Phase 1.2)."""

from processing.ingestion.gtfs.discovery import (
    IDFM_DATAGOUV_DATASET_ID,
    IDFM_TRANSPORT_PAGE_URL,
    DiscoveredGtfsResource,
    discover_idfm_gtfs_resource,
)
from processing.ingestion.gtfs.extractor import extract_gtfs_archive
from processing.ingestion.gtfs.ingestor import IdfmGtfsIngestor
from processing.ingestion.gtfs.report import (
    render_gtfs_validation_report,
    save_gtfs_validation_report,
)

__all__ = [
    "DiscoveredGtfsResource",
    "IDFM_DATAGOUV_DATASET_ID",
    "IDFM_TRANSPORT_PAGE_URL",
    "IdfmGtfsIngestor",
    "discover_idfm_gtfs_resource",
    "extract_gtfs_archive",
    "render_gtfs_validation_report",
    "save_gtfs_validation_report",
]
