"""Streaming cryptographic checksum computation and verification utilities."""

from __future__ import annotations

import hashlib
import hmac
from pathlib import Path

from processing.common.exceptions import ChecksumMismatchError

SUPPORTED_HASH_ALGORITHMS = frozenset({"sha256", "sha512", "md5"})
DEFAULT_CHUNK_SIZE = 65536


def compute_file_checksum(
    file_path: Path,
    *,
    algorithm: str = "sha256",
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> str:
    """Compute a lowercase hexadecimal checksum of a file using streaming reads.

    Streaming avoids loading large geospatial archives (e.g., GTFS ZIPs or IGN
    GeoPackages) into memory.
    """
    normalized_algo = algorithm.strip().lower()
    if normalized_algo not in SUPPORTED_HASH_ALGORITHMS:
        raise ValueError(
            f"Unsupported checksum algorithm '{algorithm}'. "
            f"Supported algorithms: {sorted(SUPPORTED_HASH_ALGORITHMS)}."
        )
    if chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer.")

    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"Cannot compute checksum; file not found: '{path}'.")

    hasher = hashlib.new(normalized_algo)
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            hasher.update(chunk)

    return hasher.hexdigest()


def verify_file_checksum(
    file_path: Path,
    expected_checksum: str,
    *,
    algorithm: str = "sha256",
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    raise_on_mismatch: bool = False,
) -> bool:
    """Verify a file's checksum against an expected hexadecimal digest."""
    expected_normalized = expected_checksum.strip().lower()
    if not expected_normalized:
        raise ValueError("expected_checksum must be a non-empty hexadecimal string.")

    actual = compute_file_checksum(
        file_path,
        algorithm=algorithm,
        chunk_size=chunk_size,
    )
    matches = hmac.compare_digest(actual, expected_normalized)
    if not matches and raise_on_mismatch:
        raise ChecksumMismatchError(
            file_path=Path(file_path),
            expected=expected_normalized,
            actual=actual,
            algorithm=algorithm,
        )
    return matches
