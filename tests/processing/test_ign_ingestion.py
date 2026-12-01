"""Offline unit tests for IGN ADMIN EXPRESS COG 2026 WFS discovery and ingestion."""

from __future__ import annotations

import math
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import geopandas as gpd
import httpx
import pytest
from shapely.geometry import Polygon, box

from processing.common.config import load_acquisition_config
from processing.common.exceptions import (
    ConfigurationError,
    DownloadError,
    VintageMismatchError,
)
from processing.common.metadata import (
    DatasetMetadata,
    LicenseStatus,
    ValidationStatus,
    assert_matching_vintage,
    load_metadata,
)
from processing.ingestion.ign.discovery import (
    IGN_ADMIN_EXPRESS_2026_DEPT_LAYER,
    IGN_WFS_URL,
    build_fes_in_filter,
    discover_ign_wfs_layer,
)
from processing.ingestion.ign.ingestor import (
    DEFAULT_INTERIM_GPKG_L93,
    DEFAULT_INTERIM_GPKG_WGS84,
    DEPARTMENTS_LAYER_NAME,
    STUDY_AREA_UNION_LAYER_NAME,
    IgnAdminExpressIngestor,
)
from processing.validation.spatial import PETITE_COURONNE_REFERENCE_AREAS_KM2

SAMPLE_CAPABILITIES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<wfs:WFS_Capabilities version="2.0.0"
  xmlns:wfs="http://www.opengis.net/wfs/2.0"
  xmlns:ows="http://www.opengis.net/ows/1.1">
  <ows:OperationsMetadata>
    <ows:Operation name="GetFeature">
      <ows:Parameter name="outputFormat">
        <ows:AllowedValues>
          <ows:Value>application/gml+xml; version=3.2</ows:Value>
          <ows:Value>application/json</ows:Value>
          <ows:Value>SHAPE-ZIP</ows:Value>
        </ows:AllowedValues>
      </ows:Parameter>
    </ows:Operation>
  </ows:OperationsMetadata>
  <wfs:FeatureTypeList>
    <wfs:FeatureType>
      <wfs:Name>ADMINEXPRESS-COG.2026:departement</wfs:Name>
      <wfs:Title>ADMINEXPRESS COG 2026 Département ; édition 2026-01-01</wfs:Title>
      <wfs:DefaultCRS>urn:ogc:def:crs:EPSG::4326</wfs:DefaultCRS>
      <wfs:OtherCRS>urn:ogc:def:crs:EPSG::2154</wfs:OtherCRS>
    </wfs:FeatureType>
  </wfs:FeatureTypeList>
</wfs:WFS_Capabilities>
"""

SAMPLE_DESCRIBE_XSD = """<?xml version="1.0" encoding="UTF-8"?>
<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema"
  xmlns:gml="http://www.opengis.net/gml/3.2"
  targetNamespace="http://ADMINEXPRESS-COG.2026">
  <xsd:complexType name="departementType">
    <xsd:sequence>
      <xsd:element name="cleabs" type="xsd:string"/>
      <xsd:element name="nom_officiel" type="xsd:string"/>
      <xsd:element name="code_insee" type="xsd:string"/>
      <xsd:element name="code_insee_de_la_region" type="xsd:string"/>
      <xsd:element name="code_siren" type="xsd:string"/>
      <xsd:element name="geometrie" type="gml:MultiSurfacePropertyType"/>
    </xsd:sequence>
  </xsd:complexType>
  <xsd:element name="departement" substitutionGroup="gml:AbstractFeature" type="departementType"/>
</xsd:schema>
"""

SAMPLE_HITS_ALL_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
    'numberMatched="101" numberReturned="0"/>'
)
SAMPLE_HITS_FILTERED_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
    'numberMatched="4" numberReturned="0"/>'
)


def _square_l93(ox: float, oy: float, area_km2: float) -> Polygon:
    side = math.sqrt(area_km2 * 1_000_000.0)
    return box(ox, oy, ox + side, oy + side)


def _synthetic_departments_geojson_bytes(
    *,
    include_extra_depts: bool = False,
    drop_code: str | None = None,
    duplicate_code: str | None = None,
    corrupt_geometry_code: str | None = None,
) -> bytes:
    base_x, base_y = 650_000.0, 6_860_000.0
    rows = [
        {
            "cleabs": "DEPARTEM0000000000000075",
            "code_insee": "75",
            "nom_officiel": "Paris",
            "code_insee_de_la_region": "11",
            "geometry": _square_l93(
                base_x, base_y, PETITE_COURONNE_REFERENCE_AREAS_KM2["75"]
            ),
        },
        {
            "cleabs": "DEPARTEM0000000000000092",
            "code_insee": "92",
            "nom_officiel": "Hauts-de-Seine",
            "code_insee_de_la_region": "11",
            "geometry": _square_l93(
                base_x - 20_000.0, base_y, PETITE_COURONNE_REFERENCE_AREAS_KM2["92"]
            ),
        },
        {
            "cleabs": "DEPARTEM0000000000000093",
            "code_insee": "93",
            "nom_officiel": "Seine-Saint-Denis",
            "code_insee_de_la_region": "11",
            "geometry": _square_l93(
                base_x, base_y + 20_000.0, PETITE_COURONNE_REFERENCE_AREAS_KM2["93"]
            ),
        },
        {
            "cleabs": "DEPARTEM0000000000000094",
            "code_insee": "94",
            "nom_officiel": "Val-de-Marne",
            "code_insee_de_la_region": "11",
            "geometry": _square_l93(
                base_x, base_y - 20_000.0, PETITE_COURONNE_REFERENCE_AREAS_KM2["94"]
            ),
        },
    ]
    if include_extra_depts:
        rows.append(
            {
                "cleabs": "DEPARTEM0000000000000077",
                "code_insee": "77",
                "nom_officiel": "Seine-et-Marne",
                "code_insee_de_la_region": "11",
                "geometry": _square_l93(base_x + 40_000.0, base_y, 200.0),
            }
        )
    if drop_code is not None:
        rows = [r for r in rows if r["code_insee"] != drop_code]
    if duplicate_code is not None:
        match = next(r for r in rows if r["code_insee"] == duplicate_code)
        rows.append(dict(match))
    if corrupt_geometry_code is not None:
        for r in rows:
            if r["code_insee"] == corrupt_geometry_code:
                # Self-intersecting bowtie in EPSG:2154
                r["geometry"] = Polygon(
                    [
                        (base_x, base_y),
                        (base_x + 10_000.0, base_y + 10_000.0),
                        (base_x + 10_000.0, base_y),
                        (base_x, base_y + 10_000.0),
                        (base_x, base_y),
                    ]
                )

    gdf_wgs84 = gpd.GeoDataFrame(rows, crs="EPSG:2154").to_crs("EPSG:4326")
    return gdf_wgs84.to_json().encode("utf-8")


def _mock_wfs_transport(
    geojson_bytes: bytes,
    *,
    capabilities_xml: str = SAMPLE_CAPABILITIES_XML,
    describe_xsd: str = SAMPLE_DESCRIBE_XSD,
    fes_supported: bool = True,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        qs = parse_qs(urlparse(str(request.url)).query)
        req_type = (qs.get("REQUEST") or [""])[0]

        if req_type == "GetCapabilities":
            return httpx.Response(200, content=capabilities_xml.encode("utf-8"))
        if req_type == "DescribeFeatureType":
            return httpx.Response(200, content=describe_xsd.encode("utf-8"))
        if req_type == "GetFeature":
            if (qs.get("RESULTTYPE") or [""])[0] == "hits":
                if "FILTER" in qs:
                    if not fes_supported:
                        return httpx.Response(
                            400,
                            content=b'<ows:ExceptionReport xmlns:ows="http://www.opengis.net/ows/1.1"/>',
                        )
                    return httpx.Response(
                        200, content=SAMPLE_HITS_FILTERED_XML.encode("utf-8")
                    )
                return httpx.Response(
                    200, content=SAMPLE_HITS_ALL_XML.encode("utf-8")
                )
            return httpx.Response(
                200,
                content=geojson_bytes,
                headers={"content-type": "application/json"},
            )
        return httpx.Response(404, text=f"Unhandled WFS request: {request.url}")

    return httpx.MockTransport(handler)


def test_discover_ign_wfs_layer_identifies_schema_and_fes_support() -> None:
    geojson_bytes = _synthetic_departments_geojson_bytes()
    with httpx.Client(transport=_mock_wfs_transport(geojson_bytes)) as client:
        layer = discover_ign_wfs_layer(client=client)

    assert layer.layer_name == IGN_ADMIN_EXPRESS_2026_DEPT_LAYER
    assert layer.geographic_vintage == "2026-01-01"
    assert layer.default_crs == "EPSG:4326"
    assert "EPSG:2154" in layer.available_crs
    assert layer.geojson_format == "application/json"
    assert layer.code_field == "code_insee"
    assert layer.name_field == "nom_officiel"
    assert layer.geometry_field == "geometrie"
    assert layer.supports_fes_filter is True
    assert layer.matched_count == 4
    assert layer.total_layer_count == 101
    assert layer.license.status == LicenseStatus.VERIFIED
    assert "Licence Ouverte" in (layer.license.name or "")

    fes_xml = build_fes_in_filter("code_insee", ["75", "92"])
    assert "<fes:ValueReference>code_insee</fes:ValueReference>" in fes_xml
    assert "<fes:Literal>75</fes:Literal>" in fes_xml


def test_discover_ign_handles_alternative_code_field_and_invalid_wfs_responses() -> None:
    alt_xsd = SAMPLE_DESCRIBE_XSD.replace('name="code_insee"', 'name="insee_dep"')
    with httpx.Client(
        transport=_mock_wfs_transport(b"{}", describe_xsd=alt_xsd)
    ) as client:
        layer = discover_ign_wfs_layer(client=client)
        assert layer.code_field == "insee_dep"

    # Malformed XML in GetCapabilities -> DownloadError
    with httpx.Client(
        transport=_mock_wfs_transport(b"{}", capabilities_xml="<not-valid-xml")
    ) as client:
        with pytest.raises(DownloadError, match="Invalid XML"):
            discover_ign_wfs_layer(client=client)

    # Missing target layer in GetCapabilities -> DownloadError
    missing_layer_cap = SAMPLE_CAPABILITIES_XML.replace(
        "ADMINEXPRESS-COG.2026:departement", "OTHER:layer"
    )
    with httpx.Client(
        transport=_mock_wfs_transport(b"{}", capabilities_xml=missing_layer_cap)
    ) as client:
        with pytest.raises(DownloadError, match="was not found"):
            discover_ign_wfs_layer(client=client)

    # OWS ExceptionReport in DescribeFeatureType -> DownloadError
    exc_xml = '<ows:ExceptionReport xmlns:ows="http://www.opengis.net/ows/1.1"/>'
    with httpx.Client(
        transport=_mock_wfs_transport(b"{}", describe_xsd=exc_xml)
    ) as client:
        with pytest.raises(DownloadError, match="ExceptionReport"):
            discover_ign_wfs_layer(client=client)


def test_ign_ingestor_end_to_end_geopackages_metadata_and_overwrite_protection(
    tmp_path: Path,
) -> None:
    # Include extra department 77 and disable FES server filter to test local selection fallback
    # while confirming the raw file remains unmodified!
    raw_geojson = _synthetic_departments_geojson_bytes(include_extra_depts=True)
    config = load_acquisition_config(data_root=tmp_path / "data", project_root=tmp_path)

    with httpx.Client(
        transport=_mock_wfs_transport(raw_geojson, fes_supported=False)
    ) as client:
        ingestor = IgnAdminExpressIngestor(config, client=client)
        result = ingestor.acquire()

        # Raw file preserved unmodified (still contains all 5 features!)
        assert result.artifact_path == tmp_path / "data" / "raw" / "ign" / "ign_admin_express_cog_2026.geojson"
        assert result.artifact_path.read_bytes() == raw_geojson
        raw_loaded = gpd.read_file(result.artifact_path, engine="pyogrio")
        assert len(raw_loaded) == 5

        # Validation passes on derived 4-department GeoPackages
        assert result.validation_report.is_valid is True
        assert result.validation_report.status == ValidationStatus.PASSED
        assert result.validation_report.metrics["admin_boundaries"]["observed_codes"] == [
            "75",
            "92",
            "93",
            "94",
        ]
        assert result.validation_report.metrics["union_coherence"]["symmetric_diff_m2"] < 1.0

        # Both CRS-explicit GeoPackages exist with both layers
        gpkg_4326 = tmp_path / "data" / "interim" / "ign" / DEFAULT_INTERIM_GPKG_WGS84
        gpkg_2154 = tmp_path / "data" / "interim" / "ign" / DEFAULT_INTERIM_GPKG_L93
        assert gpkg_4326.is_file()
        assert gpkg_2154.is_file()

        dept_4326 = gpd.read_file(gpkg_4326, layer=DEPARTMENTS_LAYER_NAME, engine="pyogrio")
        union_4326 = gpd.read_file(gpkg_4326, layer=STUDY_AREA_UNION_LAYER_NAME, engine="pyogrio")
        dept_2154 = gpd.read_file(gpkg_2154, layer=DEPARTMENTS_LAYER_NAME, engine="pyogrio")
        union_2154 = gpd.read_file(gpkg_2154, layer=STUDY_AREA_UNION_LAYER_NAME, engine="pyogrio")

        assert len(dept_4326) == 4
        assert len(union_4326) == 1
        assert dept_4326.crs.to_epsg() == 4326
        assert union_4326.crs.to_epsg() == 4326
        assert dept_2154.crs.to_epsg() == 2154
        assert union_2154.crs.to_epsg() == 2154
        assert set(dept_4326["geographic_vintage"]) == {"2026-01-01"}

        # Metadata JSON persisted with verified LO v2.0 license and 2026-01-01 vintage
        meta = load_metadata(result.metadata_path)
        assert meta.source_key == "ign"
        assert meta.geographic_vintage == "2026-01-01"
        assert meta.license.status == LicenseStatus.VERIFIED
        assert meta.license.name == "Licence Ouverte / Open Licence v2.0"
        assert meta.validation_status == ValidationStatus.PASSED
        assert [e.step for e in meta.processing_history] == [
            "discover_wfs",
            "download",
            "derive_geopackages",
            "validate",
        ]

        # Vintage guard catches mismatch against INSEE 2023 (2025-01-01)
        insee_meta = DatasetMetadata(
            dataset_name="insee_pop_2023",
            dataset_version="2023",
            source_key="insee",
            source_organization="INSEE",
            official_source_url="https://www.insee.fr/fr/statistiques/9054349",
            geographic_vintage="2025-01-01",
            file_name="pop.zip",
            file_path="data/raw/insee/pop.zip",
            file_format="zip",
            file_size_bytes=100,
            checksum="a" * 64,
            geographic_coverage="Paris and Petite Couronne",
        )
        with pytest.raises(VintageMismatchError, match="2026-01-01.*2025-01-01"):
            assert_matching_vintage(meta, insee_meta)

        # Validation Markdown report exists
        report_md = tmp_path / "data" / "metadata" / "ign_admin_express_cog_2026.validation_report.md"
        assert report_md.is_file()
        assert "IGN Admin Express Validation Report" in report_md.read_text(encoding="utf-8")

        # Overwrite protection on raw file
        with pytest.raises(DownloadError, match="overwrite=False"):
            ingestor.acquire()


def test_ign_ingestor_detects_missing_dept_duplicate_and_invalid_geometry(
    tmp_path: Path,
) -> None:
    config = load_acquisition_config(data_root=tmp_path / "data", project_root=tmp_path)

    # Missing dept 94 + duplicate 75
    bad_codes_bytes = _synthetic_departments_geojson_bytes(
        drop_code="94", duplicate_code="75"
    )
    with httpx.Client(transport=_mock_wfs_transport(bad_codes_bytes)) as client:
        res_codes = IgnAdminExpressIngestor(config, client=client).acquire(
            raw_filename="bad_codes.geojson"
        )
    codes = {i.code for i in res_codes.validation_report.errors}
    assert "MISSING_ADMIN_CODES" in codes
    assert "DUPLICATE_ADMIN_CODE" in codes

    # Invalid bowtie geometry on 75
    bad_geom_bytes = _synthetic_departments_geojson_bytes(corrupt_geometry_code="75")
    with httpx.Client(transport=_mock_wfs_transport(bad_geom_bytes)) as client:
        res_geom = IgnAdminExpressIngestor(config, client=client).acquire(
            raw_filename="bad_geom.geojson"
        )
    assert res_geom.validation_report.is_valid is False
    assert any(i.code == "INVALID_GEOMETRY" for i in res_geom.validation_report.errors)


def test_config_resolve_boundary_file_refuses_missing_boundary_without_bbox_fallback(
    tmp_path: Path,
) -> None:
    config = load_acquisition_config(data_root=tmp_path / "data", project_root=tmp_path)
    assert config.study_area.allow_bbox_fallback is False
    assert config.study_area.boundary_file is not None

    # File does not exist in tmp_path -> must fail explicitly (no bbox fallback)
    with pytest.raises(ConfigurationError, match="boundary file not found"):
        config.resolve_boundary_file(must_exist=True)
