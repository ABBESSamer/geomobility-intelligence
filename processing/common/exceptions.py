"""Domain exception hierarchy for the Data Acquisition Engine."""

from __future__ import annotations

from pathlib import Path


class DataAcquisitionError(Exception):
    """Base exception for all data acquisition, validation, and governance errors."""


class ConfigurationError(DataAcquisitionError):
    """Raised when engine or study-area configuration is missing or invalid."""


class DownloadError(DataAcquisitionError):
    """Raised when downloading a remote dataset fails."""

    def __init__(
        self,
        message: str,
        *,
        url: str | None = None,
        status_code: int | None = None,
        attempts: int | None = None,
    ) -> None:
        super().__init__(message)
        self.url = url
        self.status_code = status_code
        self.attempts = attempts


class ChecksumMismatchError(DataAcquisitionError):
    """Raised when a file checksum does not match its expected digest."""

    def __init__(
        self,
        file_path: Path,
        expected: str,
        actual: str,
        algorithm: str = "sha256",
    ) -> None:
        super().__init__(
            f"{algorithm.upper()} checksum mismatch for '{file_path}': "
            f"expected {expected}, got {actual}."
        )
        self.file_path = file_path
        self.expected = expected
        self.actual = actual
        self.algorithm = algorithm


class FileValidationError(DataAcquisitionError):
    """Raised when strict file validation detects one or more blocking issues."""

    def __init__(self, file_path: Path, reasons: list[str]) -> None:
        joined = "; ".join(reasons)
        super().__init__(f"Validation failed for '{file_path}': {joined}")
        self.file_path = file_path
        self.reasons = reasons


class MetadataError(DataAcquisitionError):
    """Raised when dataset metadata cannot be created, validated, or persisted."""


class VintageMismatchError(DataAcquisitionError):
    """Raised when datasets with incompatible geographic vintages are combined."""

    def __init__(
        self,
        source_dataset: str,
        source_vintage: str,
        target_dataset: str,
        target_vintage: str,
    ) -> None:
        super().__init__(
            f"Geographic vintage mismatch: '{source_dataset}' ({source_vintage}) "
            f"does not match '{target_dataset}' ({target_vintage})."
        )
        self.source_dataset = source_dataset
        self.source_vintage = source_vintage
        self.target_dataset = target_dataset
        self.target_vintage = target_vintage
