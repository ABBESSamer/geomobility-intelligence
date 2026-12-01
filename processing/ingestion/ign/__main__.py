"""CLI entrypoint for acquiring and validating IGN ADMIN EXPRESS COG 2026 boundaries."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from processing.common.config import load_acquisition_config
from processing.common.logging import configure_logging
from processing.ingestion.ign.ingestor import IgnAdminExpressIngestor


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Acquire and validate IGN ADMIN EXPRESS COG 2026 department boundaries "
            "for Paris and Petite Couronne (75, 92, 93, 94)."
        )
    )
    parser.add_argument(
        "--overwrite-raw",
        action="store_true",
        help="Allow overwriting an existing raw IGN GeoJSON file.",
    )
    parser.add_argument(
        "--no-overwrite-interim",
        action="store_true",
        help="Preserve existing derived GeoPackage files instead of regenerating them.",
    )
    parser.add_argument(
        "--local-raw",
        type=Path,
        default=None,
        help="Process and validate an existing raw IGN GeoJSON without downloading.",
    )
    args = parser.parse_args(argv)

    config = load_acquisition_config()
    configure_logging(config.log_level)

    ingestor = IgnAdminExpressIngestor(
        config,
        overwrite_raw=args.overwrite_raw,
        overwrite_interim=not args.no_overwrite_interim,
    )
    result = ingestor.acquire(local_raw_path=args.local_raw)

    admin_m = result.validation_report.metrics.get("admin_boundaries") or {}
    print(f"Raw GeoJSON:       {result.artifact_path}")
    print(f"Metadata JSON:     {result.metadata_path}")
    print(f"Validation Status: {result.validation_report.status.value}")
    print(f"Departments:       {admin_m.get('observed_codes')}")
    print(f"Total Area (km²):  {admin_m.get('total_area_km2')}")
    print(f"Errors:            {len(result.validation_report.errors)}")
    print(f"Warnings:          {len(result.validation_report.warnings)}")
    return 0 if result.validation_report.is_valid else 2


if __name__ == "__main__":
    sys.exit(main())
