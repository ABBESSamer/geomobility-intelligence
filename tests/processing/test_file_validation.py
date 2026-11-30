"""Unit tests for file and ZIP archive validation utilities."""

from __future__ import annotations

from pathlib import Path
import zipfile

import pytest

from processing.common.checksum import compute_file_checksum
from processing.common.exceptions import FileValidationError
from processing.common.metadata import ValidationStatus
from processing.validation.files import validate_file, validate_zip_archive
from processing.validation.models import ValidationSeverity


def _create_zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return path


def test_validate_file_passes_for_valid_artifact(tmp_path: Path) -> None:
    artifact = tmp_path / "stops.csv"
    artifact.write_text("stop_id,stop_name\n1,Chatelet\n", encoding="utf-8")
    digest = compute_file_checksum(artifact)

    report = validate_file(
        artifact,
        expected_extensions=[".csv"],
        min_size_bytes=10,
        max_size_bytes=1024,
        expected_checksum=digest,
    )

    assert report.is_valid is True
    assert report.status == ValidationStatus.PASSED
    assert report.metrics["file_size_bytes"] == artifact.stat().st_size
    assert report.metrics["sha256"] == digest


def test_validate_file_detects_missing_empty_extension_and_checksum_errors(
    tmp_path: Path,
) -> None:
    missing_report = validate_file(tmp_path / "absent.zip")
    assert missing_report.is_valid is False
    assert missing_report.errors[0].code == "FILE_NOT_FOUND"

    empty_file = tmp_path / "empty.txt"
    empty_file.write_bytes(b"")
    bad_report = validate_file(
        empty_file,
        expected_extensions=[".zip"],
        min_size_bytes=1,
        expected_checksum="f" * 64,
    )
    error_codes = {issue.code for issue in bad_report.errors}
    assert {"FILE_TOO_SMALL", "UNEXPECTED_EXTENSION", "CHECKSUM_MISMATCH"} <= error_codes
    assert bad_report.status == ValidationStatus.FAILED

    with pytest.raises(FileValidationError):
        bad_report.raise_for_errors()


def test_validate_zip_archive_required_and_optional_members(tmp_path: Path) -> None:
    gtfs_like = _create_zip(
        tmp_path / "gtfs_sample.zip",
        {
            "stops.txt": "stop_id,stop_name\n1,Nation\n",
            "routes.txt": "route_id,route_short_name\nM1,1\n",
            "trips.txt": "route_id,service_id,trip_id\nM1,S1,T1\n",
            "stop_times.txt": "trip_id,stop_id,stop_sequence\nT1,1,1\n",
        },
    )

    report = validate_zip_archive(
        gtfs_like,
        required_members=["stops.txt", "routes.txt", "trips.txt", "stop_times.txt"],
        optional_members=["shapes.txt", "transfers.txt"],
    )

    assert report.is_valid is True
    assert report.status == ValidationStatus.PASSED
    assert report.metrics["member_count"] == 4
    assert report.metrics["absent_optional_members"] == ["shapes.txt", "transfers.txt"]
    assert all(i.severity == ValidationSeverity.INFO for i in report.issues)


def test_validate_zip_archive_flags_missing_required_and_corrupt_zip(
    tmp_path: Path,
) -> None:
    incomplete = _create_zip(
        tmp_path / "incomplete.zip",
        {"stops.txt": "stop_id\n1\n"},
    )
    missing_report = validate_zip_archive(
        incomplete,
        required_members=["stops.txt", "routes.txt"],
    )
    assert missing_report.is_valid is False
    assert any(i.code == "MISSING_REQUIRED_MEMBER" for i in missing_report.errors)

    corrupt = tmp_path / "corrupt.zip"
    corrupt.write_bytes(b"definitely-not-a-zip-archive")
    corrupt_report = validate_zip_archive(corrupt)
    assert corrupt_report.is_valid is False
    assert any(i.code == "INVALID_ZIP" for i in corrupt_report.errors)
