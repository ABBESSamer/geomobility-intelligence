"""IGN ADMIN EXPRESS COG 2026 administrative boundary acquisition module (Phase 1.3.2)."""

from processing.ingestion.ign.discovery import (
    IGN_ADMIN_EXPRESS_2026_ATTRIBUTION,
    IGN_ADMIN_EXPRESS_2026_DEPT_LAYER,
    IGN_ADMIN_EXPRESS_2026_VINTAGE,
    IGN_GEOPLATEFORME_URL,
    IGN_WFS_URL,
    DiscoveredIgnWfsLayer,
    build_fes_in_filter,
    build_wfs_getfeature_url,
    discover_ign_wfs_layer,
)
from processing.ingestion.ign.ingestor import (
    DEFAULT_INTERIM_GPKG_L93,
    DEFAULT_INTERIM_GPKG_WGS84,
    DEFAULT_RAW_FILENAME,
    DEPARTMENTS_LAYER_NAME,
    STUDY_AREA_UNION_LAYER_NAME,
    IgnAdminExpressIngestor,
)
from processing.ingestion.ign.report import (
    render_ign_validation_report,
    save_ign_validation_report,
)

__all__ = [
    "DEFAULT_INTERIM_GPKG_L93",
    "DEFAULT_INTERIM_GPKG_WGS84",
    "DEFAULT_RAW_FILENAME",
    "DEPARTMENTS_LAYER_NAME",
    "DiscoveredIgnWfsLayer",
    "IGN_ADMIN_EXPRESS_2026_ATTRIBUTION",
    "IGN_ADMIN_EXPRESS_2026_DEPT_LAYER",
    "IGN_ADMIN_EXPRESS_2026_VINTAGE",
    "IGN_GEOPLATEFORME_URL",
    "IGN_WFS_URL",
    "IgnAdminExpressIngestor",
    "STUDY_AREA_UNION_LAYER_NAME",
    "build_fes_in_filter",
    "build_wfs_getfeature_url",
    "discover_ign_wfs_layer",
    "render_ign_validation_report",
    "save_ign_validation_report",
]
