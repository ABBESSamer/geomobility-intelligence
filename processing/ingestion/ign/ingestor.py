"""IGN ADMIN EXPRESS COG 2026 administrative boundary ingestor (Phase 1.3.2)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import httpx
from pyogrio.errors import DataSourceError
import shapely
from shapely.errors import GEOSException

from processing.common.checksum import compute_file_checksum
from processing.common.config import AcquisitionConfig
from processing.common.exceptions import FileValidationError
from processing.common.http import DownloadResult, download_file
from processing.common.logging import get_logger
from processing.common.metadata import (
    DatasetMetadata,
    LicenseInfo,
    LicenseStatus,
    save_metadata,
)
from processing.ingestion.base import AcquisitionResult, BaseSourceIngestor, SourceKey
from processing.ingestion.ign.discovery import (
    ETALAB_LO_V2_URL,
    IGN_ADMIN_EXPRESS_2026_ATTRIBUTION,
    IGN_ADMIN_EXPRESS_2026_DEPT_LAYER,
    IGN_ADMIN_EXPRESS_2026_VINTAGE,
    IGN_GEOPLATEFORME_URL,
    IGN_SOURCE_ORGANIZATION,
    IGN_WFS_URL,
    DiscoveredIgnWfsLayer,
    build_wfs_getfeature_url,
    discover_ign_wfs_layer,
)
from processing.ingestion.ign.report import save_ign_validation_report
from processing.validation.models import ValidationReport
from processing.validation.spatial import (
    METRIC_ANALYSIS_CRS,
    validate_admin_boundaries,
    validate_vector_layer,
)

logger = get_logger("ign.ingestor")

DEFAULT_RAW_FILENAME = "ign_admin_express_cog_2026.geojson"
DEFAULT_INTERIM_GPKG_WGS84 = "petite_couronne_boundary_cog2026.gpkg"
DEFAULT_INTERIM_GPKG_L93 = "petite_couronne_boundary_cog2026_epsg2154.gpkg"
DEPARTMENTS_LAYER_NAME = "departments"
STUDY_AREA_UNION_LAYER_NAME = "study_area_union"

_PREFERRED_IGN_COLUMNS = (
    "cleabs",
    "code_insee",
    "nom_officiel",
    "nom_officiel_en_majuscules",
    "code_insee_de_la_region",
    "code_siren",
)


def _relative_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _parse_vintage_date(vintage: str) -> date | None:
    try:
        return date.fromisoformat(vintage[:10])
    except ValueError:
        return None


class IgnAdminExpressIngestor(BaseSourceIngestor):
    """Reusable ingestor for IGN Géoplateforme ADMIN EXPRESS COG 2026 boundaries."""

    source_key: SourceKey = "ign"

    def __init__(
        self,
        config: AcquisitionConfig,
        *,
        service_url: str = IGN_WFS_URL,
        layer_name: str = IGN_ADMIN_EXPRESS_2026_DEPT_LAYER,
        overwrite_raw: bool = False,
        overwrite_interim: bool = True,
        client: httpx.Client | None = None,
    ) -> None:
        super().__init__(config)
        self.service_url = service_url
        self.layer_name = layer_name
        self.overwrite_raw = overwrite_raw
        self.overwrite_interim = overwrite_interim
        self._client = client

    def acquire(
        self,
        *,
        local_raw_path: Path | None = None,
        discovered: DiscoveredIgnWfsLayer | None = None,
        raw_filename: str = DEFAULT_RAW_FILENAME,
    ) -> AcquisitionResult:
        """Discover, download, derive CRS-explicit GeoPackages, validate, and document IGN boundaries."""
        self.config.data_paths.ensure_directories()
        target_departments = list(self.config.study_area.departments)

        layer_info = discovered
        if layer_info is None and local_raw_path is None:
            layer_info = discover_ign_wfs_layer(
                self.config.http,
                service_url=self.service_url,
                layer_name=self.layer_name,
                department_codes=target_departments,
                check_filter_support=True,
                client=self._client,
            )

        code_field = layer_info.code_field if layer_info else "code_insee"
        geographic_vintage = (
            layer_info.geographic_vintage
            if layer_info
            else IGN_ADMIN_EXPRESS_2026_VINTAGE
        )
        source_layer = layer_info.layer_name if layer_info else self.layer_name
        filter_strategy = "local_archive"

        now_utc = datetime.now(timezone.utc)
        download_result: DownloadResult | None = None

        if local_raw_path is not None:
            raw_path = Path(local_raw_path).resolve()
            if not raw_path.is_file():
                raise FileValidationError(
                    raw_path, [f"Local raw IGN file not found: '{raw_path}'."]
                )
            file_size = raw_path.stat().st_size
            raw_sha256 = compute_file_checksum(raw_path, algorithm="sha256")
            downloaded_at = now_utc
            content_type = "application/json"
            download_url = None
            final_url = None
        else:
            assert layer_info is not None
            use_server_filter = layer_info.supports_fes_filter
            filter_strategy = (
                "wfs_fes_2.0_server_filter"
                if use_server_filter
                else "wfs_full_layer_local_selection"
            )
            wfs_download_url = build_wfs_getfeature_url(
                layer_info,
                department_codes=target_departments,
                srs_name=self.config.study_area.storage_crs,
                use_server_filter=use_server_filter,
            )
            raw_path = self.raw_dir / raw_filename
            download_result = download_file(
                wfs_download_url,
                raw_path,
                config=self.config.http,
                overwrite=self.overwrite_raw,
                client=self._client,
            )
            file_size = download_result.size_bytes
            raw_sha256 = download_result.sha256
            downloaded_at = download_result.downloaded_at
            content_type = download_result.content_type or layer_info.geojson_format
            download_url = download_result.url
            final_url = download_result.final_url

        # Read immutable raw file without modifying it and build derived GeoPackages
        interim_dir = self.config.data_paths.interim_dir / "ign"
        interim_dir.mkdir(parents=True, exist_ok=True)
        gpkg_wgs84_path = interim_dir / DEFAULT_INTERIM_GPKG_WGS84
        gpkg_l93_path = interim_dir / DEFAULT_INTERIM_GPKG_L93

        derived_outputs: dict[str, dict[str, Any]] = {}
        validation_report: ValidationReport

        try:
            raw_gdf = gpd.read_file(raw_path, engine="pyogrio")
        except (DataSourceError, OSError, ValueError, RuntimeError) as exc:
            validation_report = ValidationReport(
                target=str(raw_path), validator_name="ign_admin_express_validator"
            )
            validation_report.add_error(
                "UNREADABLE_VECTOR_FILE",
                f"Unable to read raw IGN GeoJSON '{raw_path.name}': {exc}",
            )
        else:
            if code_field not in raw_gdf.columns:
                # Try fallback auto-detection on raw columns if loaded via local_raw_path
                if "code_insee" in raw_gdf.columns:
                    code_field = "code_insee"

            if code_field not in raw_gdf.columns:
                validation_report = ValidationReport(
                    target=str(raw_path), validator_name="ign_admin_express_validator"
                )
                validation_report.add_error(
                    "MISSING_REQUIRED_COLUMNS",
                    f"Raw IGN file is missing department code column '{code_field}'.",
                    missing_columns=[code_field],
                )
            else:
                # Select target departments in memory (raw file stays untouched!)
                target_set = set(target_departments)
                normalized_codes = raw_gdf[code_field].astype(str).str.strip()
                selected_gdf = raw_gdf[normalized_codes.isin(target_set)].copy()
                selected_gdf[code_field] = (
                    selected_gdf[code_field].astype(str).str.strip()
                )
                selected_gdf = selected_gdf.sort_values(
                    by=code_field, kind="mergesort"
                ).reset_index(drop=True)

                # Keep useful IGN attributes + add explicit provenance columns
                keep_cols = [
                    col
                    for col in _PREFERRED_IGN_COLUMNS
                    if col in selected_gdf.columns
                ]
                if code_field not in keep_cols:
                    keep_cols.insert(0, code_field)
                # Preserve any extra non-geometry columns not already listed if minimal fixture
                for col in selected_gdf.columns:
                    if col != "geometry" and col not in keep_cols:
                        keep_cols.append(col)

                selected_gdf = selected_gdf[[*keep_cols, "geometry"]].copy()
                selected_gdf["geographic_vintage"] = geographic_vintage
                selected_gdf["source_layer"] = source_layer
                selected_gdf["source_organization"] = "IGN"

                if selected_gdf.crs is None:
                    selected_gdf = selected_gdf.set_crs(
                        self.config.study_area.storage_crs
                    )

                dept_wgs84 = selected_gdf.to_crs(self.config.study_area.storage_crs)
                dept_l93 = selected_gdf.to_crs(self.config.study_area.analysis_crs)

                # Build exact topological union (no simplification, no silent repair!)
                geoms_valid_for_union = (
                    not dept_l93.empty
                    and bool(shapely.is_valid(dept_l93.geometry.to_numpy()).all())
                    and bool(shapely.is_valid(dept_wgs84.geometry.to_numpy()).all())
                )
                union_geom_l93 = None
                union_geom_wgs84 = None
                union_build_error: str | None = None
                if geoms_valid_for_union:
                    try:
                        union_geom_l93 = dept_l93.geometry.union_all()
                        union_geom_wgs84 = dept_wgs84.geometry.union_all()
                    except GEOSException as exc:
                        union_build_error = str(exc)

                union_attrs = {
                    "study_area_code": self.config.study_area.code,
                    "study_area_name": self.config.study_area.name,
                    "department_codes": ",".join(target_departments),
                    "department_count": len(dept_wgs84),
                    "geographic_vintage": geographic_vintage,
                    "source_layer": source_layer,
                    "source_organization": "IGN",
                }
                union_wgs84 = gpd.GeoDataFrame(
                    [union_attrs] if union_geom_wgs84 is not None else [],
                    geometry=[union_geom_wgs84] if union_geom_wgs84 is not None else [],
                    crs=self.config.study_area.storage_crs,
                )
                union_l93 = gpd.GeoDataFrame(
                    [union_attrs] if union_geom_l93 is not None else [],
                    geometry=[union_geom_l93] if union_geom_l93 is not None else [],
                    crs=self.config.study_area.analysis_crs,
                )

                self._write_derived_geopackage(
                    gpkg_wgs84_path, dept_wgs84, union_wgs84
                )
                self._write_derived_geopackage(gpkg_l93_path, dept_l93, union_l93)

                derived_outputs["wgs84"] = {
                    "path": _relative_posix(gpkg_wgs84_path, self.config.project_root),
                    "crs": self.config.study_area.storage_crs,
                    "layers": [DEPARTMENTS_LAYER_NAME, STUDY_AREA_UNION_LAYER_NAME],
                    "size_bytes": gpkg_wgs84_path.stat().st_size,
                    "sha256": compute_file_checksum(gpkg_wgs84_path),
                }
                derived_outputs["lambert93"] = {
                    "path": _relative_posix(gpkg_l93_path, self.config.project_root),
                    "crs": self.config.study_area.analysis_crs,
                    "layers": [DEPARTMENTS_LAYER_NAME, STUDY_AREA_UNION_LAYER_NAME],
                    "size_bytes": gpkg_l93_path.stat().st_size,
                    "sha256": compute_file_checksum(gpkg_l93_path),
                }

                # Validate derived WGS84 departments layer using Phase 1.3.1 validator
                validation_report = validate_admin_boundaries(
                    gpkg_wgs84_path,
                    layer=DEPARTMENTS_LAYER_NAME,
                    code_column=code_field,
                    expected_codes=target_departments,
                    expected_crs=self.config.study_area.storage_crs,
                    metric_crs=self.config.study_area.analysis_crs,
                    allow_extra_codes=False,
                )
                if union_build_error is not None:
                    validation_report.add_error(
                        "UNION_TOPOLOGY_ERROR",
                        f"Topological union failed due to invalid source geometries: {union_build_error}",
                    )

                # Validate study_area_union layer in WGS84 and EPSG:2154
                union_wgs84_report = validate_vector_layer(
                    gpkg_wgs84_path,
                    layer=STUDY_AREA_UNION_LAYER_NAME,
                    min_features=1,
                    expected_crs=self.config.study_area.storage_crs,
                    expected_geometry_types=("Polygon", "MultiPolygon"),
                    required_columns=("study_area_code", "geographic_vintage"),
                )
                for issue in union_wgs84_report.errors:
                    validation_report.add_error(
                        f"UNION_WGS84_{issue.code}",
                        f"[study_area_union EPSG:4326] {issue.message}",
                        **issue.context,
                    )

                dept_l93_report = validate_admin_boundaries(
                    gpkg_l93_path,
                    layer=DEPARTMENTS_LAYER_NAME,
                    code_column=code_field,
                    expected_codes=target_departments,
                    expected_crs=self.config.study_area.analysis_crs,
                    metric_crs=self.config.study_area.analysis_crs,
                    allow_extra_codes=False,
                )
                for issue in dept_l93_report.errors:
                    # Avoid duplicating identical admin errors already emitted on WGS84 layer
                    if issue.code in {"CRS_MISMATCH", "MISSING_CRS", "INVALID_CRS"}:
                        validation_report.add_error(
                            f"L93_{issue.code}",
                            f"[departments EPSG:2154] {issue.message}",
                            **issue.context,
                        )

                union_l93_report = validate_vector_layer(
                    gpkg_l93_path,
                    layer=STUDY_AREA_UNION_LAYER_NAME,
                    min_features=1,
                    expected_crs=self.config.study_area.analysis_crs,
                    expected_geometry_types=("Polygon", "MultiPolygon"),
                    required_columns=("study_area_code", "geographic_vintage"),
                )
                for issue in union_l93_report.errors:
                    validation_report.add_error(
                        f"UNION_L93_{issue.code}",
                        f"[study_area_union EPSG:2154] {issue.message}",
                        **issue.context,
                    )

                # Coherence check between individual department geometries and union in EPSG:2154
                if not dept_l93.empty and not union_l93.empty:
                    dept_areas_sum_km2 = float(dept_l93.geometry.area.sum()) / 1_000_000.0
                    union_poly_l93 = union_l93.geometry.iloc[0]
                    union_area_km2 = float(union_poly_l93.area) / 1_000_000.0
                    area_diff_km2 = abs(union_area_km2 - dept_areas_sum_km2)
                    recomputed_union = dept_l93.geometry.union_all()
                    sym_diff_m2 = float(
                        recomputed_union.symmetric_difference(union_poly_l93).area
                    )

                    validation_report.metrics["union_coherence"] = {
                        "metric_crs": METRIC_ANALYSIS_CRS,
                        "sum_departments_area_km2": round(dept_areas_sum_km2, 4),
                        "union_area_km2": round(union_area_km2, 4),
                        "area_diff_km2": round(area_diff_km2, 6),
                        "symmetric_diff_m2": round(sym_diff_m2, 4),
                    }
                    rel_diff = (
                        area_diff_km2 / dept_areas_sum_km2
                        if dept_areas_sum_km2 > 0
                        else 1.0
                    )
                    if rel_diff > 0.005 or sym_diff_m2 > 1.0:
                        validation_report.add_error(
                            "UNION_COHERENCE_ERROR",
                            (
                                f"Topological union area ({union_area_km2:.4f} km²) is inconsistent "
                                f"with sum of department areas ({dept_areas_sum_km2:.4f} km²; "
                                f"symmetric diff={sym_diff_m2:.2f} m²)."
                            ),
                            union_area_km2=round(union_area_km2, 4),
                            sum_departments_area_km2=round(dept_areas_sum_km2, 4),
                            symmetric_diff_m2=round(sym_diff_m2, 4),
                        )

        validation_report.metrics["wfs_discovery"] = {
            "service_url": layer_info.service_url if layer_info else self.service_url,
            "layer_name": source_layer,
            "code_field": code_field,
            "name_field": layer_info.name_field if layer_info else None,
            "geometry_field": layer_info.geometry_field if layer_info else None,
            "filter_strategy": filter_strategy,
            "matched_count": layer_info.matched_count if layer_info else None,
            "total_layer_count": layer_info.total_layer_count if layer_info else None,
        }
        validation_report.metrics["derived_outputs"] = derived_outputs

        license_info = (
            layer_info.license
            if layer_info is not None
            else LicenseInfo(
                status=LicenseStatus.VERIFIED,
                name="Licence Ouverte / Open Licence v2.0",
                url=ETALAB_LO_V2_URL,
                attribution=IGN_ADMIN_EXPRESS_2026_ATTRIBUTION,
            )
        )

        metadata = DatasetMetadata(
            dataset_name="ign_admin_express_cog_2026_petite_couronne",
            dataset_version=geographic_vintage,
            source_key="ign",
            source_organization=IGN_SOURCE_ORGANIZATION,
            official_source_url=IGN_GEOPLATEFORME_URL,
            download_url=download_url,
            final_url=final_url,
            downloaded_at=downloaded_at,
            publication_date=_parse_vintage_date(geographic_vintage),
            geographic_vintage=geographic_vintage,
            file_name=raw_path.name,
            file_path=_relative_posix(raw_path, self.config.project_root),
            file_format="geojson",
            content_type=content_type,
            file_size_bytes=file_size,
            checksum_algorithm="sha256",
            checksum=raw_sha256,
            license=license_info,
            geographic_coverage=(
                f"{self.config.study_area.name} "
                f"(départements {', '.join(target_departments)})"
            ),
            crs=self.config.study_area.storage_crs,
            validation_status=validation_report.status,
        )

        if layer_info is not None:
            metadata.record_event(
                step="discover_wfs",
                status="completed",
                details=(
                    f"Verified WFS layer '{layer_info.layer_name}' at {layer_info.service_url} "
                    f"(code_field='{layer_info.code_field}', name_field='{layer_info.name_field}', "
                    f"filter_strategy='{filter_strategy}')."
                ),
            )
        if download_result is not None:
            metadata.record_event(
                step="download",
                status="completed",
                details=(
                    f"Downloaded immutable raw GeoJSON ({download_result.size_bytes:,} bytes, "
                    f"sha256={download_result.sha256[:12]}...) in {download_result.attempts} attempt(s)."
                ),
            )
        else:
            metadata.record_event(
                step="local_raw_loaded",
                status="completed",
                details=f"Loaded existing raw GeoJSON '{raw_path.name}' without modification.",
            )
        if derived_outputs:
            metadata.record_event(
                step="derive_geopackages",
                status="completed",
                details=(
                    f"Generated unsimplified GeoPackages with layers '{DEPARTMENTS_LAYER_NAME}' "
                    f"and '{STUDY_AREA_UNION_LAYER_NAME}': "
                    f"WGS84='{derived_outputs['wgs84']['path']}' (sha256={derived_outputs['wgs84']['sha256'][:12]}...), "
                    f"EPSG:2154='{derived_outputs['lambert93']['path']}' (sha256={derived_outputs['lambert93']['sha256'][:12]}...)."
                ),
            )
        metadata.record_event(
            step="validate",
            status=validation_report.status.value,
            details=(
                f"Spatial and administrative boundary validation finished with "
                f"{len(validation_report.errors)} error(s) and {len(validation_report.warnings)} warning(s)."
            ),
        )

        metadata_path = (
            self.config.data_paths.metadata_dir
            / f"{raw_path.stem}.metadata.json"
        )
        report_path = (
            self.config.data_paths.metadata_dir
            / f"{raw_path.stem}.validation_report.md"
        )
        save_metadata(metadata, metadata_path)
        save_ign_validation_report(
            validation_report,
            metadata,
            report_path,
            derived_outputs=derived_outputs,
        )
        logger.info(
            "Saved IGN metadata to %s and validation report to %s",
            metadata_path,
            report_path,
        )

        return AcquisitionResult(
            artifact_path=raw_path,
            metadata_path=metadata_path,
            metadata=metadata,
            validation_report=validation_report,
        )

    def _write_derived_geopackage(
        self,
        output_path: Path,
        departments_gdf: gpd.GeoDataFrame,
        union_gdf: gpd.GeoDataFrame,
    ) -> None:
        """Write departments and study_area_union layers into a clean GeoPackage."""
        if output_path.exists():
            if not self.overwrite_interim:
                return
            output_path.unlink()

        departments_gdf.to_file(
            output_path,
            layer=DEPARTMENTS_LAYER_NAME,
            driver="GPKG",
            engine="pyogrio",
        )
        union_gdf.to_file(
            output_path,
            layer=STUDY_AREA_UNION_LAYER_NAME,
            driver="GPKG",
            engine="pyogrio",
            mode="a",
        )
