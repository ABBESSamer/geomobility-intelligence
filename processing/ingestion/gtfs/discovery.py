"""Official source discovery for Île-de-France Mobilités static GTFS."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import httpx

from processing.common.config import HttpClientConfig
from processing.common.exceptions import DownloadError
from processing.common.logging import get_logger
from processing.common.metadata import LicenseInfo, LicenseStatus

logger = get_logger("gtfs.discovery")

IDFM_DATAGOUV_DATASET_ID = "6449c52caeceb71273a42dd3"
IDFM_TRANSPORT_PAGE_URL = (
    "https://transport.data.gouv.fr/datasets/"
    "reseau-urbain-et-interurbain-dile-de-france-mobilites"
)
DATAGOUV_DATASET_API_TEMPLATE = "https://www.data.gouv.fr/api/1/datasets/{dataset_id}/"
TRANSPORT_DATASET_API_TEMPLATE = (
    "https://transport.data.gouv.fr/api/datasets/{dataset_id}"
)
MOBILITY_LICENCE_URL = (
    "https://wiki.lafabriquedesmobilites.fr/wiki/Licence_Mobilités"
)
IDFM_CHARTER_URL = (
    "https://prim.iledefrance-mobilites.fr/fr/chartes-et-prescriptions/"
    "prescriptions/en-resume"
)


@dataclass(frozen=True)
class DiscoveredGtfsResource:
    """Verified metadata for the official IDFM static GTFS downloadable resource."""

    dataset_id: str
    dataset_slug: str
    dataset_title: str
    official_dataset_url: str
    publisher_name: str
    resource_id: str
    resource_title: str
    download_url: str
    direct_url: str | None
    resource_format: str
    mime_type: str | None
    publication_date: date | None
    last_modified: datetime | None
    validity_start: date | None
    validity_end: date | None
    expected_size_bytes: int | None
    license: LicenseInfo
    update_frequency: str | None
    covered_area: str


def _parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _select_static_gtfs_resource(resources: list[dict[str, Any]]) -> dict[str, Any]:
    """Identify the official static GTFS archive resource (excluding RT/SIRI/NeTEx)."""
    candidates: list[dict[str, Any]] = []
    for res in resources:
        fmt = str(res.get("format") or "").strip().lower()
        res_type = str(res.get("type") or "").strip().lower()
        title = str(res.get("title") or "").strip().lower()
        url = str(res.get("url") or "").strip().lower()

        is_realtime = any(
            token in fmt or token in title or token in url
            for token in ("gtfs-rt", "gtfs_rt", "realtime", "temps réel", "siri")
        )
        if is_realtime:
            continue

        if fmt == "gtfs" and res_type == "main":
            candidates.append(res)

    if not candidates:
        raise DownloadError(
            "No official static GTFS resource (format='gtfs', type='main') "
            "was found in the dataset catalog response."
        )
    return candidates[0]


def _resolve_license(
    transport_licence: str | None,
    datagouv_license: str | None,
    publisher_name: str,
) -> LicenseInfo:
    """Resolve official license metadata without inventing unknown terms."""
    norm_transport = (transport_licence or "").strip().lower()
    norm_dg = (datagouv_license or "").strip().lower()

    if norm_transport == "mobility-licence":
        return LicenseInfo(
            status=LicenseStatus.VERIFIED,
            name="Licence Mobilités",
            url=MOBILITY_LICENCE_URL,
            attribution=(
                f"{publisher_name} — Horaires au format GTFS (via transport.data.gouv.fr, "
                f"Licence Mobilités; prescriptions: {IDFM_CHARTER_URL})"
            ),
        )
    if norm_dg in {"lov2", "fr-lo"}:
        return LicenseInfo(
            status=LicenseStatus.VERIFIED,
            name="Licence Ouverte / Open Licence v2.0",
            url="https://www.etalab.gouv.fr/licence-ouverte-open-licence",
            attribution=f"{publisher_name} — via data.gouv.fr",
        )
    if norm_dg == "odc-odbl":
        return LicenseInfo(
            status=LicenseStatus.VERIFIED,
            name="Open Data Commons Open Database License (ODbL)",
            url="https://opendatacommons.org/licenses/odbl/",
            attribution=f"{publisher_name} — via data.gouv.fr",
        )
    return LicenseInfo(
        status=LicenseStatus.REQUIRES_VERIFICATION,
        name=transport_licence or datagouv_license,
        attribution=f"{publisher_name} — via transport.data.gouv.fr",
    )


def discover_idfm_gtfs_resource(
    http_config: HttpClientConfig | None = None,
    *,
    dataset_id: str = IDFM_DATAGOUV_DATASET_ID,
    fetch_transport_metadata: bool = True,
    client: httpx.Client | None = None,
) -> DiscoveredGtfsResource:
    """Query official data.gouv.fr / transport.data.gouv.fr APIs for IDFM static GTFS."""
    cfg = http_config or HttpClientConfig()
    owns_client = client is None
    timeout = httpx.Timeout(
        timeout=max(cfg.timeout_seconds, 90.0),
        connect=cfg.connect_timeout_seconds,
    )
    active_client = client or httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": cfg.user_agent},
    )

    datagouv_api_url = DATAGOUV_DATASET_API_TEMPLATE.format(dataset_id=dataset_id)
    transport_api_url = TRANSPORT_DATASET_API_TEMPLATE.format(dataset_id=dataset_id)

    try:
        logger.info("Discovering official IDFM GTFS metadata from %s", datagouv_api_url)
        dg_resp = active_client.get(datagouv_api_url)
        if dg_resp.status_code != 200:
            raise DownloadError(
                f"Failed to fetch data.gouv.fr dataset metadata (HTTP {dg_resp.status_code}).",
                url=datagouv_api_url,
                status_code=dg_resp.status_code,
            )
        dg_data = dg_resp.json()

        dg_resources = dg_data.get("resources") or []
        gtfs_res = _select_static_gtfs_resource(dg_resources)

        resource_id = str(gtfs_res["id"])
        direct_url = str(gtfs_res["url"])
        stable_download_url = (
            f"https://www.data.gouv.fr/api/1/datasets/r/{resource_id}"
        )

        org = dg_data.get("organization") or {}
        publisher_name = str(org.get("name") or "Île-de-France Mobilités")
        last_modified = _parse_iso_datetime(gtfs_res.get("last_modified"))
        pub_date = last_modified.date() if last_modified else None
        expected_size = (
            int(gtfs_res["filesize"])
            if gtfs_res.get("filesize") is not None
            else None
        )

        # Optionally enrich with transport.data.gouv.fr metadata (validity dates & exact licence)
        transport_licence: str | None = None
        validity_start: date | None = None
        validity_end: date | None = None
        official_page_url = str(
            (dg_data.get("extras") or {}).get("transport:url")
            or IDFM_TRANSPORT_PAGE_URL
        )

        if fetch_transport_metadata:
            try:
                logger.info(
                    "Fetching transport.data.gouv.fr metadata from %s",
                    transport_api_url,
                )
                tdg_resp = active_client.get(transport_api_url)
                if tdg_resp.status_code == 200:
                    tdg_data = tdg_resp.json()
                    transport_licence = tdg_data.get("licence")
                    if tdg_data.get("page_url"):
                        official_page_url = str(tdg_data["page_url"])
                    for tres in tdg_data.get("resources") or []:
                        if str(tres.get("datagouv_id") or "") == resource_id:
                            tmeta = tres.get("metadata") or {}
                            validity_start = _parse_iso_date(tmeta.get("start_date"))
                            validity_end = _parse_iso_date(tmeta.get("end_date"))
                            if tres.get("filesize") and expected_size is None:
                                expected_size = int(tres["filesize"])
                            break
                else:
                    logger.warning(
                        "transport.data.gouv.fr API returned HTTP %d; continuing with data.gouv.fr metadata.",
                        tdg_resp.status_code,
                    )
            except httpx.HTTPError as exc:
                logger.warning(
                    "Unable to enrich from transport.data.gouv.fr API (%s); continuing with data.gouv.fr metadata.",
                    exc,
                )

        # Fallback HEAD check to verify expected size / content type if missing
        mime_type = gtfs_res.get("mime")
        if expected_size is None:
            try:
                head_resp = active_client.head(stable_download_url)
                if head_resp.status_code == 200:
                    cl = head_resp.headers.get("content-length")
                    if cl and cl.isdigit():
                        expected_size = int(cl)
                    if not mime_type:
                        mime_type = head_resp.headers.get("content-type")
            except httpx.HTTPError:
                pass

        license_info = _resolve_license(
            transport_licence=transport_licence,
            datagouv_license=dg_data.get("license"),
            publisher_name=publisher_name,
        )

        return DiscoveredGtfsResource(
            dataset_id=str(dg_data.get("id") or dataset_id),
            dataset_slug=str(
                dg_data.get("slug")
                or "reseau-urbain-et-interurbain-dile-de-france-mobilites"
            ),
            dataset_title=str(
                dg_data.get("title")
                or "Réseau urbain et interurbain d'Île-de-France Mobilités"
            ),
            official_dataset_url=official_page_url,
            publisher_name=publisher_name,
            resource_id=resource_id,
            resource_title=str(gtfs_res.get("title") or "Horaires au format GTFS"),
            download_url=stable_download_url,
            direct_url=direct_url,
            resource_format="gtfs",
            mime_type=mime_type,
            publication_date=pub_date,
            last_modified=last_modified,
            validity_start=validity_start,
            validity_end=validity_end,
            expected_size_bytes=expected_size,
            license=license_info,
            update_frequency=dg_data.get("frequency"),
            covered_area="Île-de-France (Region INSEE 11; study focus: Paris and Petite Couronne)",
        )
    except httpx.HTTPError as exc:
        raise DownloadError(
            f"HTTP error during official IDFM GTFS discovery: {exc}",
            url=datagouv_api_url,
        ) from exc
    finally:
        if owns_client:
            active_client.close()
