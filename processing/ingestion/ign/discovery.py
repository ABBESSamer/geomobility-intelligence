"""WFS 2.0.0 discovery for IGN Géoplateforme ADMIN EXPRESS COG 2026."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import re
from urllib.parse import urlencode
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

import httpx

from processing.common.config import HttpClientConfig
from processing.common.exceptions import DownloadError
from processing.common.logging import get_logger
from processing.common.metadata import LicenseInfo, LicenseStatus

logger = get_logger("ign.discovery")

IGN_GEOPLATEFORME_URL = "https://data.geopf.fr/"
IGN_WFS_URL = "https://data.geopf.fr/wfs/ows"
IGN_ADMIN_EXPRESS_2026_DEPT_LAYER = "ADMINEXPRESS-COG.2026:departement"
IGN_ADMIN_EXPRESS_2026_VINTAGE = "2026-01-01"
IGN_SOURCE_ORGANIZATION = (
    "IGN (Institut national de l'information géographique et forestière)"
)
ETALAB_LO_V2_URL = "https://www.etalab.gouv.fr/licence-ouverte-open-licence"
IGN_ADMIN_EXPRESS_2026_ATTRIBUTION = (
    "© IGN — ADMIN EXPRESS COG 2026 (Géoplateforme, Licence Ouverte v2.0)"
)

_WFS_NS = {
    "wfs": "http://www.opengis.net/wfs/2.0",
    "ows": "http://www.opengis.net/ows/1.1",
}
_VINTAGE_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


@dataclass(frozen=True)
class DiscoveredIgnWfsLayer:
    """Verified WFS 2.0.0 layer metadata discovered from IGN Géoplateforme."""

    service_url: str
    wfs_version: str
    layer_name: str
    title: str
    geographic_vintage: str
    default_crs: str
    available_crs: tuple[str, ...]
    output_formats: tuple[str, ...]
    geojson_format: str
    fields: dict[str, str]
    code_field: str
    name_field: str | None
    geometry_field: str | None
    supports_fes_filter: bool
    matched_count: int | None
    total_layer_count: int | None
    license: LicenseInfo


def build_fes_in_filter(field_name: str, values: Sequence[str]) -> str:
    """Build a standard OGC FES 2.0 XML filter matching ``field_name`` in ``values``."""
    cleaned = [str(v).strip() for v in values if str(v).strip()]
    if not cleaned:
        raise ValueError("values must contain at least one non-empty value.")

    safe_field = xml_escape(field_name)
    clauses = [
        (
            "<fes:PropertyIsEqualTo>"
            f"<fes:ValueReference>{safe_field}</fes:ValueReference>"
            f"<fes:Literal>{xml_escape(val)}</fes:Literal>"
            "</fes:PropertyIsEqualTo>"
        )
        for val in cleaned
    ]
    body = clauses[0] if len(clauses) == 1 else f"<fes:Or>{''.join(clauses)}</fes:Or>"
    return f'<fes:Filter xmlns:fes="http://www.opengis.net/fes/2.0">{body}</fes:Filter>'


def build_wfs_getfeature_url(
    layer: DiscoveredIgnWfsLayer,
    *,
    department_codes: Sequence[str] | None = None,
    srs_name: str = "EPSG:4326",
    use_server_filter: bool = True,
) -> str:
    """Construct a deterministic WFS 2.0.0 GetFeature URL requesting GeoJSON."""
    params: dict[str, str] = {
        "SERVICE": "WFS",
        "VERSION": layer.wfs_version,
        "REQUEST": "GetFeature",
        "TYPENAMES": layer.layer_name,
        "OUTPUTFORMAT": layer.geojson_format,
        "SRSNAME": srs_name,
    }
    if use_server_filter and layer.supports_fes_filter and department_codes:
        params["FILTER"] = build_fes_in_filter(layer.code_field, department_codes)
    return f"{layer.service_url}?{urlencode(params)}"


def _normalize_crs_label(raw_crs: str) -> str:
    cleaned = raw_crs.strip()
    match = re.search(r"EPSG::?(\d+)$", cleaned, re.IGNORECASE)
    if match:
        return f"EPSG:{match.group(1)}"
    return cleaned


def _identify_code_field(fields: dict[str, str]) -> str:
    """Identify the department INSEE code attribute from DescribeFeatureType XSD."""
    lower_map = {name.lower(): name for name in fields}
    for exact in ("code_insee", "insee_dep", "code_dept", "code_departement"):
        if exact in lower_map:
            return lower_map[exact]
    for name in fields:
        low = name.lower()
        if ("insee" in low or "code" in low) and not any(
            excluded in low for excluded in ("region", "siren", "epci", "arrond")
        ):
            return name
    raise DownloadError(
        f"Unable to identify department code attribute in WFS schema fields: {sorted(fields.keys())}."
    )


def _identify_name_field(fields: dict[str, str]) -> str | None:
    lower_map = {name.lower(): name for name in fields}
    for candidate in ("nom_officiel", "nom", "nom_m", "libelle"):
        if candidate in lower_map:
            return lower_map[candidate]
    for name in fields:
        if "nom" in name.lower():
            return name
    return None


def _identify_geometry_field(fields: dict[str, str]) -> str | None:
    for name, xsd_type in fields.items():
        if "gml:" in xsd_type.lower() or "geom" in name.lower():
            return name
    return None


def _parse_capabilities(
    xml_bytes: bytes, *, layer_name: str, service_url: str
) -> tuple[str, str, tuple[str, ...], tuple[str, ...], str]:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise DownloadError(
            f"Invalid XML returned by WFS GetCapabilities: {exc}",
            url=service_url,
        ) from exc

    if root.tag.endswith("ExceptionReport"):
        raise DownloadError(
            f"WFS GetCapabilities returned an OWS ExceptionReport for '{service_url}'.",
            url=service_url,
        )

    output_formats: list[str] = []
    for el in root.findall(
        ".//ows:Operation[@name='GetFeature']//ows:Parameter[@name='outputFormat']//ows:Value",
        _WFS_NS,
    ):
        if el.text and el.text.strip():
            output_formats.append(el.text.strip())

    target_ft: ET.Element | None = None
    for ft in root.findall(".//wfs:FeatureType", _WFS_NS):
        name_el = ft.find("wfs:Name", _WFS_NS)
        if name_el is not None and name_el.text and name_el.text.strip() == layer_name:
            target_ft = ft
            break

    if target_ft is None:
        raise DownloadError(
            f"WFS layer '{layer_name}' was not found in GetCapabilities from '{service_url}'.",
            url=service_url,
        )

    # Also inspect FeatureType-specific formats if present
    for el in target_ft.findall(".//wfs:Format", _WFS_NS):
        if el.text and el.text.strip() and el.text.strip() not in output_formats:
            output_formats.append(el.text.strip())

    geojson_format: str | None = None
    for candidate in ("application/json", "json", "application/geo+json"):
        for fmt in output_formats:
            if fmt.lower() == candidate:
                geojson_format = fmt
                break
        if geojson_format is not None:
            break

    if geojson_format is None:
        raise DownloadError(
            f"WFS service '{service_url}' does not advertise GeoJSON outputFormat "
            f"(available: {output_formats}).",
            url=service_url,
        )

    title = (target_ft.findtext("wfs:Title", default=layer_name, namespaces=_WFS_NS) or layer_name).strip()
    raw_default_crs = (
        target_ft.findtext("wfs:DefaultCRS", default="EPSG:4326", namespaces=_WFS_NS)
        or "EPSG:4326"
    ).strip()
    default_crs = _normalize_crs_label(raw_default_crs)
    other_crs = [
        _normalize_crs_label(el.text)
        for el in target_ft.findall("wfs:OtherCRS", _WFS_NS)
        if el.text and el.text.strip()
    ]
    available_crs = tuple(dict.fromkeys([default_crs, *other_crs]))

    return title, default_crs, available_crs, tuple(output_formats), geojson_format


def _parse_describe_feature_type(
    xml_bytes: bytes, *, layer_name: str, service_url: str
) -> dict[str, str]:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise DownloadError(
            f"Invalid XSD XML returned by WFS DescribeFeatureType for '{layer_name}': {exc}",
            url=service_url,
        ) from exc

    if root.tag.endswith("ExceptionReport"):
        raise DownloadError(
            f"WFS DescribeFeatureType returned an OWS ExceptionReport for '{layer_name}'.",
            url=service_url,
        )

    fields: dict[str, str] = {}
    short_layer = layer_name.split(":")[-1]
    for el in root.iter():
        if not el.tag.endswith("}element"):
            continue
        name = el.attrib.get("name")
        xsd_type = el.attrib.get("type")
        if not name or not xsd_type:
            continue
        # Skip the top-level FeatureType element declaration itself
        if name == short_layer and el.attrib.get("substitutionGroup"):
            continue
        fields[name] = xsd_type

    if not fields:
        raise DownloadError(
            f"No feature attributes parsed from DescribeFeatureType for '{layer_name}'.",
            url=service_url,
        )
    return fields


def _parse_hits_count(xml_bytes: bytes) -> int | None:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    if root.tag.endswith("ExceptionReport"):
        return None
    matched = root.attrib.get("numberMatched")
    if matched is not None and matched.isdigit():
        return int(matched)
    return None


def discover_ign_wfs_layer(
    http_config: HttpClientConfig | None = None,
    *,
    service_url: str = IGN_WFS_URL,
    layer_name: str = IGN_ADMIN_EXPRESS_2026_DEPT_LAYER,
    department_codes: Sequence[str] = ("75", "92", "93", "94"),
    check_filter_support: bool = True,
    client: httpx.Client | None = None,
) -> DiscoveredIgnWfsLayer:
    """Discover and verify IGN ADMIN EXPRESS COG 2026 WFS layer schema and filter support."""
    cfg = http_config or HttpClientConfig()
    owns_client = client is None
    timeout = httpx.Timeout(
        timeout=max(cfg.timeout_seconds, 60.0),
        connect=cfg.connect_timeout_seconds,
    )
    active_client = client or httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": cfg.user_agent},
    )

    try:
        logger.info("Querying IGN WFS GetCapabilities at %s", service_url)
        cap_resp = active_client.get(
            service_url,
            params={"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetCapabilities"},
        )
        if cap_resp.status_code != 200:
            raise DownloadError(
                f"IGN WFS GetCapabilities failed with HTTP {cap_resp.status_code}.",
                url=service_url,
                status_code=cap_resp.status_code,
            )

        title, default_crs, available_crs, output_formats, geojson_format = (
            _parse_capabilities(
                cap_resp.content, layer_name=layer_name, service_url=service_url
            )
        )

        logger.info("Querying IGN WFS DescribeFeatureType for %s", layer_name)
        desc_resp = active_client.get(
            service_url,
            params={
                "SERVICE": "WFS",
                "VERSION": "2.0.0",
                "REQUEST": "DescribeFeatureType",
                "TYPENAMES": layer_name,
            },
        )
        if desc_resp.status_code != 200:
            raise DownloadError(
                f"IGN WFS DescribeFeatureType failed with HTTP {desc_resp.status_code}.",
                url=service_url,
                status_code=desc_resp.status_code,
            )

        fields = _parse_describe_feature_type(
            desc_resp.content, layer_name=layer_name, service_url=service_url
        )
        code_field = _identify_code_field(fields)
        name_field = _identify_name_field(fields)
        geometry_field = _identify_geometry_field(fields)

        vintage_match = _VINTAGE_DATE_RE.search(title)
        vintage = vintage_match.group(1) if vintage_match else IGN_ADMIN_EXPRESS_2026_VINTAGE

        supports_fes_filter = False
        matched_count: int | None = None
        total_layer_count: int | None = None

        if check_filter_support:
            try:
                hits_all = active_client.get(
                    service_url,
                    params={
                        "SERVICE": "WFS",
                        "VERSION": "2.0.0",
                        "REQUEST": "GetFeature",
                        "TYPENAMES": layer_name,
                        "RESULTTYPE": "hits",
                    },
                )
                if hits_all.status_code == 200:
                    total_layer_count = _parse_hits_count(hits_all.content)
            except httpx.HTTPError:
                pass

            if department_codes:
                fes_xml = build_fes_in_filter(code_field, department_codes)
                try:
                    hits_fes = active_client.get(
                        service_url,
                        params={
                            "SERVICE": "WFS",
                            "VERSION": "2.0.0",
                            "REQUEST": "GetFeature",
                            "TYPENAMES": layer_name,
                            "RESULTTYPE": "hits",
                            "FILTER": fes_xml,
                        },
                    )
                    if hits_fes.status_code == 200:
                        parsed_count = _parse_hits_count(hits_fes.content)
                        if parsed_count is not None and parsed_count > 0:
                            supports_fes_filter = True
                            matched_count = parsed_count
                except httpx.HTTPError as exc:
                    logger.warning(
                        "FES 2.0 server-side filter probe failed (%s); falling back to full-layer fetch + local selection.",
                        exc,
                    )

        license_info = LicenseInfo(
            status=LicenseStatus.VERIFIED,
            name="Licence Ouverte / Open Licence v2.0",
            url=ETALAB_LO_V2_URL,
            attribution=IGN_ADMIN_EXPRESS_2026_ATTRIBUTION,
        )

        return DiscoveredIgnWfsLayer(
            service_url=service_url,
            wfs_version="2.0.0",
            layer_name=layer_name,
            title=title,
            geographic_vintage=vintage,
            default_crs=default_crs,
            available_crs=available_crs,
            output_formats=output_formats,
            geojson_format=geojson_format,
            fields=fields,
            code_field=code_field,
            name_field=name_field,
            geometry_field=geometry_field,
            supports_fes_filter=supports_fes_filter,
            matched_count=matched_count,
            total_layer_count=total_layer_count,
            license=license_info,
        )
    except httpx.HTTPError as exc:
        raise DownloadError(
            f"HTTP error during IGN WFS discovery: {exc}",
            url=service_url,
        ) from exc
    finally:
        if owns_client:
            active_client.close()
