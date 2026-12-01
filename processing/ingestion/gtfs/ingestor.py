"""IDFM static GTFS source ingestor following the BaseSourceIngestor contract."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import httpx

from processing.common.checksum import compute_file_checksum
from processing.common.config import AcquisitionConfig
from processing.common.http import DownloadResult, download_file
from processing.common.logging import get_logger
from processing.common.metadata import (
    DatasetMetadata,
    LicenseInfo,
    LicenseStatus,
    save_metadata,
)
from processing.ingestion.base import AcquisitionResult, BaseSourceIngestor, SourceKey
from processing.ingestion.gtfs.discovery import (
    IDFM_DATAGOUV_DATASET_ID,
    IDFM_TRANSPORT_PAGE_URL,
    DiscoveredGtfsResource,
    discover_idfm_gtfs_resource,
)
from processing.ingestion.gtfs.extractor import extract_gtfs_archive
from processing.ingestion.gtfs.report import save_gtfs_validation_report
from processing.validation.gtfs import validate_gtfs_archive

logger = get_logger("gtfs.ingestor")


def _relative_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


class IdfmGtfsIngestor(BaseSourceIngestor):
    """Reusable ingestor for Île-de-France Mobilités official static GTFS feeds."""

    source_key: SourceKey = "gtfs"

    def __init__(
        self,
        config: AcquisitionConfig,
        *,
        dataset_id: str = IDFM_DATAGOUV_DATASET_ID,
        overwrite_raw: bool = False,
        overwrite_extracted: bool = False,
        extract_archive: bool = True,
        client: httpx.Client | None = None,
    ) -> None:
        super().__init__(config)
        self.dataset_id = dataset_id
        self.overwrite_raw = overwrite_raw
        self.overwrite_extracted = overwrite_extracted
        self.extract_archive = extract_archive
        self._client = client

    def acquire(
        self,
        *,
        local_archive_path: Path | None = None,
        discovered: DiscoveredGtfsResource | None = None,
        archive_filename: str | None = None,
    ) -> AcquisitionResult:
        """Discover, download, extract, validate, and document the IDFM GTFS feed.

        Parameters
        ----------
        local_archive_path:
            Optional path to an already-downloaded raw GTFS ZIP archive (skips
            re-downloading while still performing extraction, validation, and
            metadata/report generation).
        discovered:
            Optional pre-discovered resource descriptor (useful in tests or batch runs).
        archive_filename:
            Optional target filename under ``data/raw/gtfs/``. Defaults to
            ``idfm_gtfs_<YYYYMMDD>.zip``.
        """
        self.config.data_paths.ensure_directories()

        resource = discovered
        if resource is None and local_archive_path is None:
            resource = discover_idfm_gtfs_resource(
                self.config.http,
                dataset_id=self.dataset_id,
                client=self._client,
            )

        now_utc = datetime.now(timezone.utc)
        version_stamp = now_utc.strftime("%Y-%m-%d")
        if resource and resource.publication_date:
            version_stamp = resource.publication_date.isoformat()

        download_result: DownloadResult | None = None
        if local_archive_path is not None:
            artifact_path = Path(local_archive_path).resolve()
            file_size = artifact_path.stat().st_size
            sha256 = compute_file_checksum(artifact_path, algorithm="sha256")
            downloaded_at = now_utc
            content_type = "application/zip"
            download_url = resource.download_url if resource else None
            final_url = resource.direct_url if resource else None
        else:
            assert resource is not None
            fname = archive_filename or f"idfm_gtfs_{now_utc.strftime('%Y%m%d')}.zip"
            artifact_path = self.raw_dir / fname
            download_result = download_file(
                resource.download_url,
                artifact_path,
                config=self.config.http,
                overwrite=self.overwrite_raw,
                client=self._client,
            )
            file_size = download_result.size_bytes
            sha256 = download_result.sha256
            downloaded_at = download_result.downloaded_at
            content_type = download_result.content_type or resource.mime_type
            download_url = download_result.url
            final_url = download_result.final_url

        extracted_dir: Path | None = None
        if self.extract_archive:
            interim_target = (
                self.config.data_paths.interim_dir / "gtfs" / artifact_path.stem
            )
            extracted_dir = extract_gtfs_archive(
                artifact_path,
                interim_target,
                overwrite=self.overwrite_extracted,
            )

        logger.info("Running structural and semantic GTFS validation on %s", artifact_path)
        validation_report = validate_gtfs_archive(
            artifact_path,
            extracted_dir=extracted_dir,
            study_area=self.config.study_area,
            expected_checksum=sha256,
            test_crc=True,
        )

        # Derive validity window from validated feed dates when available
        cov = validation_report.metrics.get("service_date_coverage") or {}
        val_start = (
            date.fromisoformat(cov["start_date"])
            if cov.get("start_date")
            else (resource.validity_start if resource else None)
        )
        val_end = (
            date.fromisoformat(cov["end_date"])
            if cov.get("end_date")
            else (resource.validity_end if resource else None)
        )

        feed_info = validation_report.metrics.get("feed_info") or {}
        dataset_version = (
            feed_info.get("feed_version")
            or (
                f"{val_start.isoformat()}_to_{val_end.isoformat()}"
                if val_start and val_end
                else version_stamp
            )
        )

        metadata = DatasetMetadata(
            dataset_name="idfm_gtfs_static",
            dataset_version=dataset_version,
            source_key="gtfs",
            source_organization=(
                resource.publisher_name if resource else "Île-de-France Mobilités"
            ),
            official_source_url=(
                resource.official_dataset_url if resource else IDFM_TRANSPORT_PAGE_URL
            ),
            download_url=download_url,
            final_url=final_url,
            downloaded_at=downloaded_at,
            publication_date=resource.publication_date if resource else None,
            validity_start=val_start,
            validity_end=val_end,
            geographic_vintage=None,
            file_name=artifact_path.name,
            file_path=_relative_posix(artifact_path, self.config.project_root),
            file_format="zip",
            content_type=content_type,
            file_size_bytes=file_size,
            checksum_algorithm="sha256",
            checksum=sha256,
            license=(
                resource.license
                if resource
                else LicenseInfo(status=LicenseStatus.REQUIRES_VERIFICATION)
            ),
            geographic_coverage=(
                resource.covered_area
                if resource
                else f"Île-de-France (study focus: {self.config.study_area.name})"
            ),
            crs="EPSG:4326",
            validation_status=validation_report.status,
        )

        if resource is not None:
            metadata.record_event(
                step="discover",
                status="completed",
                details=f"Discovered static GTFS resource '{resource.resource_title}' (id={resource.resource_id}).",
            )
        if download_result is not None:
            metadata.record_event(
                step="download",
                status="completed",
                details=(
                    f"Downloaded {download_result.size_bytes:,} bytes in "
                    f"{download_result.attempts} attempt(s) from {download_result.final_url}."
                ),
            )
        else:
            metadata.record_event(
                step="local_archive_loaded",
                status="completed",
                details=f"Loaded existing raw archive '{artifact_path.name}'.",
            )
        if extracted_dir is not None:
            metadata.record_event(
                step="extract",
                status="completed",
                details=f"Extracted immutable ZIP into '{_relative_posix(extracted_dir, self.config.project_root)}'.",
            )
        metadata.record_event(
            step="validate",
            status=validation_report.status.value,
            details=(
                f"Structural & semantic GTFS validation finished with "
                f"{len(validation_report.errors)} error(s) and "
                f"{len(validation_report.warnings)} warning(s)."
            ),
        )

        metadata_path = (
            self.config.data_paths.metadata_dir
            / f"{artifact_path.stem}.metadata.json"
        )
        report_path = (
            self.config.data_paths.metadata_dir
            / f"{artifact_path.stem}.validation_report.md"
        )
        save_metadata(metadata, metadata_path)
        save_gtfs_validation_report(
            validation_report,
            metadata,
            report_path,
            extracted_dir=extracted_dir,
        )
        logger.info("Saved metadata to %s and validation report to %s", metadata_path, report_path)

        return AcquisitionResult(
            artifact_path=artifact_path,
            metadata_path=metadata_path,
            metadata=metadata,
            validation_report=validation_report,
        )
