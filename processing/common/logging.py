"""Consistent logging configuration for the Data Acquisition Engine."""

from __future__ import annotations

import logging
from pathlib import Path

DEFAULT_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DEFAULT_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"
ENGINE_LOGGER_NAMESPACE = "geomobility.processing"


def configure_logging(
    level: str = "INFO",
    *,
    log_file: Path | None = None,
) -> logging.Logger:
    """Configure the root engine logger without duplicating handlers.

    Parameters
    ----------
    level:
        Logging level name (e.g., ``"DEBUG"``, ``"INFO"``, ``"WARNING"``).
    log_file:
        Optional path to a log file to append structured log lines.
    """
    numeric_level = getattr(logging, level.upper(), None)
    if not isinstance(numeric_level, int):
        raise ValueError(f"Unsupported log level: '{level}'.")

    logger = logging.getLogger(ENGINE_LOGGER_NAMESPACE)
    logger.setLevel(numeric_level)
    logger.propagate = False

    formatter = logging.Formatter(fmt=DEFAULT_LOG_FORMAT, datefmt=DEFAULT_DATE_FORMAT)

    has_stream_handler = any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
        for h in logger.handlers
    )
    if not has_stream_handler:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    if log_file is not None:
        resolved_log = log_file.resolve()
        resolved_log.parent.mkdir(parents=True, exist_ok=True)
        has_file_handler = any(
            isinstance(h, logging.FileHandler)
            and Path(h.baseFilename).resolve() == resolved_log
            for h in logger.handlers
        )
        if not has_file_handler:
            file_handler = logging.FileHandler(resolved_log, encoding="utf-8")
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)

    return logger


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced child logger for a processing module."""
    if name.startswith(ENGINE_LOGGER_NAMESPACE):
        return logging.getLogger(name)
    return logging.getLogger(f"{ENGINE_LOGGER_NAMESPACE}.{name}")
