"""Shared utilities for the GeoMobility Intelligence Data Acquisition Engine."""

from processing.common.checksum import compute_file_checksum, verify_file_checksum
from processing.common.config import (
    AcquisitionConfig,
    DataPaths,
    HttpClientConfig,
    StudyAreaConfig,
    load_acquisition_config,
)
from processing.common.exceptions import (
    ChecksumMismatchError,
    ConfigurationError,
    DataAcquisitionError,
    DownloadError,
    FileValidationError,
    MetadataError,
    VintageMismatchError,
)
from processing.common.http import DownloadResult, download_file
from processing.common.logging import configure_logging, get_logger
from processing.common.metadata import (
    DatasetMetadata,
    LicenseInfo,
    LicenseStatus,
    ProcessingEvent,
    ValidationStatus,
    assert_matching_vintage,
    load_metadata,
    save_metadata,
)

__all__ = [
    "AcquisitionConfig",
    "ChecksumMismatchError",
    "ConfigurationError",
    "DataAcquisitionError",
    "DataPaths",
    "DatasetMetadata",
    "DownloadError",
    "DownloadResult",
    "FileValidationError",
    "HttpClientConfig",
    "LicenseInfo",
    "LicenseStatus",
    "MetadataError",
    "ProcessingEvent",
    "StudyAreaConfig",
    "ValidationStatus",
    "VintageMismatchError",
    "assert_matching_vintage",
    "compute_file_checksum",
    "configure_logging",
    "download_file",
    "get_logger",
    "load_acquisition_config",
    "load_metadata",
    "save_metadata",
    "verify_file_checksum",
]
