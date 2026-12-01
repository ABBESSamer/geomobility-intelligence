"""Unit tests for IDFM GTFS discovery, extraction, ingestion, metadata, and reporting."""

from __future__ import annotations

import io
import json
from pathlib import Path
import zipfile

import httpx
import pytest

from processing.common.config import load_acquisition_config
from processing.common.exceptions import DownloadError, FileValidationError
from processing.common.metadata import LicenseStatus, ValidationStatus, load_metadata
from processing.ingestion.gtfs.discovery import (
    IDFM_DATAGOUV_DATASET_ID,
    discover_idfm_gtfs_resource,
)
from processing.ingestion.gtfs.extractor import extract_gtfs_archive
from processing.ingestion.gtfs.ingestor import IdfmGtfsIngestor


def _build_synthetic_gtfs_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "agency.txt",
            "agency_id,agency_name,agency_url,agency_timezone\n"
            "IDFM,Ile-de-France Mobilites,https://www.iledefrance-mobilites.fr,Europe/Paris\n",
        )
        zf.writestr(
            "stops.txt",
            "stop_id,stop_name,stop_lat,stop_lon\n"
            "S1,Chatelet,48.8584,2.3470\n"
            "S2,Bastille,48.8531,2.3692\n",
        )
        zf.writestr(
            "routes.txt",
            "route_id,agency_id,route_short_name,route_type\nR1,IDFM,1,1\n",
        )
        zf.writestr(
            "calendar.txt",
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
            "SVC1,1,1,1,1,1,1,1,20261127,20261229\n",
        )
        zf.writestr("trips.txt", "route_id,service_id,trip_id\nR1,SVC1,T1\n")
        zf.writestr(
            "stop_times.txt",
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
            "T1,08:00:00,08:00:00,S1,1\n"
            "T1,08:06:00,08:06:00,S2,2\n",
        )
    return buf.getvalue()


def _mock_idfm_transport(gtfs_zip_bytes: bytes) -> httpx.MockTransport:
    resource_id = "413988ed-d340-467b-8be2-7b999fcd207a"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if f"data.gouv.fr/api/1/datasets/{IDFM_DATAGOUV_DATASET_ID}/" in url:
            payload = {
                "id": IDFM_DATAGOUV_DATASET_ID,
                "slug": "reseau-urbain-et-interurbain-dile-de-france-mobilites",
                "title": "Réseau urbain et interurbain d’Île-de-France Mobilités",
                "license": "other-open",
                "frequency": "daily",
                "organization": {"name": "Île-de-France Mobilités"},
                "extras": {
                    "transport:url": "https://transport.data.gouv.fr/datasets/reseau-urbain-et-interurbain-dile-de-france-mobilites"
                },
                "resources": [
                    {
                        "id": "siri-rt-id",
                        "title": "Prochains passages temps réel",
                        "format": "siri lite",
                        "type": "api",
                        "url": "https://prim.iledefrance-mobilites.fr/marketplace/stop-monitoring",
                    },
                    {
                        "id": resource_id,
                        "title": "Horaires au format GTFS",
                        "format": "gtfs",
                        "type": "main",
                        "mime": "application/zip",
                        "url": "https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip",
                        "filesize": len(gtfs_zip_bytes),
                        "last_modified": "2026-11-29T15:23:27+00:00",
                    },
                ],
            }
            return httpx.Response(200, json=payload)

        if f"transport.data.gouv.fr/api/datasets/{IDFM_DATAGOUV_DATASET_ID}" in url:
            payload = {
                "id": IDFM_DATAGOUV_DATASET_ID,
                "licence": "mobility-licence",
                "page_url": "https://transport.data.gouv.fr/datasets/reseau-urbain-et-interurbain-dile-de-france-mobilites",
                "resources": [
                    {
                        "datagouv_id": resource_id,
                        "format": "GTFS",
                        "type": "main",
                        "metadata": {
                            "start_date": "2026-11-27",
                            "end_date": "2026-12-29",
                        },
                    }
                ],
            }
            return httpx.Response(200, json=payload)

        if f"data.gouv.fr/api/1/datasets/r/{resource_id}" in url:
            if request.method == "HEAD":
                return httpx.Response(
                    200,
                    headers={
                        "content-type": "application/zip",
                        "content-length": str(len(gtfs_zip_bytes)),
                    },
                )
            return httpx.Response(
                200,
                content=gtfs_zip_bytes,
                headers={"content-type": "application/zip"},
            )

        return httpx.Response(404, text=f"Unhandled mock URL: {url}")

    return httpx.MockTransport(handler)


def test_discover_selects_static_gtfs_and_resolves_mobility_licence() -> None:
    gtfs_bytes = _build_synthetic_gtfs_bytes()
    with httpx.Client(transport=_mock_idfm_transport(gtfs_bytes)) as client:
        discovered = discover_idfm_gtfs_resource(client=client)

    assert discovered.resource_format == "gtfs"
    assert discovered.resource_title == "Horaires au format GTFS"
    assert discovered.publisher_name == "Île-de-France Mobilités"
    assert discovered.license.status == LicenseStatus.VERIFIED
    assert discovered.license.name == "Licence Mobilités"
    assert discovered.validity_start is not None
    assert discovered.validity_start.isoformat() == "2026-11-27"
    assert discovered.validity_end is not None
    assert discovered.validity_end.isoformat() == "2026-12-29"


def test_idfm_ingestor_end_to_end_with_mocked_http_and_overwrite_protection(
    tmp_path: Path,
) -> None:
    gtfs_bytes = _build_synthetic_gtfs_bytes()
    config = load_acquisition_config(data_root=tmp_path / "data", project_root=tmp_path)

    with httpx.Client(transport=_mock_idfm_transport(gtfs_bytes)) as client:
        ingestor = IdfmGtfsIngestor(config, client=client)
        result = ingestor.acquire(archive_filename="idfm_gtfs_test.zip")

        # Raw archive preserved untouched & extracted to interim
        assert result.artifact_path == tmp_path / "data" / "raw" / "gtfs" / "idfm_gtfs_test.zip"
        assert result.artifact_path.read_bytes() == gtfs_bytes
        extracted_dir = tmp_path / "data" / "interim" / "gtfs" / "idfm_gtfs_test"
        assert (extracted_dir / "stops.txt").is_file()

        # Metadata JSON persisted and valid
        loaded_meta = load_metadata(result.metadata_path)
        assert loaded_meta.dataset_name == "idfm_gtfs_static"
        assert loaded_meta.crs == "EPSG:4326"
        assert loaded_meta.file_size_bytes == len(gtfs_bytes)
        assert loaded_meta.download_url is not None
        assert loaded_meta.license.status == LicenseStatus.VERIFIED
        assert loaded_meta.validation_status == ValidationStatus.PASSED
        assert [e.step for e in loaded_meta.processing_history] == [
            "discover",
            "download",
            "extract",
            "validate",
        ]

        # Human-readable validation report generated alongside metadata JSON
        report_path = tmp_path / "data" / "metadata" / "idfm_gtfs_test.validation_report.md"
        assert report_path.is_file()
        report_text = report_path.read_text(encoding="utf-8")
        assert "# GTFS Validation Report" in report_text
        assert "Required & Conditional Files Status" in report_text
        assert "Geographic Statistics (WGS84 / EPSG:4326)" in report_text
        assert "PASSED" in report_text

        # Second call with overwrite_raw=False must NOT overwrite existing archive
        with pytest.raises(DownloadError, match="overwrite=False"):
            ingestor.acquire(archive_filename="idfm_gtfs_test.zip")


def test_extractor_blocks_zipslip_path_traversal(tmp_path: Path) -> None:
    malicious_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(malicious_zip, mode="w") as zf:
        zf.writestr("../escaped.txt", "evil")

    with pytest.raises(FileValidationError, match="path traversal"):
        extract_gtfs_archive(malicious_zip, tmp_path / "interim" / "gtfs")
