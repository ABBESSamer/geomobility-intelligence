"""Unit tests for streaming checksum computation and verification."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from processing.common.checksum import compute_file_checksum, verify_file_checksum
from processing.common.exceptions import ChecksumMismatchError


def test_compute_and_verify_sha256_streaming(tmp_path: Path) -> None:
    sample_file = tmp_path / "sample.bin"
    payload = b"GeoMobility Intelligence spatial dataset payload " * 10
    sample_file.write_bytes(payload)

    expected_sha256 = hashlib.sha256(payload).hexdigest()
    expected_md5 = hashlib.md5(payload).hexdigest()

    # Use a small chunk size to exercise multi-chunk streaming reads
    actual_sha256 = compute_file_checksum(sample_file, algorithm="sha256", chunk_size=16)
    actual_md5 = compute_file_checksum(sample_file, algorithm="md5", chunk_size=16)

    assert actual_sha256 == expected_sha256
    assert actual_md5 == expected_md5
    assert verify_file_checksum(sample_file, expected_sha256.upper()) is True


def test_verify_checksum_mismatch_boolean_and_exception(tmp_path: Path) -> None:
    sample_file = tmp_path / "sample.txt"
    sample_file.write_text("paris-petite-couronne", encoding="utf-8")
    wrong_digest = "0" * 64

    assert verify_file_checksum(sample_file, wrong_digest) is False

    with pytest.raises(ChecksumMismatchError) as exc_info:
        verify_file_checksum(sample_file, wrong_digest, raise_on_mismatch=True)

    assert exc_info.value.expected == wrong_digest
    assert exc_info.value.actual != wrong_digest


def test_checksum_error_handling(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        compute_file_checksum(tmp_path / "missing.zip")

    sample = tmp_path / "exists.txt"
    sample.write_text("ok", encoding="utf-8")

    with pytest.raises(ValueError, match="Unsupported checksum algorithm"):
        compute_file_checksum(sample, algorithm="sha1")

    with pytest.raises(ValueError, match="positive integer"):
        compute_file_checksum(sample, chunk_size=0)
