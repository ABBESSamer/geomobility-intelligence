"""Reusable streaming HTTP download utility with retries and atomic writes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import time

import httpx

from processing.common.config import HttpClientConfig
from processing.common.exceptions import DownloadError
from processing.common.logging import get_logger

logger = get_logger("http")

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True)
class DownloadResult:
    """Structured summary of a completed streaming file download."""

    url: str
    final_url: str
    file_path: Path
    size_bytes: int
    sha256: str
    content_type: str | None
    etag: str | None
    last_modified: str | None
    status_code: int
    attempts: int
    downloaded_at: datetime


def download_file(
    url: str,
    destination_path: Path,
    config: HttpClientConfig | None = None,
    *,
    overwrite: bool = False,
    client: httpx.Client | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> DownloadResult:
    """Download a remote file to disk via atomic temporary-file replacement.

    - Streams response chunks to ``<destination>.part`` while computing SHA-256.
    - Retries transient transport failures and HTTP 429/5xx responses with
      exponential backoff.
    - Fails fast on permanent HTTP 4xx errors (e.g., 404 Not Found).
    - Protects raw-data immutability by refusing to overwrite existing files
      unless ``overwrite=True`` is explicitly passed.
    """
    cfg = config or HttpClientConfig()
    target = Path(destination_path)

    if target.exists() and not overwrite:
        raise DownloadError(
            f"Destination file already exists and overwrite=False: '{target}'.",
            url=url,
            attempts=0,
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    part_path = target.with_name(f"{target.name}.part")

    owns_client = client is None
    timeout = httpx.Timeout(
        timeout=cfg.timeout_seconds,
        connect=cfg.connect_timeout_seconds,
    )
    active_client = client or httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": cfg.user_agent},
    )

    max_attempts = cfg.max_retries + 1
    last_error: Exception | None = None
    last_status_code: int | None = None

    try:
        for attempt in range(1, max_attempts + 1):
            try:
                logger.info(
                    "Downloading %s -> %s (attempt %d/%d)",
                    url,
                    target,
                    attempt,
                    max_attempts,
                )
                with active_client.stream("GET", url) as response:
                    last_status_code = response.status_code

                    if response.status_code in RETRYABLE_STATUS_CODES:
                        raise httpx.HTTPStatusError(
                            f"Retryable HTTP status {response.status_code}",
                            request=response.request,
                            response=response,
                        )

                    if response.status_code >= 400:
                        raise DownloadError(
                            f"HTTP {response.status_code} while downloading '{url}'.",
                            url=url,
                            status_code=response.status_code,
                            attempts=attempt,
                        )

                    hasher = hashlib.sha256()
                    total_bytes = 0
                    with part_path.open("wb") as out_file:
                        for chunk in response.iter_bytes(
                            chunk_size=cfg.chunk_size_bytes
                        ):
                            if not chunk:
                                continue
                            out_file.write(chunk)
                            hasher.update(chunk)
                            total_bytes += len(chunk)

                    os.replace(part_path, target)
                    downloaded_at = datetime.now(timezone.utc)
                    logger.info(
                        "Downloaded %s (%d bytes, sha256=%s...)",
                        target.name,
                        total_bytes,
                        hasher.hexdigest()[:12],
                    )
                    return DownloadResult(
                        url=url,
                        final_url=str(response.url),
                        file_path=target,
                        size_bytes=total_bytes,
                        sha256=hasher.hexdigest(),
                        content_type=response.headers.get("content-type"),
                        etag=response.headers.get("etag"),
                        last_modified=response.headers.get("last-modified"),
                        status_code=response.status_code,
                        attempts=attempt,
                        downloaded_at=downloaded_at,
                    )

            except DownloadError:
                _cleanup_partial_file(part_path)
                raise
            except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
                _cleanup_partial_file(part_path)
                last_error = exc
                if attempt < max_attempts:
                    delay = cfg.backoff_factor_seconds * (2 ** (attempt - 1))
                    logger.warning(
                        "Download attempt %d/%d failed for %s (%s). Retrying in %.2fs.",
                        attempt,
                        max_attempts,
                        url,
                        exc,
                        delay,
                    )
                    if delay > 0:
                        sleep_fn(delay)
                else:
                    raise DownloadError(
                        f"Failed to download '{url}' after {attempt} attempt(s): {exc}",
                        url=url,
                        status_code=last_status_code,
                        attempts=attempt,
                    ) from last_error
    finally:
        if owns_client:
            active_client.close()

    raise DownloadError(
        f"Download did not complete for '{url}'.",
        url=url,
        status_code=last_status_code,
        attempts=max_attempts,
    )


def _cleanup_partial_file(part_path: Path) -> None:
    """Remove an incomplete temporary download file if present."""
    try:
        if part_path.exists():
            part_path.unlink()
    except OSError:
        logger.warning("Failed to remove temporary file '%s'.", part_path)
