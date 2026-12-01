"""Reusable data validation models and file/archive/GTFS/spatial validators."""

from processing.validation.files import validate_file, validate_zip_archive
from processing.validation.gtfs import (
    GTFS_CONDITIONAL_CALENDAR_FILES,
    GTFS_OPTIONAL_FILES,
    GTFS_REQUIRED_COLUMNS,
    GTFS_REQUIRED_FILES,
    parse_gtfs_date,
    parse_gtfs_time_seconds,
    validate_gtfs_archive,
)
from processing.validation.models import (
    ValidationIssue,
    ValidationReport,
    ValidationSeverity,
)
from processing.validation.spatial import (
    DEFAULT_PETITE_COURONNE_CODES,
    METRIC_ANALYSIS_CRS,
    PETITE_COURONNE_REFERENCE_AREAS_KM2,
    SUPPORTED_VECTOR_EXTENSIONS,
    validate_admin_boundaries,
    validate_geodataframe,
    validate_vector_layer,
)

__all__ = [
    "DEFAULT_PETITE_COURONNE_CODES",
    "GTFS_CONDITIONAL_CALENDAR_FILES",
    "GTFS_OPTIONAL_FILES",
    "GTFS_REQUIRED_COLUMNS",
    "GTFS_REQUIRED_FILES",
    "METRIC_ANALYSIS_CRS",
    "PETITE_COURONNE_REFERENCE_AREAS_KM2",
    "SUPPORTED_VECTOR_EXTENSIONS",
    "ValidationIssue",
    "ValidationReport",
    "ValidationSeverity",
    "parse_gtfs_date",
    "parse_gtfs_time_seconds",
    "validate_admin_boundaries",
    "validate_file",
    "validate_geodataframe",
    "validate_gtfs_archive",
    "validate_vector_layer",
    "validate_zip_archive",
]
