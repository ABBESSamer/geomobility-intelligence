"""Safe ZIP archive extraction for GTFS datasets into data/interim/gtfs/."""

from __future__ import annotations

from pathlib import Path
import shutil
import zipfile

from processing.common.exceptions import FileValidationError
from processing.common.logging import get_logger

logger = get_logger("gtfs.extractor")


def extract_gtfs_archive(
    archive_path: Path,
    destination_dir: Path,
    *,
    overwrite: bool = False,
) -> Path:
    """Safely extract a GTFS ZIP archive without modifying the raw archive.

    Guards against ZipSlip path traversal and refuses to overwrite an existing
    non-empty extraction directory unless ``overwrite=True``.
    """
    archive = Path(archive_path)
    target_dir = Path(destination_dir).resolve()

    if not archive.is_file():
        raise FileValidationError(
            archive, [f"GTFS archive not found: '{archive}'."]
        )

    if target_dir.exists() and any(target_dir.iterdir()):
        if not overwrite:
            logger.info(
                "Extraction directory already populated (overwrite=False): %s",
                target_dir,
            )
            return target_dir
        shutil.rmtree(target_dir)

    target_dir.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(archive, mode="r") as zf:
            for member in zf.infolist():
                resolved_member = (target_dir / member.filename).resolve()
                if not str(resolved_member).startswith(str(target_dir)):
                    raise FileValidationError(
                        archive,
                        [
                            f"Unsafe archive member path detected (path traversal): '{member.filename}'."
                        ],
                    )
            zf.extractall(target_dir)
    except zipfile.BadZipFile as exc:
        raise FileValidationError(
            archive, [f"Archive '{archive.name}' is not a valid ZIP file: {exc}"]
        ) from exc

    logger.info("Extracted GTFS archive '%s' to '%s'", archive.name, target_dir)
    return target_dir
