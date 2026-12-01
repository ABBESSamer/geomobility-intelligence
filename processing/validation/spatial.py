"""Reusable spatial vector layer and administrative boundary validation utilities.

Designed for GeoJSON and GeoPackage layers across IGN, OpenStreetMap, and future
INSEE/PostGIS preparation stages. Reuses Phase 1.1 ``ValidationReport`` models
and ``validate_file()`` without introducing parallel reporting or exception types.
Never substitutes a bounding box silently for a reference geometry.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Literal

import geopandas as gpd
from pyogrio.errors import DataSourceError
from pyproj import CRS
from pyproj.exceptions import CRSError
import shapely
from shapely.geometry.base import BaseGeometry

from processing.validation.files import validate_file
from processing.validation.models import ValidationReport, ValidationSeverity

SUPPORTED_VECTOR_EXTENSIONS: tuple[str, ...] = (".geojson", ".json", ".gpkg")
DEFAULT_PETITE_COURONNE_CODES: tuple[str, ...] = ("75", "92", "93", "94")
# Official IGN / INSEE approximate department areas (km^2) for Paris & Petite Couronne.
PETITE_COURONNE_REFERENCE_AREAS_KM2: dict[str, float] = {
    "75": 105.4,
    "92": 175.6,
    "93": 236.2,
    "94": 245.0,
}
METRIC_ANALYSIS_CRS = "EPSG:2154"
_MAX_SAMPLES = 5


def _resolve_reference_geometry(
    reference_geometry: BaseGeometry | gpd.GeoDataFrame | gpd.GeoSeries,
    reference_crs: str | CRS | None,
) -> tuple[BaseGeometry | None, CRS | None, str | None]:
    """Normalize a reference geometry + CRS without any bounding-box fallback."""
    geom: BaseGeometry | None = None
    crs_input: str | CRS | None = reference_crs

    if isinstance(reference_geometry, gpd.GeoDataFrame):
        if crs_input is None:
            crs_input = reference_geometry.crs
        if not reference_geometry.empty:
            geom = reference_geometry.geometry.union_all()
    elif isinstance(reference_geometry, gpd.GeoSeries):
        if crs_input is None:
            crs_input = reference_geometry.crs
        if not reference_geometry.empty:
            geom = reference_geometry.union_all()
    elif isinstance(reference_geometry, BaseGeometry):
        geom = reference_geometry
    else:
        return None, None, "Reference geometry must be a Shapely geometry, GeoSeries, or GeoDataFrame."

    if geom is None or geom.is_empty:
        return None, None, "Reference geometry is empty."

    if crs_input is None:
        return geom, None, "Reference geometry CRS is required for spatial comparison."

    try:
        resolved_crs = CRS.from_user_input(crs_input)
    except CRSError as exc:
        return geom, None, f"Invalid reference CRS '{crs_input}': {exc}"

    return geom, resolved_crs, None


def _add_issue_with_severity(
    report: ValidationReport,
    severity: ValidationSeverity,
    code: str,
    message: str,
    **context: Any,
) -> None:
    if severity == ValidationSeverity.ERROR:
        report.add_error(code, message, **context)
    elif severity == ValidationSeverity.WARNING:
        report.add_warning(code, message, **context)
    else:
        report.add_info(code, message, **context)


def validate_geodataframe(
    gdf: gpd.GeoDataFrame,
    *,
    target: str = "<in-memory>",
    validator_name: str = "spatial_layer_validator",
    min_features: int = 1,
    expected_crs: str | CRS | None = None,
    expected_geometry_types: Iterable[str] | None = None,
    required_columns: Iterable[str] | None = None,
    non_null_columns: Iterable[str] | None = None,
    reference_geometry: BaseGeometry | gpd.GeoDataFrame | gpd.GeoSeries | None = None,
    reference_crs: str | CRS | None = None,
    spatial_predicate: Literal["intersects", "within"] = "intersects",
    out_of_reference_severity: ValidationSeverity = ValidationSeverity.ERROR,
) -> ValidationReport:
    """Validate an in-memory ``GeoDataFrame`` for CRS, topology, attributes, and spatial extent."""
    if spatial_predicate not in ("intersects", "within"):
        raise ValueError(
            f"Unsupported spatial_predicate '{spatial_predicate}'. Expected 'intersects' or 'within'."
        )

    report = ValidationReport(target=target, validator_name=validator_name)
    feature_count = len(gdf)
    report.metrics["feature_count"] = feature_count
    report.metrics["columns"] = [str(c) for c in gdf.columns]

    if feature_count < min_features:
        report.add_error(
            "EMPTY_LAYER",
            f"Vector layer contains {feature_count} feature(s); expected at least {min_features}.",
            feature_count=feature_count,
            min_features=min_features,
        )

    # 1. CRS presence and usability
    resolved_crs: CRS | None = None
    if gdf.crs is None:
        report.metrics["crs"] = None
        report.add_error(
            "MISSING_CRS",
            "Vector layer does not declare a Coordinate Reference System (CRS).",
        )
    else:
        try:
            resolved_crs = CRS.from_user_input(gdf.crs)
            epsg = resolved_crs.to_epsg()
            report.metrics["crs"] = f"EPSG:{epsg}" if epsg is not None else resolved_crs.to_string()
        except CRSError as exc:
            report.metrics["crs"] = str(gdf.crs)
            report.add_error(
                "INVALID_CRS",
                f"Vector layer CRS is not usable: {exc}",
                raw_crs=str(gdf.crs),
            )

    if expected_crs is not None and resolved_crs is not None:
        try:
            exp_crs_obj = CRS.from_user_input(expected_crs)
            if not resolved_crs.equals(exp_crs_obj):
                report.add_error(
                    "CRS_MISMATCH",
                    f"Vector layer CRS '{report.metrics['crs']}' does not match expected CRS '{expected_crs}'.",
                    actual_crs=report.metrics["crs"],
                    expected_crs=str(expected_crs),
                )
        except CRSError as exc:
            report.add_error(
                "INVALID_EXPECTED_CRS",
                f"Expected CRS '{expected_crs}' is invalid: {exc}",
            )

    # 2. Required attribute columns and non-null checks
    existing_cols = set(gdf.columns)
    if required_columns is not None:
        missing_cols = [col for col in required_columns if col not in existing_cols]
        if missing_cols:
            report.add_error(
                "MISSING_REQUIRED_COLUMNS",
                f"Vector layer is missing required attribute column(s): {missing_cols}.",
                missing_columns=missing_cols,
            )

    if non_null_columns is not None and feature_count > 0:
        for col in non_null_columns:
            if col not in existing_cols:
                continue
            series = gdf[col]
            null_mask = series.isna() | (series.astype(str).str.strip() == "")
            null_count = int(null_mask.sum())
            if null_count > 0:
                report.add_error(
                    "NULL_REQUIRED_ATTRIBUTE",
                    f"Attribute '{col}' contains {null_count} null or blank value(s).",
                    column=col,
                    count=null_count,
                )

    # 3. Geometry presence, emptiness, validity, and types
    if feature_count > 0:
        geoms = gdf.geometry
        null_mask = geoms.isna()
        null_count = int(null_mask.sum())

        non_null_geoms = geoms[~null_mask]
        empty_mask = non_null_geoms.is_empty
        empty_count = int(empty_mask.sum())

        usable_geoms = non_null_geoms[~empty_mask]
        geom_type_counts = Counter(str(g.geom_type) for g in usable_geoms)

        report.metrics["null_geometry_count"] = null_count
        report.metrics["empty_geometry_count"] = empty_count
        report.metrics["geometry_types"] = dict(sorted(geom_type_counts.items()))

        if null_count > 0:
            report.add_error(
                "NULL_GEOMETRY",
                f"Vector layer contains {null_count} null geometry record(s).",
                count=null_count,
            )
        if empty_count > 0:
            report.add_error(
                "EMPTY_GEOMETRY",
                f"Vector layer contains {empty_count} empty geometry record(s).",
                count=empty_count,
            )

        invalid_indices: list[Any] = []
        invalid_reasons: list[str] = []
        if len(usable_geoms) > 0:
            validity_arr = shapely.is_valid(usable_geoms.to_numpy())
            invalid_positions = [i for i, ok in enumerate(validity_arr) if not ok]
            for pos in invalid_positions:
                idx_label = usable_geoms.index[pos]
                invalid_indices.append(idx_label)
                if len(invalid_reasons) < _MAX_SAMPLES:
                    reason = str(shapely.is_valid_reason(usable_geoms.iloc[pos]))
                    invalid_reasons.append(f"idx={idx_label}: {reason}")

            total_bounds = usable_geoms.total_bounds
            report.metrics["bounds"] = {
                "minx": float(total_bounds[0]),
                "miny": float(total_bounds[1]),
                "maxx": float(total_bounds[2]),
                "maxy": float(total_bounds[3]),
            }

        report.metrics["invalid_geometry_count"] = len(invalid_indices)
        if invalid_indices:
            report.add_error(
                "INVALID_GEOMETRY",
                f"Vector layer contains {len(invalid_indices)} topologically invalid geometry(ies).",
                count=len(invalid_indices),
                samples=invalid_reasons,
            )

        if expected_geometry_types is not None:
            allowed_types = {t.strip() for t in expected_geometry_types}
            unexpected = {
                gtype: cnt
                for gtype, cnt in geom_type_counts.items()
                if gtype not in allowed_types
            }
            if unexpected:
                report.add_error(
                    "UNEXPECTED_GEOMETRY_TYPE",
                    f"Vector layer contains unexpected geometry type(s): {unexpected}; expected subset of {sorted(allowed_types)}.",
                    unexpected_types=unexpected,
                    expected_types=sorted(allowed_types),
                )

        # 4. Optional spatial inclusion / intersection check against exact reference geometry
        if reference_geometry is not None and len(usable_geoms) > 0:
            ref_geom, ref_crs_obj, ref_err = _resolve_reference_geometry(
                reference_geometry, reference_crs
            )
            if ref_err is not None or ref_geom is None or ref_crs_obj is None:
                report.add_error(
                    "INVALID_REFERENCE_GEOMETRY",
                    ref_err or "Invalid reference geometry configuration.",
                )
            elif resolved_crs is not None:
                try:
                    comparable = (
                        usable_geoms
                        if resolved_crs.equals(ref_crs_obj)
                        else usable_geoms.to_crs(ref_crs_obj)
                    )
                except CRSError as exc:
                    report.add_error(
                        "CRS_TRANSFORM_ERROR",
                        f"Failed to reproject layer to reference CRS '{ref_crs_obj}': {exc}",
                    )
                else:
                    if spatial_predicate == "within":
                        matches = comparable.within(ref_geom)
                    else:
                        matches = comparable.intersects(ref_geom)

                    outside_indices = [
                        comparable.index[i]
                        for i, matched in enumerate(matches)
                        if not bool(matched)
                    ]
                    inside_count = len(comparable) - len(outside_indices)
                    ref_epsg = ref_crs_obj.to_epsg()
                    report.metrics["reference_check"] = {
                        "predicate": spatial_predicate,
                        "reference_crs": (
                            f"EPSG:{ref_epsg}"
                            if ref_epsg is not None
                            else ref_crs_obj.to_string()
                        ),
                        "matching_count": inside_count,
                        "outside_count": len(outside_indices),
                        "sample_outside_indices": outside_indices[:_MAX_SAMPLES],
                    }
                    if outside_indices:
                        _add_issue_with_severity(
                            report,
                            out_of_reference_severity,
                            "OUTSIDE_REFERENCE_GEOMETRY",
                            (
                                f"{len(outside_indices)} feature(s) failed the '{spatial_predicate}' "
                                f"spatial check against the reference geometry."
                            ),
                            predicate=spatial_predicate,
                            outside_count=len(outside_indices),
                            sample_indices=outside_indices[:_MAX_SAMPLES],
                        )
    else:
        report.metrics["null_geometry_count"] = 0
        report.metrics["empty_geometry_count"] = 0
        report.metrics["invalid_geometry_count"] = 0
        report.metrics["geometry_types"] = {}

    return report


def validate_vector_layer(
    file_path: Path,
    *,
    layer: str | None = None,
    expected_extensions: Iterable[str] | None = SUPPORTED_VECTOR_EXTENSIONS,
    min_size_bytes: int = 1,
    expected_checksum: str | None = None,
    checksum_algorithm: str = "sha256",
    min_features: int = 1,
    expected_crs: str | CRS | None = None,
    expected_geometry_types: Iterable[str] | None = None,
    required_columns: Iterable[str] | None = None,
    non_null_columns: Iterable[str] | None = None,
    reference_geometry: BaseGeometry | gpd.GeoDataFrame | gpd.GeoSeries | None = None,
    reference_crs: str | CRS | None = None,
    spatial_predicate: Literal["intersects", "within"] = "intersects",
    out_of_reference_severity: ValidationSeverity = ValidationSeverity.ERROR,
) -> ValidationReport:
    """Validate a local GeoJSON or GeoPackage vector layer end-to-end."""
    path = Path(file_path)
    file_report = validate_file(
        path,
        expected_extensions=expected_extensions,
        min_size_bytes=min_size_bytes,
        expected_checksum=expected_checksum,
        checksum_algorithm=checksum_algorithm,
    )

    report = ValidationReport(
        target=str(path),
        validator_name="spatial_layer_validator",
        issues=list(file_report.issues),
        metrics=dict(file_report.metrics),
    )
    if layer is not None:
        report.metrics["layer"] = layer

    if not path.is_file() or any(
        issue.code in {"FILE_NOT_FOUND", "NOT_A_FILE", "FILE_TOO_SMALL"}
        for issue in report.errors
    ):
        return report

    try:
        read_kwargs: dict[str, Any] = {"engine": "pyogrio"}
        if layer is not None:
            read_kwargs["layer"] = layer
        gdf = gpd.read_file(path, **read_kwargs)
    except (DataSourceError, OSError, ValueError, RuntimeError) as exc:
        report.add_error(
            "UNREADABLE_VECTOR_FILE",
            f"Unable to read vector file '{path.name}': {exc}",
            layer=layer,
        )
        return report

    gdf_report = validate_geodataframe(
        gdf,
        target=str(path),
        validator_name="spatial_layer_validator",
        min_features=min_features,
        expected_crs=expected_crs,
        expected_geometry_types=expected_geometry_types,
        required_columns=required_columns,
        non_null_columns=non_null_columns,
        reference_geometry=reference_geometry,
        reference_crs=reference_crs,
        spatial_predicate=spatial_predicate,
        out_of_reference_severity=out_of_reference_severity,
    )

    report.issues.extend(gdf_report.issues)
    report.metrics.update(gdf_report.metrics)
    return report


def validate_admin_boundaries(
    file_path: Path,
    *,
    layer: str | None = None,
    code_column: str = "code_insee",
    expected_codes: Iterable[str] = DEFAULT_PETITE_COURONNE_CODES,
    expected_areas_km2: Mapping[str, float] | None = PETITE_COURONNE_REFERENCE_AREAS_KM2,
    area_tolerance_ratio: float = 0.20,
    min_area_km2: float | None = None,
    max_area_km2: float | None = None,
    metric_crs: str = METRIC_ANALYSIS_CRS,
    expected_crs: str | CRS | None = None,
    allow_extra_codes: bool = False,
    required_columns: Iterable[str] | None = None,
    reference_geometry: BaseGeometry | gpd.GeoDataFrame | gpd.GeoSeries | None = None,
    reference_crs: str | CRS | None = None,
    spatial_predicate: Literal["intersects", "within"] = "within",
    out_of_reference_severity: ValidationSeverity = ValidationSeverity.ERROR,
) -> ValidationReport:
    """Validate official administrative department polygons (e.g., IGN Admin Express COG).

    Verifies file readability, polygon geometry validity, declared CRS, presence
    and uniqueness of expected INSEE department codes (default: ``75``, ``92``,
    ``93``, ``94``), and area plausibility after reprojection to ``EPSG:2154``.
    """
    expected_code_list = [str(c).strip() for c in expected_codes]
    req_cols = list(dict.fromkeys([code_column, *(required_columns or ())]))

    base_report = validate_vector_layer(
        file_path,
        layer=layer,
        min_features=max(1, len(expected_code_list)),
        expected_crs=expected_crs,
        expected_geometry_types=("Polygon", "MultiPolygon"),
        required_columns=req_cols,
        non_null_columns=(code_column,),
        reference_geometry=reference_geometry,
        reference_crs=reference_crs,
        spatial_predicate=spatial_predicate,
        out_of_reference_severity=out_of_reference_severity,
    )

    report = ValidationReport(
        target=base_report.target,
        validator_name="admin_boundaries_validator",
        issues=list(base_report.issues),
        metrics=dict(base_report.metrics),
    )

    if any(
        issue.code
        in {
            "FILE_NOT_FOUND",
            "NOT_A_FILE",
            "FILE_TOO_SMALL",
            "UNREADABLE_VECTOR_FILE",
            "MISSING_REQUIRED_COLUMNS",
        }
        for issue in report.errors
    ):
        return report

    read_kwargs: dict[str, Any] = {"engine": "pyogrio"}
    if layer is not None:
        read_kwargs["layer"] = layer
    gdf = gpd.read_file(Path(file_path), **read_kwargs)

    # 1. Expected department codes presence & uniqueness
    raw_codes = [
        str(val).strip()
        for val in gdf[code_column].tolist()
        if val is not None and str(val).strip() != "" and str(val).strip().lower() != "nan"
    ]
    code_counts = Counter(raw_codes)
    duplicate_codes = sorted(code for code, cnt in code_counts.items() if cnt > 1)
    observed_set = set(code_counts.keys())
    expected_set = set(expected_code_list)
    missing_codes = sorted(expected_set - observed_set)
    extra_codes = sorted(observed_set - expected_set)

    admin_metrics: dict[str, Any] = {
        "code_column": code_column,
        "expected_codes": expected_code_list,
        "observed_codes": sorted(observed_set),
        "missing_codes": missing_codes,
        "extra_codes": extra_codes,
        "duplicate_codes": duplicate_codes,
        "metric_crs": metric_crs,
        "areas_km2_by_code": {},
        "total_area_km2": None,
    }

    if duplicate_codes:
        report.add_error(
            "DUPLICATE_ADMIN_CODE",
            f"Duplicate administrative code(s) found in '{code_column}': {duplicate_codes}.",
            duplicate_codes=duplicate_codes,
        )

    if missing_codes:
        report.add_error(
            "MISSING_ADMIN_CODES",
            f"Missing expected administrative code(s) in '{code_column}': {missing_codes}.",
            missing_codes=missing_codes,
        )

    if extra_codes and not allow_extra_codes:
        report.add_error(
            "UNEXPECTED_ADMIN_CODES",
            f"Unexpected administrative code(s) present in '{code_column}': {extra_codes}.",
            extra_codes=extra_codes,
        )

    # 2. Metric area coherence after projection to EPSG:2154
    has_usable_crs = gdf.crs is not None and not any(
        issue.code in {"MISSING_CRS", "INVALID_CRS"} for issue in report.errors
    )
    if has_usable_crs and len(gdf) > 0:
        try:
            projected = gdf.to_crs(metric_crs)
        except CRSError as exc:
            report.add_error(
                "CRS_TRANSFORM_ERROR",
                f"Unable to reproject administrative boundaries to metric CRS '{metric_crs}': {exc}",
            )
        else:
            areas_by_code: dict[str, float] = {}
            total_area_km2 = 0.0
            for idx, row in projected.iterrows():
                geom = row.geometry
                code_val = str(row[code_column]).strip()
                if geom is None or geom.is_empty:
                    continue
                area_km2 = float(geom.area) / 1_000_000.0
                total_area_km2 += area_km2
                areas_by_code[code_val] = round(
                    areas_by_code.get(code_val, 0.0) + area_km2, 4
                )

                if area_km2 <= 0.0:
                    report.add_error(
                        "INVALID_ADMIN_AREA",
                        f"Administrative entity '{code_val}' (idx={idx}) has non-positive metric area ({area_km2:.6f} km²).",
                        admin_code=code_val,
                        area_km2=area_km2,
                    )
                    continue

                if min_area_km2 is not None and area_km2 < min_area_km2:
                    report.add_error(
                        "IMPLAUSIBLE_ADMIN_AREA",
                        f"Entity '{code_val}' area ({area_km2:.2f} km²) is below minimum bound ({min_area_km2:.2f} km²).",
                        admin_code=code_val,
                        area_km2=round(area_km2, 4),
                        min_area_km2=min_area_km2,
                    )
                if max_area_km2 is not None and area_km2 > max_area_km2:
                    report.add_error(
                        "IMPLAUSIBLE_ADMIN_AREA",
                        f"Entity '{code_val}' area ({area_km2:.2f} km²) exceeds maximum bound ({max_area_km2:.2f} km²).",
                        admin_code=code_val,
                        area_km2=round(area_km2, 4),
                        max_area_km2=max_area_km2,
                    )

            if expected_areas_km2 is not None:
                for code_val, observed_km2 in areas_by_code.items():
                    ref_km2 = expected_areas_km2.get(code_val)
                    if ref_km2 is None:
                        continue
                    lower = ref_km2 * (1.0 - area_tolerance_ratio)
                    upper = ref_km2 * (1.0 + area_tolerance_ratio)
                    if not (lower <= observed_km2 <= upper):
                        report.add_error(
                            "IMPLAUSIBLE_ADMIN_AREA",
                            (
                                f"Department '{code_val}' projected area ({observed_km2:.2f} km² in {metric_crs}) "
                                f"is outside plausible range [{lower:.2f}, {upper:.2f}] km² "
                                f"(reference: {ref_km2:.2f} km² ±{area_tolerance_ratio:.0%})."
                            ),
                            admin_code=code_val,
                            observed_area_km2=observed_km2,
                            reference_area_km2=ref_km2,
                            lower_bound_km2=round(lower, 2),
                            upper_bound_km2=round(upper, 2),
                        )

            admin_metrics["areas_km2_by_code"] = areas_by_code
            admin_metrics["total_area_km2"] = round(total_area_km2, 4)

    report.metrics["admin_boundaries"] = admin_metrics
    return report
