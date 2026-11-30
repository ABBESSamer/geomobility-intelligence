"""Unit tests for DatasetMetadata governance rules and JSON serialization."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

from pydantic import ValidationError
import pytest

from processing.common.exceptions import MetadataError, VintageMismatchError
from processing.common.metadata import (
    DatasetMetadata,
    LicenseInfo,
    LicenseStatus,
    ValidationStatus,
    assert_matching_vintage,
    load_metadata,
    save_metadata,
)

SAMPLE_SHA256 = "a" * 64


def _sample_metadata(**overrides: object) -> DatasetMetadata:
    payload: dict[str, object] = {
        "dataset_name": "idfm_gtfs_static",
        "dataset_version": "2026-11-30",
        "source_key": "gtfs",
        "source_organization": "Île-de-France Mobilités",
        "official_source_url": "https://transport.data.gouv.fr/datasets/reseau-urbain-et-interurbain-dile-de-france-mobilites",
        "downloaded_at": datetime(2026, 11, 30, 15, 0, 0, tzinfo=timezone.utc),
        "publication_date": date(2026, 11, 29),
        "geographic_vintage": "2025-01-01",
        "file_name": "IDFM-gtfs.zip",
        "file_path": r"data\raw\gtfs\IDFM-gtfs.zip",
        "file_format": ".ZIP",
        "file_size_bytes": 1024,
        "checksum_algorithm": "sha256",
        "checksum": SAMPLE_SHA256.upper(),
        "geographic_coverage": "Paris and Petite Couronne",
        "crs": "EPSG:4326",
    }
    payload.update(overrides)
    return DatasetMetadata.model_validate(payload)


def test_metadata_json_serialization_round_trip(tmp_path: Path) -> None:
    meta = _sample_metadata()
    meta.record_event("download", "completed", "Downloaded archive cleanly.")
    meta.validation_status = ValidationStatus.PASSED

    output = save_metadata(meta, tmp_path / "metadata" / "idfm_gtfs.json")
    loaded = load_metadata(output)

    assert loaded == meta
    assert loaded.file_path == "data/raw/gtfs/IDFM-gtfs.zip"
    assert loaded.file_format == "zip"
    assert loaded.checksum == SAMPLE_SHA256
    assert loaded.license.status == LicenseStatus.REQUIRES_VERIFICATION
    assert len(loaded.processing_history) == 1
    assert loaded.processing_history[0].step == "download"


def test_verified_license_requires_explicit_name() -> None:
    with pytest.raises(ValidationError, match="non-empty license name"):
        LicenseInfo(status=LicenseStatus.VERIFIED, name=None)

    valid = LicenseInfo(
        status=LicenseStatus.VERIFIED,
        name="Licence Ouverte / Open Licence 2.0",
        attribution="© Île-de-France Mobilités",
    )
    assert valid.status == LicenseStatus.VERIFIED


def test_invalid_checksum_and_date_ranges_are_rejected() -> None:
    with pytest.raises(ValidationError, match="at least 32 characters"):
        _sample_metadata(checksum="not-a-valid-hex-digest")

    with pytest.raises(ValidationError, match="Invalid sha256 checksum"):
        _sample_metadata(checksum="z" * 64)

    with pytest.raises(ValidationError, match="validity_end"):
        _sample_metadata(
            validity_start=date(2026, 12, 1),
            validity_end=date(2026, 11, 1),
        )


def test_vintage_alignment_guard() -> None:
    insee_meta = _sample_metadata(
        dataset_name="insee_pop_2023",
        source_key="insee",
        geographic_vintage="2025-01-01",
    )
    ign_matching = _sample_metadata(
        dataset_name="ign_iris_2025",
        source_key="ign",
        geographic_vintage="2025-01-01",
    )
    ign_mismatched = _sample_metadata(
        dataset_name="ign_iris_2024",
        source_key="ign",
        geographic_vintage="2024-01-01",
    )

    assert_matching_vintage(insee_meta, ign_matching)

    with pytest.raises(VintageMismatchError, match="2025-01-01.*2024-01-01"):
        assert_matching_vintage(insee_meta, ign_mismatched)


def test_load_missing_or_corrupt_metadata_raises_metadata_error(tmp_path: Path) -> None:
    with pytest.raises(MetadataError, match="not found"):
        load_metadata(tmp_path / "does_not_exist.json")

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not-valid-json", encoding="utf-8")
    with pytest.raises(MetadataError, match="Failed to load metadata"):
        load_metadata(corrupt)
