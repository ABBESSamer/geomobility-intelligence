"""Reusable file and ZIP archive integrity validation utilities."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
import zipfile

from processing.common.checksum import compute_file_checksum
from processing.validation.models import ValidationReport


def validate_file(
    file_path: Path,
    *,
    expected_extensions: Iterable[str] | None = None,
    min_size_bytes: int = 1,
    max_size_bytes: int | None = None,
    expected_checksum: str | None = None,
    checksum_algorithm: str = "sha256",
) -> ValidationReport:
    """Validate basic local file integrity (existence, size, extension, checksum)."""
    path = Path(file_path)
    report = ValidationReport(target=str(path), validator_name="file_validator")

    if not path.exists():
        report.add_error("FILE_NOT_FOUND", f"File does not exist: '{path}'.")
        return report

    if not path.is_file():
        report.add_error(
            "NOT_A_FILE", f"Path exists but is not a regular file: '{path}'."
        )
        return report

    size_bytes = path.stat().st_size
    report.metrics["file_size_bytes"] = size_bytes

    if size_bytes < min_size_bytes:
        report.add_error(
            "FILE_TOO_SMALL",
            f"File size ({size_bytes} bytes) is below minimum ({min_size_bytes} bytes).",
            size_bytes=size_bytes,
            min_size_bytes=min_size_bytes,
        )

    if max_size_bytes is not None and size_bytes > max_size_bytes:
        report.add_error(
            "FILE_TOO_LARGE",
            f"File size ({size_bytes} bytes) exceeds maximum ({max_size_bytes} bytes).",
            size_bytes=size_bytes,
            max_size_bytes=max_size_bytes,
        )

    if expected_extensions is not None:
        allowed = {
            ext.lower() if ext.startswith(".") else f".{ext.lower()}"
            for ext in expected_extensions
        }
        actual_ext = path.suffix.lower()
        report.metrics["extension"] = actual_ext
        if actual_ext not in allowed:
            report.add_error(
                "UNEXPECTED_EXTENSION",
                f"Unexpected file extension '{actual_ext}'; expected one of {sorted(allowed)}.",
                actual_extension=actual_ext,
                expected_extensions=sorted(allowed),
            )

    if expected_checksum is not None:
        actual_checksum = compute_file_checksum(path, algorithm=checksum_algorithm)
        report.metrics[checksum_algorithm.lower()] = actual_checksum
        if actual_checksum != expected_checksum.strip().lower():
            report.add_error(
                "CHECKSUM_MISMATCH",
                f"{checksum_algorithm.upper()} checksum mismatch for '{path.name}'.",
                expected=expected_checksum.strip().lower(),
                actual=actual_checksum,
            )

    return report


def validate_zip_archive(
    archive_path: Path,
    *,
    required_members: Iterable[str] | None = None,
    optional_members: Iterable[str] | None = None,
    min_size_bytes: int = 1,
    expected_checksum: str | None = None,
    checksum_algorithm: str = "sha256",
    test_crc: bool = True,
) -> ValidationReport:
    """Validate ZIP archive integrity and verify required/optional member presence.

    Designed for GTFS feeds, INSEE archives, and IGN packages where certain
    files are mandatory and others are optional.
    """
    path = Path(archive_path)
    base_report = validate_file(
        path,
        expected_extensions=[".zip"],
        min_size_bytes=min_size_bytes,
        expected_checksum=expected_checksum,
        checksum_algorithm=checksum_algorithm,
    )
    report = ValidationReport(
        target=str(path),
        validator_name="zip_archive_validator",
        issues=list(base_report.issues),
        metrics=dict(base_report.metrics),
    )

    if not path.is_file():
        return report

    try:
        with zipfile.ZipFile(path, mode="r") as archive:
            members = [
                info.filename
                for info in archive.infolist()
                if not info.is_dir()
            ]
            report.metrics["member_count"] = len(members)
            report.metrics["members"] = members

            if len(members) == 0:
                report.add_error(
                    "EMPTY_ARCHIVE",
                    f"ZIP archive '{path.name}' contains no files.",
                )

            if test_crc:
                bad_member = archive.testzip()
                if bad_member is not None:
                    report.add_error(
                        "CORRUPT_ARCHIVE_MEMBER",
                        f"CRC integrity check failed for member '{bad_member}'.",
                        member=bad_member,
                    )

            member_basenames = {Path(name).name for name in members}

            if required_members is not None:
                missing_required = [
                    req
                    for req in required_members
                    if req not in members and req not in member_basenames
                ]
                for missing in missing_required:
                    report.add_error(
                        "MISSING_REQUIRED_MEMBER",
                        f"Required archive member '{missing}' is missing.",
                        member=missing,
                    )

            if optional_members is not None:
                present_optional: list[str] = []
                absent_optional: list[str] = []
                for opt in optional_members:
                    if opt in members or opt in member_basenames:
                        present_optional.append(opt)
                    else:
                        absent_optional.append(opt)
                        report.add_info(
                            "OPTIONAL_MEMBER_ABSENT",
                            f"Optional archive member '{opt}' is not present.",
                            member=opt,
                        )
                report.metrics["present_optional_members"] = present_optional
                report.metrics["absent_optional_members"] = absent_optional

    except zipfile.BadZipFile:
        report.add_error(
            "INVALID_ZIP",
            f"File '{path.name}' is not a valid ZIP archive or is corrupted.",
        )

    return report
