"""Unit tests for streaming HTTP downloads, retries, logging, and error handling."""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest

from processing.common.config import HttpClientConfig
from processing.common.exceptions import DownloadError
from processing.common.http import download_file
from processing.common.logging import configure_logging, get_logger


def test_download_file_streams_atomically_and_computes_sha256(tmp_path: Path) -> None:
    payload = b"mock-geospatial-archive-bytes" * 100
    expected_sha = hashlib.sha256(payload).hexdigest()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=payload,
            headers={"content-type": "application/zip", "etag": '"v1"'},
        )

    destination = tmp_path / "raw" / "gtfs" / "feed.zip"
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = download_file(
            "https://example.org/gtfs.zip",
            destination,
            config=HttpClientConfig(chunk_size_bytes=1024),
            client=client,
            sleep_fn=lambda _: None,
        )

    assert destination.is_file()
    assert not destination.with_name("feed.zip.part").exists()
    assert result.size_bytes == len(payload)
    assert result.sha256 == expected_sha
    assert result.attempts == 1
    assert result.etag == '"v1"'


def test_download_file_retries_transient_503_then_succeeds(tmp_path: Path) -> None:
    calls = {"count": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(503, text="Service Temporarily Unavailable")
        return httpx.Response(200, content=b"recovered-data")

    destination = tmp_path / "recovered.bin"
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = download_file(
            "https://example.org/dataset.bin",
            destination,
            config=HttpClientConfig(max_retries=2, backoff_factor_seconds=0.5),
            client=client,
            sleep_fn=sleeps.append,
        )

    assert calls["count"] == 2
    assert sleeps == [0.5]
    assert result.attempts == 2
    assert destination.read_bytes() == b"recovered-data"


def test_download_file_fails_fast_on_404_without_retrying(tmp_path: Path) -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(404, text="Not Found")

    destination = tmp_path / "missing.zip"
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DownloadError) as exc_info:
            download_file(
                "https://example.org/missing.zip",
                destination,
                config=HttpClientConfig(max_retries=3),
                client=client,
                sleep_fn=lambda _: None,
            )

    assert calls["count"] == 1
    assert exc_info.value.status_code == 404
    assert not destination.exists()
    assert not destination.with_name("missing.zip.part").exists()


def test_download_file_protects_existing_immutable_file_by_default(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "existing.zip"
    destination.write_bytes(b"original-raw-content")

    with pytest.raises(DownloadError, match="overwrite=False"):
        download_file("https://example.org/existing.zip", destination)

    assert destination.read_bytes() == b"original-raw-content"


def test_configure_logging_is_idempotent_and_rejects_invalid_level(
    tmp_path: Path,
) -> None:
    log_path = tmp_path / "engine.log"
    logger_first = configure_logging("INFO", log_file=log_path)
    handler_count = len(logger_first.handlers)
    logger_second = configure_logging("DEBUG", log_file=log_path)

    assert logger_first is logger_second
    assert len(logger_second.handlers) == handler_count
    assert get_logger("gtfs").name == "geomobility.processing.gtfs"

    with pytest.raises(ValueError, match="Unsupported log level"):
        configure_logging("NOT_A_LEVEL")
