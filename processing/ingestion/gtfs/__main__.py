"""CLI entrypoint for acquiring and validating the official IDFM static GTFS feed."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from processing.common.config import load_acquisition_config
from processing.common.logging import configure_logging
from processing.ingestion.gtfs.ingestor import IdfmGtfsIngestor


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Acquire and validate the official Île-de-France Mobilités static GTFS feed."
    )
    parser.add_argument(
        "--overwrite-raw",
        action="store_true",
        help="Allow overwriting an existing raw GTFS ZIP archive.",
    )
    parser.add_argument(
        "--overwrite-extracted",
        action="store_true",
        help="Allow overwriting an existing extracted interim GTFS directory.",
    )
    parser.add_argument(
        "--skip-extract",
        action="store_true",
        help="Validate directly from the raw ZIP archive without extracting to data/interim/gtfs/.",
    )
    parser.add_argument(
        "--local-archive",
        type=Path,
        default=None,
        help="Validate an already-downloaded local GTFS ZIP archive instead of downloading.",
    )
    parser.add_argument(
        "--filename",
        type=str,
        default=None,
        help="Override destination filename inside data/raw/gtfs/.",
    )
    args = parser.parse_args(argv)

    config = load_acquisition_config()
    configure_logging(config.log_level)

    ingestor = IdfmGtfsIngestor(
        config,
        overwrite_raw=args.overwrite_raw,
        overwrite_extracted=args.overwrite_extracted,
        extract_archive=not args.skip_extract,
    )
    result = ingestor.acquire(
        local_archive_path=args.local_archive,
        archive_filename=args.filename,
    )

    print(f"Archive:           {result.artifact_path}")
    print(f"Metadata JSON:     {result.metadata_path}")
    print(f"Validation Status: {result.validation_report.status.value}")
    print(f"Errors:            {len(result.validation_report.errors)}")
    print(f"Warnings:          {len(result.validation_report.warnings)}")
    return 0 if result.validation_report.is_valid else 2


if __name__ == "__main__":
    sys.exit(main())
