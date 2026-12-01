"""Offline unit tests for spatial vector layer and administrative boundary validation."""

from __future__ import annotations

import math
from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import Point, Polygon, box

from processing.common.metadata import ValidationStatus
from processing.validation.models import ValidationSeverity
from processing.validation.spatial import (
    PETITE_COURONNE_REFERENCE_AREAS_KM2,
    validate_admin_boundaries,
    validate_geodataframe,
    validate_vector_layer,
)


def _square_in_lambert93(
    origin_x: float, origin_y: float, area_km2: float
) -> Polygon:
    """Create an exact axis-aligned square in EPSG:2154 with a target area in km^2."""
    side_m = math.sqrt(area_km2 * 1_000_000.0)
    return box(origin_x, origin_y, origin_x + side_m, origin_y + side_m)


def _synthetic_petite_couronne_gdf(*, crs: str | None = "EPSG:2154") -> gpd.GeoDataFrame:
    """Build 4 synthetic non-overlapping department polygons with realistic EPSG:2154 areas."""
    base_x, base_y = 650_000.0, 6_860_000.0
    rows = [
        {
            "code_insee": "75",
            "nom_officiel": "Paris",
            "geometry": _square_in_lambert93(
                base_x, base_y, PETITE_COURONNE_REFERENCE_AREAS_KM2["75"]
            ),
        },
        {
            "code_insee": "92",
            "nom_officiel": "Hauts-de-Seine",
            "geometry": _square_in_lambert93(
                base_x - 20_000.0, base_y, PETITE_COURONNE_REFERENCE_AREAS_KM2["92"]
            ),
        },
        {
            "code_insee": "93",
            "nom_officiel": "Seine-Saint-Denis",
            "geometry": _square_in_lambert93(
                base_x, base_y + 20_000.0, PETITE_COURONNE_REFERENCE_AREAS_KM2["93"]
            ),
        },
        {
            "code_insee": "94",
            "nom_officiel": "Val-de-Marne",
            "geometry": _square_in_lambert93(
                base_x, base_y - 20_000.0, PETITE_COURONNE_REFERENCE_AREAS_KM2["94"]
            ),
        },
    ]
    return gpd.GeoDataFrame(rows, crs=crs)


def test_valid_vector_layer_and_admin_boundaries_geojson_and_gpkg(
    tmp_path: Path,
) -> None:
    gdf_2154 = _synthetic_petite_couronne_gdf(crs="EPSG:2154")
    gdf_4326 = gdf_2154.to_crs("EPSG:4326")

    geojson_path = tmp_path / "petite_couronne.geojson"
    gdf_4326.to_file(geojson_path, driver="GeoJSON", engine="pyogrio")

    gpkg_path = tmp_path / "petite_couronne.gpkg"
    gdf_2154.to_file(gpkg_path, layer="departements", driver="GPKG", engine="pyogrio")

    report_geojson = validate_admin_boundaries(
        geojson_path,
        required_columns=("nom_officiel",),
    )
    assert report_geojson.is_valid is True
    assert report_geojson.status == ValidationStatus.PASSED
    assert report_geojson.metrics["crs"] == "EPSG:4326"
    assert report_geojson.metrics["feature_count"] == 4
    admin_m = report_geojson.metrics["admin_boundaries"]
    assert admin_m["observed_codes"] == ["75", "92", "93", "94"]
    assert admin_m["total_area_km2"] == pytest.approx(762.2, abs=0.5)

    report_gpkg = validate_admin_boundaries(
        gpkg_path,
        layer="departements",
        expected_crs="EPSG:2154",
    )
    assert report_gpkg.is_valid is True
    assert report_gpkg.metrics["crs"] == "EPSG:2154"
    assert report_gpkg.metrics["layer"] == "departements"


def test_missing_file_and_unreadable_vector_file(tmp_path: Path) -> None:
    missing_report = validate_vector_layer(tmp_path / "absent.geojson")
    assert missing_report.is_valid is False
    assert any(i.code == "FILE_NOT_FOUND" for i in missing_report.errors)

    corrupt_path = tmp_path / "corrupt.gpkg"
    corrupt_path.write_bytes(b"not-a-valid-sqlite-geopackage-payload")
    unreadable_report = validate_vector_layer(corrupt_path)
    assert unreadable_report.is_valid is False
    assert any(i.code == "UNREADABLE_VECTOR_FILE" for i in unreadable_report.errors)


def test_missing_crs_detected_on_geopackage_and_in_memory(tmp_path: Path) -> None:
    gdf_no_crs = _synthetic_petite_couronne_gdf(crs=None)
    gpkg_path = tmp_path / "no_crs.gpkg"
    gdf_no_crs.to_file(gpkg_path, driver="GPKG", engine="pyogrio")

    report = validate_admin_boundaries(gpkg_path)
    assert report.is_valid is False
    assert any(i.code == "MISSING_CRS" for i in report.errors)


def test_empty_and_null_geometries_are_flagged(tmp_path: Path) -> None:
    gdf = gpd.GeoDataFrame(
        {
            "id": [1, 2, 3],
            "geometry": [
                Point(2.3522, 48.8566),
                Point(),  # empty geometry
                None,     # null geometry
            ],
        },
        crs="EPSG:4326",
    )
    report = validate_geodataframe(
        gdf,
        expected_geometry_types=("Point",),
        required_columns=("id",),
    )
    codes = {i.code for i in report.errors}
    assert {"EMPTY_GEOMETRY", "NULL_GEOMETRY"} <= codes
    assert report.metrics["empty_geometry_count"] == 1
    assert report.metrics["null_geometry_count"] == 1

    # Also verify empty GeoPackage (0 features) triggers EMPTY_LAYER
    empty_gdf = gpd.GeoDataFrame({"id": []}, geometry=[], crs="EPSG:4326")
    empty_gpkg = tmp_path / "empty_layer.gpkg"
    empty_gdf.to_file(empty_gpkg, driver="GPKG", engine="pyogrio")
    empty_report = validate_vector_layer(empty_gpkg)
    assert empty_report.is_valid is False
    assert any(i.code == "EMPTY_LAYER" for i in empty_report.errors)


def test_invalid_bowtie_geometry_and_unexpected_geometry_type(tmp_path: Path) -> None:
    # Self-intersecting bowtie polygon
    bowtie = Polygon([(2.30, 48.80), (2.40, 48.90), (2.40, 48.80), (2.30, 48.90), (2.30, 48.80)])
    gdf = gpd.GeoDataFrame(
        {"code_insee": ["75", "92"], "geometry": [bowtie, Point(2.25, 48.85)]},
        crs="EPSG:4326",
    )
    gpkg_path = tmp_path / "invalid_geom.gpkg"
    gdf.to_file(gpkg_path, driver="GPKG", engine="pyogrio")

    report = validate_vector_layer(
        gpkg_path,
        expected_geometry_types=("Polygon", "MultiPolygon"),
    )
    codes = {i.code for i in report.errors}
    assert "INVALID_GEOMETRY" in codes
    assert "UNEXPECTED_GEOMETRY_TYPE" in codes
    assert report.metrics["invalid_geometry_count"] == 1


def test_missing_required_attribute_column(tmp_path: Path) -> None:
    gdf = gpd.GeoDataFrame(
        {"nom": ["Hopital Saint-Louis"], "geometry": [Point(2.368, 48.873)]},
        crs="EPSG:4326",
    )
    path = tmp_path / "pois.geojson"
    gdf.to_file(path, driver="GeoJSON", engine="pyogrio")

    report = validate_vector_layer(
        path,
        required_columns=("nom", "category", "osm_id"),
    )
    assert report.is_valid is False
    missing_issues = [i for i in report.errors if i.code == "MISSING_REQUIRED_COLUMNS"]
    assert len(missing_issues) == 1
    assert missing_issues[0].context["missing_columns"] == ["category", "osm_id"]


def test_admin_boundaries_missing_department_and_duplicate_code(tmp_path: Path) -> None:
    # Remove department 94 and duplicate department 75
    gdf = _synthetic_petite_couronne_gdf(crs="EPSG:2154")
    gdf_bad = gdf[gdf["code_insee"] != "94"].copy()
    gdf_bad = gpd.GeoDataFrame(
        [*gdf_bad.to_dict("records"), gdf[gdf["code_insee"] == "75"].iloc[0].to_dict()],
        crs="EPSG:2154",
    )
    path = tmp_path / "bad_codes.gpkg"
    gdf_bad.to_file(path, driver="GPKG", engine="pyogrio")

    report = validate_admin_boundaries(path)
    codes = {i.code for i in report.errors}
    assert "MISSING_ADMIN_CODES" in codes
    assert "DUPLICATE_ADMIN_CODE" in codes
    assert report.metrics["admin_boundaries"]["missing_codes"] == ["94"]
    assert report.metrics["admin_boundaries"]["duplicate_codes"] == ["75"]


def test_admin_boundaries_implausible_area_is_rejected(tmp_path: Path) -> None:
    gdf = _synthetic_petite_couronne_gdf(crs="EPSG:2154")
    # Replace Paris (expected ~105.4 km^2) with a tiny 1 km^2 polygon
    gdf.loc[gdf["code_insee"] == "75", "geometry"] = _square_in_lambert93(
        650_000.0, 6_860_000.0, 1.0
    )
    path = tmp_path / "bad_area.gpkg"
    gdf.to_file(path, driver="GPKG", engine="pyogrio")

    report = validate_admin_boundaries(path)
    assert report.is_valid is False
    area_errors = [i for i in report.errors if i.code == "IMPLAUSIBLE_ADMIN_AREA"]
    assert len(area_errors) == 1
    assert area_errors[0].context["admin_code"] == "75"


def test_geometry_outside_reference_boundary_with_reprojection(tmp_path: Path) -> None:
    # Reference polygon in EPSG:2154 covering central Paris box
    ref_polygon = box(645_000.0, 6_855_000.0, 660_000.0, 6_870_000.0)
    ref_gdf = gpd.GeoDataFrame({"name": ["study_area"]}, geometry=[ref_polygon], crs="EPSG:2154")

    # Layer in EPSG:4326: one point inside Paris, one point in Lyon (clearly outside!)
    pois = gpd.GeoDataFrame(
        {
            "name": ["Chatelet", "Lyon Part-Dieu"],
            "geometry": [Point(2.3470, 48.8584), Point(4.8594, 45.7606)],
        },
        crs="EPSG:4326",
    )
    path = tmp_path / "pois_ref_check.geojson"
    pois.to_file(path, driver="GeoJSON", engine="pyogrio")

    report_strict = validate_vector_layer(
        path,
        reference_geometry=ref_gdf,
        spatial_predicate="within",
        out_of_reference_severity=ValidationSeverity.ERROR,
    )
    assert report_strict.is_valid is False
    assert any(i.code == "OUTSIDE_REFERENCE_GEOMETRY" for i in report_strict.errors)
    assert report_strict.metrics["reference_check"]["matching_count"] == 1
    assert report_strict.metrics["reference_check"]["outside_count"] == 1

    # Also verify warning severity option works cleanly for non-blocking diagnostics
    report_warn = validate_vector_layer(
        path,
        reference_geometry=ref_polygon,
        reference_crs="EPSG:2154",
        spatial_predicate="intersects",
        out_of_reference_severity=ValidationSeverity.WARNING,
    )
    assert report_warn.is_valid is True
    assert report_warn.status == ValidationStatus.PASSED_WITH_WARNINGS
    assert any(i.code == "OUTSIDE_REFERENCE_GEOMETRY" for i in report_warn.warnings)
