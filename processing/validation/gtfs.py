"""Structural and semantic validation for static GTFS archives.

Validates GTFS Schedule archives in a streaming, memory-bounded manner so large
regional feeds (such as Île-de-France Mobilités with >12M stop_times rows) can
be validated reliably on a local workstation.

Note: This custom validator covers core structural integrity, referential keys,
stops hierarchy, stop_times ordering/timing (including GTFS-Flex pickup/drop-off
windows), and calendar operating dates. It does not claim complete GTFS
specification certification; combine with dedicated tools (e.g., MobilityData
GTFS Validator) for exhaustive compliance audits.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
import csv
from datetime import date, datetime, timedelta
import io
from pathlib import Path
import re
from typing import Any
import zipfile

from processing.common.config import StudyAreaConfig
from processing.validation.files import validate_zip_archive
from processing.validation.models import ValidationReport

GTFS_REQUIRED_FILES: tuple[str, ...] = (
    "agency.txt",
    "stops.txt",
    "routes.txt",
    "trips.txt",
    "stop_times.txt",
)

GTFS_CONDITIONAL_CALENDAR_FILES: tuple[str, ...] = (
    "calendar.txt",
    "calendar_dates.txt",
)

GTFS_OPTIONAL_FILES: tuple[str, ...] = (
    "shapes.txt",
    "transfers.txt",
    "feed_info.txt",
    "frequencies.txt",
    "pathways.txt",
    "levels.txt",
    "fare_attributes.txt",
    "fare_rules.txt",
    "translations.txt",
    "attributions.txt",
)

GTFS_REQUIRED_COLUMNS: dict[str, tuple[str, ...]] = {
    "agency.txt": ("agency_name", "agency_url", "agency_timezone"),
    "stops.txt": ("stop_id", "stop_lat", "stop_lon"),
    "routes.txt": ("route_id", "route_type"),
    "trips.txt": ("route_id", "service_id", "trip_id"),
    "stop_times.txt": ("trip_id", "stop_id", "stop_sequence"),
    "calendar.txt": (
        "service_id",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "start_date",
        "end_date",
    ),
    "calendar_dates.txt": ("service_id", "date", "exception_type"),
    "shapes.txt": ("shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence"),
    "transfers.txt": ("transfer_type",),
    "feed_info.txt": ("feed_publisher_name", "feed_publisher_url", "feed_lang"),
}

LOCATION_TYPE_LABELS: dict[str, str] = {
    "0": "stop_point",
    "1": "station",
    "2": "entrance_exit",
    "3": "generic_node",
    "4": "boarding_area",
}

# GTFS time allows hours >= 24 (e.g., 25:30:00 for post-midnight service).
_GTFS_TIME_RE = re.compile(r"^(\d{1,3}):([0-5]\d):([0-5]\d)$")
_GTFS_DATE_RE = re.compile(r"^\d{8}$")
_WEEKDAY_COLS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
_MAX_SAMPLES = 5


def parse_gtfs_time_seconds(value: str) -> int | None:
    """Parse a GTFS time string (H:MM:SS or HH:MM:SS, hours >= 24 allowed)."""
    match = _GTFS_TIME_RE.match(value.strip())
    if match is None:
        return None
    hours, minutes, seconds = (
        int(match.group(1)),
        int(match.group(2)),
        int(match.group(3)),
    )
    return hours * 3600 + minutes * 60 + seconds


def parse_gtfs_date(value: str) -> date | None:
    """Parse a GTFS YYYYMMDD date string."""
    cleaned = value.strip()
    if not _GTFS_DATE_RE.match(cleaned):
        return None
    try:
        return datetime.strptime(cleaned, "%Y%m%d").date()
    except ValueError:
        return None


def _open_gtfs_table(
    archive: zipfile.ZipFile | None,
    member_map: dict[str, str],
    extracted_dir: Path | None,
    filename: str,
) -> tuple[bool, bool, list[str], Iterator[tuple[int, list[str]]] | None]:
    """Open a GTFS CSV table and return (has_bom, is_empty, headers, row_iterator)."""
    raw_stream: io.BufferedIOBase | io.RawIOBase
    if extracted_dir is not None and (extracted_dir / member_map[filename]).is_file():
        file_path = extracted_dir / member_map[filename]
        raw_stream = file_path.open("rb")
    elif archive is not None:
        raw_stream = archive.open(member_map[filename], mode="r")
    else:
        raise FileNotFoundError(f"Cannot open GTFS member '{filename}'.")

    prefix = raw_stream.read(3)
    has_bom = prefix == b"\xef\xbb\xbf"
    if not has_bom:
        raw_stream.close()
        if extracted_dir is not None and (extracted_dir / member_map[filename]).is_file():
            raw_stream = (extracted_dir / member_map[filename]).open("rb")
        elif archive is not None:
            raw_stream = archive.open(member_map[filename], mode="r")

    text_stream = io.TextIOWrapper(
        raw_stream, encoding="utf-8", errors="strict", newline=""
    )
    reader = csv.reader(text_stream)

    try:
        header = next(reader, None)
    except UnicodeDecodeError:
        text_stream.close()
        raise

    if header is None:
        text_stream.close()
        return has_bom, True, [], None

    cleaned_header = [col.strip() for col in header]

    def _row_iter() -> Iterator[tuple[int, list[str]]]:
        try:
            for line_num, row in enumerate(reader, start=2):
                yield line_num, row
        finally:
            text_stream.close()

    return has_bom, False, cleaned_header, _row_iter()


def _validate_header(
    filename: str,
    headers: list[str],
    report: ValidationReport,
) -> dict[str, int] | None:
    """Validate CSV headers (non-empty, no duplicates, required columns present)."""
    if not headers or all(h == "" for h in headers):
        report.add_error(
            "EMPTY_HEADER",
            f"GTFS file '{filename}' has an empty header row.",
            file=filename,
        )
        return None

    seen: set[str] = set()
    duplicates: list[str] = []
    empty_cols: list[int] = []
    for idx, col in enumerate(headers):
        if col == "":
            empty_cols.append(idx)
        elif col in seen:
            duplicates.append(col)
        else:
            seen.add(col)

    if empty_cols:
        report.add_error(
            "EMPTY_COLUMN_NAME",
            f"GTFS file '{filename}' contains empty column name(s) at index {empty_cols}.",
            file=filename,
            indices=empty_cols,
        )

    if duplicates:
        report.add_error(
            "DUPLICATE_HEADER",
            f"GTFS file '{filename}' contains duplicate column header(s): {sorted(set(duplicates))}.",
            file=filename,
            duplicates=sorted(set(duplicates)),
        )
        return None

    required_cols = GTFS_REQUIRED_COLUMNS.get(filename, ())
    missing_cols = [col for col in required_cols if col not in seen]
    if missing_cols:
        report.add_error(
            "MISSING_REQUIRED_COLUMNS",
            f"GTFS file '{filename}' is missing required column(s): {missing_cols}.",
            file=filename,
            missing_columns=missing_cols,
        )

    if filename == "routes.txt":
        if "route_short_name" not in seen and "route_long_name" not in seen:
            report.add_error(
                "MISSING_ROUTE_NAME_COLUMNS",
                "GTFS file 'routes.txt' must contain at least one of 'route_short_name' or 'route_long_name'.",
                file=filename,
            )

    if missing_cols:
        return None

    return {col: idx for idx, col in enumerate(headers)}


def validate_gtfs_archive(
    archive_path: Path,
    *,
    extracted_dir: Path | None = None,
    study_area: StudyAreaConfig | None = None,
    expected_checksum: str | None = None,
    test_crc: bool = True,
) -> ValidationReport:
    """Perform streaming structural and semantic validation on a static GTFS archive.

    Parameters
    ----------
    archive_path:
        Path to the immutable raw GTFS ZIP archive.
    extracted_dir:
        Optional path to an extracted copy of the archive for faster streaming I/O.
        The raw archive is still inspected for ZIP and CRC integrity.
    study_area:
        Optional study area configuration used for informational geographic
        statistics (out-of-area stops are reported separately, never rejected).
    expected_checksum:
        Optional SHA-256 hex digest to verify against the raw ZIP archive.
    test_crc:
        Whether to execute full ZIP CRC verification (``ZipFile.testzip()``).
    """
    path = Path(archive_path)
    zip_report = validate_zip_archive(
        path,
        required_members=GTFS_REQUIRED_FILES,
        optional_members=GTFS_OPTIONAL_FILES,
        expected_checksum=expected_checksum,
        test_crc=test_crc,
    )

    report = ValidationReport(
        target=str(path),
        validator_name="gtfs_validator",
        issues=list(zip_report.issues),
        metrics=dict(zip_report.metrics),
    )

    if not path.is_file() or any(
        issue.code in {"INVALID_ZIP", "EMPTY_ARCHIVE", "FILE_NOT_FOUND"}
        for issue in report.errors
    ):
        return report

    with zipfile.ZipFile(path, mode="r") as archive:
        member_map: dict[str, str] = {}
        for info in archive.infolist():
            if info.is_dir():
                continue
            base_name = Path(info.filename).name
            member_map[base_name] = info.filename

        files_detected = sorted(member_map.keys())
        report.metrics["files_detected"] = files_detected
        report.metrics["required_files_status"] = {
            fname: (fname in member_map) for fname in GTFS_REQUIRED_FILES
        }
        report.metrics["optional_files_status"] = {
            fname: (fname in member_map) for fname in GTFS_OPTIONAL_FILES
        }

        has_calendar = "calendar.txt" in member_map
        has_calendar_dates = "calendar_dates.txt" in member_map
        report.metrics["calendar_files_status"] = {
            "calendar.txt": has_calendar,
            "calendar_dates.txt": has_calendar_dates,
        }
        if not has_calendar and not has_calendar_dates:
            report.add_error(
                "MISSING_CALENDAR_FILES",
                "GTFS specification requires at least one of 'calendar.txt' or 'calendar_dates.txt'.",
            )
            report.metrics["calendar_mode"] = "missing"
        elif has_calendar and has_calendar_dates:
            report.metrics["calendar_mode"] = "both"
        elif has_calendar:
            report.metrics["calendar_mode"] = "calendar_only"
        else:
            report.metrics["calendar_mode"] = "calendar_dates_only"

        bom_files: list[str] = []
        record_counts: dict[str, int] = {}
        headers_by_file: dict[str, list[str]] = {}
        malformed_rows_by_file: dict[str, int] = {}

        stop_location_types: dict[str, str] = {}
        route_ids: set[str] = set()
        trip_ids: set[str] = set()
        used_service_ids: set[str] = set()
        service_ids: set[str] = set()

        # Calendar tracking for operating-date reconciliation
        calendar_rules: dict[str, tuple[date, date, tuple[int, ...]]] = {}
        calendar_dates_by_service: dict[str, dict[str, set[date]]] = defaultdict(
            lambda: {"add": set(), "remove": set()}
        )
        cal_start_min: date | None = None
        cal_end_max: date | None = None
        cd_added_count = 0
        cd_added_min: date | None = None
        cd_added_max: date | None = None
        cd_removed_count = 0
        cd_removed_min: date | None = None
        cd_removed_max: date | None = None

        min_declared_date: date | None = None
        max_declared_date: date | None = None

        geo_stats: dict[str, Any] = {
            "valid_coordinate_stops": 0,
            "invalid_coordinate_stops": 0,
            "null_island_stops": 0,
            "missing_coordinate_stops": 0,
            "min_lat": None,
            "max_lat": None,
            "min_lon": None,
            "max_lon": None,
            "study_area_name": study_area.name if study_area else None,
            "in_study_area_reference_bounds": None,
            "outside_study_area_reference_bounds": None,
            "bounds_by_location_type": {},
        }
        ref_bounds = study_area.reference_bounds_wgs84 if study_area else None
        if ref_bounds is not None:
            geo_stats["in_study_area_reference_bounds"] = 0
            geo_stats["outside_study_area_reference_bounds"] = 0

        stops_hierarchy: dict[str, Any] = {
            "total_records": 0,
            "by_location_type": {
                "0": 0,
                "1": 0,
                "2": 0,
                "3": 0,
                "4": 0,
            },
            "other_location_types": {},
            "missing_coordinates_by_location_type": {},
            "records_with_parent_station": 0,
            "invalid_parent_station_refs": 0,
            "invalid_parent_station_type": 0,
            "station_with_parent_station": 0,
        }

        fk_stats: dict[str, int] = {
            "stops_broken_parent_station_fk": 0,
            "trips_broken_route_fk": 0,
            "trips_broken_service_fk": 0,
            "stop_times_broken_trip_fk": 0,
            "stop_times_broken_stop_fk": 0,
            "transfers_broken_stop_fk": 0,
        }
        stop_time_stats: dict[str, int] = {
            "invalid_arrival_times": 0,
            "invalid_departure_times": 0,
            "post_midnight_times": 0,
            "negative_dwell_times": 0,
            "invalid_stop_sequences": 0,
            "duplicate_stop_sequences": 0,
            "non_monotonic_stop_sequences": 0,
            "non_contiguous_trip_blocks": 0,
            "missing_endpoint_stop_times": 0,
            "gtfs_flex_window_trips": 0,
            "gtfs_flex_window_rows": 0,
            "trips_with_lt_2_stop_times": 0,
            "trips_without_stop_times": 0,
            "null_duration_segments": 0,
        }

        def _track_declared_date(d: date) -> None:
            nonlocal min_declared_date, max_declared_date
            if min_declared_date is None or d < min_declared_date:
                min_declared_date = d
            if max_declared_date is None or d > max_declared_date:
                max_declared_date = d

        def _open_and_check(
            fname: str, *, required: bool
        ) -> tuple[dict[str, int] | None, Iterator[tuple[int, list[str]]] | None]:
            try:
                has_bom, is_empty, headers, row_iter = _open_gtfs_table(
                    archive, member_map, extracted_dir, fname
                )
            except UnicodeDecodeError as exc:
                report.add_error(
                    "INVALID_ENCODING",
                    f"GTFS file '{fname}' is not valid UTF-8: {exc}",
                    file=fname,
                )
                return None, None

            if has_bom:
                bom_files.append(fname)
            if is_empty:
                if required:
                    report.add_error(
                        "EMPTY_FILE",
                        f"Required GTFS file '{fname}' is empty.",
                        file=fname,
                    )
                else:
                    report.add_warning(
                        "EMPTY_OPTIONAL_FILE",
                        f"Optional GTFS file '{fname}' is empty.",
                        file=fname,
                    )
                record_counts[fname] = 0
                return None, None

            headers_by_file[fname] = headers
            col_map = _validate_header(fname, headers, report)
            if col_map is None and row_iter is not None:
                row_iter.close()  # type: ignore[attr-defined]
                return None, None
            return col_map, row_iter

        def _consume_rows(
            fname: str,
            expected_len: int,
            row_iter: Iterator[tuple[int, list[str]]],
        ) -> Iterator[tuple[int, list[str]]]:
            count = 0
            malformed = 0
            malformed_samples: list[int] = []
            try:
                for line_num, row in row_iter:
                    if not row or (len(row) == 1 and row[0].strip() == ""):
                        continue
                    count += 1
                    if len(row) != expected_len:
                        malformed += 1
                        if len(malformed_samples) < _MAX_SAMPLES:
                            malformed_samples.append(line_num)
                        continue
                    yield line_num, row
            except UnicodeDecodeError as exc:
                report.add_error(
                    "INVALID_ENCODING",
                    f"Invalid UTF-8 byte sequence in '{fname}' while streaming rows: {exc}",
                    file=fname,
                )
            except csv.Error as exc:
                report.add_error(
                    "CSV_PARSE_ERROR",
                    f"CSV parsing error in '{fname}': {exc}",
                    file=fname,
                )
            finally:
                record_counts[fname] = count
                if malformed > 0:
                    malformed_rows_by_file[fname] = malformed
                    report.add_error(
                        "MALFORMED_CSV_ROW",
                        f"GTFS file '{fname}' has {malformed} row(s) with inconsistent column count (expected {expected_len}).",
                        file=fname,
                        count=malformed,
                        sample_lines=malformed_samples,
                    )

        # 1. agency.txt
        if "agency.txt" in member_map:
            col_map, row_iter = _open_and_check("agency.txt", required=True)
            if col_map is not None and row_iter is not None:
                agency_count = 0
                has_agency_id = "agency_id" in col_map
                missing_agency_name = 0
                for _ln, row in _consume_rows(
                    "agency.txt", len(headers_by_file["agency.txt"]), row_iter
                ):
                    agency_count += 1
                    if not row[col_map["agency_name"]].strip():
                        missing_agency_name += 1
                if agency_count == 0:
                    report.add_error(
                        "NO_RECORDS",
                        "Required GTFS file 'agency.txt' contains zero data rows.",
                        file="agency.txt",
                    )
                if agency_count > 1 and not has_agency_id:
                    report.add_warning(
                        "MISSING_AGENCY_ID_MULTI_AGENCY",
                        "Multiple agencies found in 'agency.txt' without an 'agency_id' column.",
                        file="agency.txt",
                        agency_count=agency_count,
                    )
                if missing_agency_name > 0:
                    report.add_error(
                        "MISSING_AGENCY_NAME",
                        f"'agency.txt' has {missing_agency_name} row(s) with empty 'agency_name'.",
                        count=missing_agency_name,
                    )

        # 2. stops.txt (with location_type semantics & parent_station hierarchy)
        if "stops.txt" in member_map:
            col_map, row_iter = _open_and_check("stops.txt", required=True)
            if col_map is not None and row_iter is not None:
                id_idx = col_map["stop_id"]
                lat_idx = col_map["stop_lat"]
                lon_idx = col_map["stop_lon"]
                loc_type_idx = col_map.get("location_type")
                parent_idx = col_map.get("parent_station")

                missing_ids = 0
                dup_ids = 0
                dup_samples: list[str] = []
                invalid_coord_samples: list[str] = []
                parent_links: list[tuple[str, str, str]] = []
                missing_coords_by_lt: dict[str, int] = defaultdict(int)
                bounds_by_lt: dict[str, dict[str, Any]] = {}

                for _ln, row in _consume_rows(
                    "stops.txt", len(headers_by_file["stops.txt"]), row_iter
                ):
                    sid = row[id_idx].strip()
                    raw_lt = (
                        row[loc_type_idx].strip() if loc_type_idx is not None else ""
                    )
                    lt_norm = "0" if raw_lt == "" else raw_lt

                    if lt_norm in stops_hierarchy["by_location_type"]:
                        stops_hierarchy["by_location_type"][lt_norm] += 1
                    else:
                        stops_hierarchy["other_location_types"][lt_norm] = (
                            stops_hierarchy["other_location_types"].get(lt_norm, 0) + 1
                        )

                    if not sid:
                        missing_ids += 1
                    elif sid in stop_location_types:
                        dup_ids += 1
                        if len(dup_samples) < _MAX_SAMPLES:
                            dup_samples.append(sid)
                    else:
                        stop_location_types[sid] = lt_norm

                    if parent_idx is not None:
                        parent_val = row[parent_idx].strip()
                        if parent_val:
                            stops_hierarchy["records_with_parent_station"] += 1
                            parent_links.append((sid, lt_norm, parent_val))

                    raw_lat = row[lat_idx].strip()
                    raw_lon = row[lon_idx].strip()
                    coords_required = lt_norm in ("0", "1", "2")

                    if raw_lat == "" or raw_lon == "":
                        missing_coords_by_lt[lt_norm] += 1
                        if coords_required:
                            geo_stats["missing_coordinate_stops"] += 1
                            geo_stats["invalid_coordinate_stops"] += 1
                            if len(invalid_coord_samples) < _MAX_SAMPLES:
                                invalid_coord_samples.append(
                                    f"{sid} (location_type={lt_norm}): empty lat/lon"
                                )
                        continue

                    try:
                        lat = float(raw_lat)
                        lon = float(raw_lon)
                    except ValueError:
                        geo_stats["invalid_coordinate_stops"] += 1
                        if len(invalid_coord_samples) < _MAX_SAMPLES:
                            invalid_coord_samples.append(f"{sid}: ({raw_lat}, {raw_lon})")
                        continue

                    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                        geo_stats["invalid_coordinate_stops"] += 1
                        if len(invalid_coord_samples) < _MAX_SAMPLES:
                            invalid_coord_samples.append(f"{sid}: ({lat}, {lon})")
                        continue

                    if lat == 0.0 and lon == 0.0:
                        geo_stats["null_island_stops"] += 1

                    geo_stats["valid_coordinate_stops"] += 1
                    geo_stats["min_lat"] = (
                        lat
                        if geo_stats["min_lat"] is None
                        else min(geo_stats["min_lat"], lat)
                    )
                    geo_stats["max_lat"] = (
                        lat
                        if geo_stats["max_lat"] is None
                        else max(geo_stats["max_lat"], lat)
                    )
                    geo_stats["min_lon"] = (
                        lon
                        if geo_stats["min_lon"] is None
                        else min(geo_stats["min_lon"], lon)
                    )
                    geo_stats["max_lon"] = (
                        lon
                        if geo_stats["max_lon"] is None
                        else max(geo_stats["max_lon"], lon)
                    )

                    lt_b = bounds_by_lt.get(lt_norm)
                    if lt_b is None:
                        bounds_by_lt[lt_norm] = {
                            "count": 1,
                            "min_lat": lat,
                            "max_lat": lat,
                            "min_lon": lon,
                            "max_lon": lon,
                        }
                    else:
                        lt_b["count"] += 1
                        lt_b["min_lat"] = min(lt_b["min_lat"], lat)
                        lt_b["max_lat"] = max(lt_b["max_lat"], lat)
                        lt_b["min_lon"] = min(lt_b["min_lon"], lon)
                        lt_b["max_lon"] = max(lt_b["max_lon"], lon)

                    if ref_bounds is not None:
                        if ref_bounds.contains(lat, lon):
                            geo_stats["in_study_area_reference_bounds"] += 1
                        else:
                            geo_stats["outside_study_area_reference_bounds"] += 1

                stops_hierarchy["total_records"] = record_counts.get("stops.txt", 0)
                stops_hierarchy["missing_coordinates_by_location_type"] = dict(
                    missing_coords_by_lt
                )
                geo_stats["bounds_by_location_type"] = bounds_by_lt

                # Validate parent_station hierarchy per GTFS specification
                broken_parent_samples: list[str] = []
                bad_parent_type_samples: list[str] = []
                station_parent_samples: list[str] = []
                for sid, lt_norm, parent_val in parent_links:
                    if lt_norm == "1":
                        stops_hierarchy["station_with_parent_station"] += 1
                        if len(station_parent_samples) < _MAX_SAMPLES:
                            station_parent_samples.append(f"{sid}->{parent_val}")
                    if parent_val not in stop_location_types:
                        stops_hierarchy["invalid_parent_station_refs"] += 1
                        fk_stats["stops_broken_parent_station_fk"] += 1
                        if len(broken_parent_samples) < _MAX_SAMPLES:
                            broken_parent_samples.append(f"{sid}->{parent_val}")
                    else:
                        target_lt = stop_location_types[parent_val]
                        if lt_norm in ("0", "2", "3") and target_lt != "1":
                            stops_hierarchy["invalid_parent_station_type"] += 1
                            if len(bad_parent_type_samples) < _MAX_SAMPLES:
                                bad_parent_type_samples.append(
                                    f"{sid}(lt={lt_norm})->{parent_val}(lt={target_lt})"
                                )
                        elif lt_norm == "4" and target_lt != "0":
                            stops_hierarchy["invalid_parent_station_type"] += 1
                            if len(bad_parent_type_samples) < _MAX_SAMPLES:
                                bad_parent_type_samples.append(
                                    f"{sid}(lt=4)->{parent_val}(lt={target_lt})"
                                )

                if record_counts.get("stops.txt", 0) == 0:
                    report.add_error(
                        "NO_RECORDS",
                        "Required GTFS file 'stops.txt' contains zero data rows.",
                        file="stops.txt",
                    )
                if missing_ids > 0:
                    report.add_error(
                        "MISSING_STOP_ID",
                        f"'stops.txt' has {missing_ids} row(s) with empty 'stop_id'.",
                        count=missing_ids,
                    )
                if dup_ids > 0:
                    report.add_error(
                        "DUPLICATE_STOP_ID",
                        f"'stops.txt' has {dup_ids} duplicate 'stop_id' value(s).",
                        count=dup_ids,
                        samples=dup_samples,
                    )
                if geo_stats["invalid_coordinate_stops"] > 0:
                    report.add_error(
                        "INVALID_STOP_COORDINATES",
                        f"'stops.txt' has {geo_stats['invalid_coordinate_stops']} stop(s) with invalid or missing required WGS84 coordinates.",
                        count=geo_stats["invalid_coordinate_stops"],
                        samples=invalid_coord_samples,
                    )
                if stops_hierarchy["invalid_parent_station_refs"] > 0:
                    report.add_error(
                        "BROKEN_PARENT_STATION_FK",
                        f"'stops.txt' has {stops_hierarchy['invalid_parent_station_refs']} 'parent_station' reference(s) not found in 'stops.txt'.",
                        count=stops_hierarchy["invalid_parent_station_refs"],
                        samples=broken_parent_samples,
                    )
                if stops_hierarchy["station_with_parent_station"] > 0:
                    report.add_error(
                        "STATION_WITH_PARENT_STATION",
                        f"'stops.txt' has {stops_hierarchy['station_with_parent_station']} station record(s) (location_type=1) declaring a 'parent_station'.",
                        count=stops_hierarchy["station_with_parent_station"],
                        samples=station_parent_samples,
                    )
                if stops_hierarchy["invalid_parent_station_type"] > 0:
                    report.add_error(
                        "INVALID_PARENT_STATION_TYPE",
                        f"'stops.txt' has {stops_hierarchy['invalid_parent_station_type']} record(s) whose 'parent_station' does not have the required GTFS location_type.",
                        count=stops_hierarchy["invalid_parent_station_type"],
                        samples=bad_parent_type_samples,
                    )
                if geo_stats["null_island_stops"] > 0:
                    report.add_warning(
                        "NULL_ISLAND_COORDINATES",
                        f"'stops.txt' has {geo_stats['null_island_stops']} stop(s) located at (0.0, 0.0).",
                        count=geo_stats["null_island_stops"],
                    )
                if (
                    ref_bounds is not None
                    and geo_stats["outside_study_area_reference_bounds"]
                    and geo_stats["outside_study_area_reference_bounds"] > 0
                ):
                    report.add_info(
                        "STOPS_OUTSIDE_STUDY_AREA_ENVELOPE",
                        (
                            f"{geo_stats['outside_study_area_reference_bounds']} stop record(s) fall outside "
                            f"the configured reference envelope for '{study_area.name}' "
                            f"(expected for regional Île-de-France / Grande Couronne feeds; not rejected)."
                        ),
                        in_study_area=geo_stats["in_study_area_reference_bounds"],
                        outside_study_area=geo_stats["outside_study_area_reference_bounds"],
                    )

        # 3. routes.txt
        if "routes.txt" in member_map:
            col_map, row_iter = _open_and_check("routes.txt", required=True)
            if col_map is not None and row_iter is not None:
                id_idx = col_map["route_id"]
                type_idx = col_map["route_type"]
                missing_ids = 0
                dup_ids = 0
                dup_samples = []
                invalid_route_types = 0

                for _ln, row in _consume_rows(
                    "routes.txt", len(headers_by_file["routes.txt"]), row_iter
                ):
                    rid = row[id_idx].strip()
                    if not rid:
                        missing_ids += 1
                    elif rid in route_ids:
                        dup_ids += 1
                        if len(dup_samples) < _MAX_SAMPLES:
                            dup_samples.append(rid)
                    else:
                        route_ids.add(rid)

                    rtype = row[type_idx].strip()
                    if not rtype.isdigit():
                        invalid_route_types += 1

                if record_counts.get("routes.txt", 0) == 0:
                    report.add_error(
                        "NO_RECORDS",
                        "Required GTFS file 'routes.txt' contains zero data rows.",
                        file="routes.txt",
                    )
                if missing_ids > 0:
                    report.add_error(
                        "MISSING_ROUTE_ID",
                        f"'routes.txt' has {missing_ids} row(s) with empty 'route_id'.",
                        count=missing_ids,
                    )
                if dup_ids > 0:
                    report.add_error(
                        "DUPLICATE_ROUTE_ID",
                        f"'routes.txt' has {dup_ids} duplicate 'route_id' value(s).",
                        count=dup_ids,
                        samples=dup_samples,
                    )
                if invalid_route_types > 0:
                    report.add_warning(
                        "INVALID_ROUTE_TYPE",
                        f"'routes.txt' has {invalid_route_types} row(s) with non-integer 'route_type'.",
                        count=invalid_route_types,
                    )

        # 4. calendar.txt (conditional)
        if has_calendar:
            col_map, row_iter = _open_and_check("calendar.txt", required=True)
            if col_map is not None and row_iter is not None:
                cal_service_ids: set[str] = set()
                dup_cal_services = 0
                invalid_dates = 0
                inverted_ranges = 0
                invalid_flags = 0

                for _ln, row in _consume_rows(
                    "calendar.txt", len(headers_by_file["calendar.txt"]), row_iter
                ):
                    svc = row[col_map["service_id"]].strip()
                    if svc in cal_service_ids:
                        dup_cal_services += 1
                    elif svc:
                        cal_service_ids.add(svc)
                        service_ids.add(svc)

                    day_flags: list[int] = []
                    flags_ok = True
                    for day_col in _WEEKDAY_COLS:
                        val = row[col_map[day_col]].strip()
                        if val not in ("0", "1"):
                            invalid_flags += 1
                            flags_ok = False
                        else:
                            day_flags.append(int(val))

                    sd = parse_gtfs_date(row[col_map["start_date"]])
                    ed = parse_gtfs_date(row[col_map["end_date"]])
                    if sd is None or ed is None:
                        invalid_dates += 1
                    else:
                        if ed < sd:
                            inverted_ranges += 1
                        else:
                            if svc and flags_ok:
                                calendar_rules[svc] = (sd, ed, tuple(day_flags))
                            cal_start_min = (
                                sd if cal_start_min is None else min(cal_start_min, sd)
                            )
                            cal_end_max = (
                                ed if cal_end_max is None else max(cal_end_max, ed)
                            )
                        _track_declared_date(sd)
                        _track_declared_date(ed)

                if dup_cal_services > 0:
                    report.add_error(
                        "DUPLICATE_CALENDAR_SERVICE_ID",
                        f"'calendar.txt' has {dup_cal_services} duplicate 'service_id' value(s).",
                        count=dup_cal_services,
                    )
                if invalid_dates > 0:
                    report.add_error(
                        "INVALID_CALENDAR_DATE",
                        f"'calendar.txt' has {invalid_dates} row(s) with invalid YYYYMMDD dates.",
                        count=invalid_dates,
                    )
                if inverted_ranges > 0:
                    report.add_error(
                        "INVERTED_CALENDAR_DATE_RANGE",
                        f"'calendar.txt' has {inverted_ranges} row(s) where end_date < start_date.",
                        count=inverted_ranges,
                    )
                if invalid_flags > 0:
                    report.add_error(
                        "INVALID_CALENDAR_WEEKDAY_FLAG",
                        f"'calendar.txt' has {invalid_flags} non-binary weekday flag(s).",
                        count=invalid_flags,
                    )

        # 5. calendar_dates.txt (conditional)
        if has_calendar_dates:
            col_map, row_iter = _open_and_check(
                "calendar_dates.txt", required=not has_calendar
            )
            if col_map is not None and row_iter is not None:
                invalid_cd_dates = 0
                invalid_exc_types = 0

                for _ln, row in _consume_rows(
                    "calendar_dates.txt",
                    len(headers_by_file["calendar_dates.txt"]),
                    row_iter,
                ):
                    svc = row[col_map["service_id"]].strip()
                    if svc:
                        service_ids.add(svc)

                    cd = parse_gtfs_date(row[col_map["date"]])
                    et = row[col_map["exception_type"]].strip()
                    if cd is None:
                        invalid_cd_dates += 1
                    else:
                        _track_declared_date(cd)

                    if et not in ("1", "2"):
                        invalid_exc_types += 1
                    elif cd is not None and svc:
                        if et == "1":
                            cd_added_count += 1
                            cd_added_min = (
                                cd if cd_added_min is None else min(cd_added_min, cd)
                            )
                            cd_added_max = (
                                cd if cd_added_max is None else max(cd_added_max, cd)
                            )
                            calendar_dates_by_service[svc]["add"].add(cd)
                        else:
                            cd_removed_count += 1
                            cd_removed_min = (
                                cd
                                if cd_removed_min is None
                                else min(cd_removed_min, cd)
                            )
                            cd_removed_max = (
                                cd
                                if cd_removed_max is None
                                else max(cd_removed_max, cd)
                            )
                            calendar_dates_by_service[svc]["remove"].add(cd)

                if invalid_cd_dates > 0:
                    report.add_error(
                        "INVALID_CALENDAR_DATE",
                        f"'calendar_dates.txt' has {invalid_cd_dates} row(s) with invalid YYYYMMDD date.",
                        count=invalid_cd_dates,
                    )
                if invalid_exc_types > 0:
                    report.add_error(
                        "INVALID_EXCEPTION_TYPE",
                        f"'calendar_dates.txt' has {invalid_exc_types} row(s) with invalid 'exception_type' (expected 1 or 2).",
                        count=invalid_exc_types,
                    )

        # 6. trips.txt
        if "trips.txt" in member_map:
            col_map, row_iter = _open_and_check("trips.txt", required=True)
            if col_map is not None and row_iter is not None:
                tid_idx = col_map["trip_id"]
                rid_idx = col_map["route_id"]
                sid_idx = col_map["service_id"]
                missing_tids = 0
                dup_tids = 0
                dup_samples = []
                broken_route_samples: list[str] = []
                broken_service_samples: list[str] = []

                for _ln, row in _consume_rows(
                    "trips.txt", len(headers_by_file["trips.txt"]), row_iter
                ):
                    tid = row[tid_idx].strip()
                    rid = row[rid_idx].strip()
                    svc = row[sid_idx].strip()

                    if not tid:
                        missing_tids += 1
                    elif tid in trip_ids:
                        dup_tids += 1
                        if len(dup_samples) < _MAX_SAMPLES:
                            dup_samples.append(tid)
                    else:
                        trip_ids.add(tid)

                    if svc:
                        used_service_ids.add(svc)

                    if route_ids and rid not in route_ids:
                        fk_stats["trips_broken_route_fk"] += 1
                        if len(broken_route_samples) < _MAX_SAMPLES:
                            broken_route_samples.append(f"{tid}->{rid}")

                    if service_ids and svc not in service_ids:
                        fk_stats["trips_broken_service_fk"] += 1
                        if len(broken_service_samples) < _MAX_SAMPLES:
                            broken_service_samples.append(f"{tid}->{svc}")

                if record_counts.get("trips.txt", 0) == 0:
                    report.add_error(
                        "NO_RECORDS",
                        "Required GTFS file 'trips.txt' contains zero data rows.",
                        file="trips.txt",
                    )
                if missing_tids > 0:
                    report.add_error(
                        "MISSING_TRIP_ID",
                        f"'trips.txt' has {missing_tids} row(s) with empty 'trip_id'.",
                        count=missing_tids,
                    )
                if dup_tids > 0:
                    report.add_error(
                        "DUPLICATE_TRIP_ID",
                        f"'trips.txt' has {dup_tids} duplicate 'trip_id' value(s).",
                        count=dup_tids,
                        samples=dup_samples,
                    )
                if fk_stats["trips_broken_route_fk"] > 0:
                    report.add_error(
                        "BROKEN_TRIP_ROUTE_FK",
                        f"'trips.txt' has {fk_stats['trips_broken_route_fk']} row(s) referencing non-existent 'route_id'.",
                        count=fk_stats["trips_broken_route_fk"],
                        samples=broken_route_samples,
                    )
                if fk_stats["trips_broken_service_fk"] > 0:
                    report.add_error(
                        "BROKEN_TRIP_SERVICE_FK",
                        f"'trips.txt' has {fk_stats['trips_broken_service_fk']} row(s) referencing non-existent 'service_id'.",
                        count=fk_stats["trips_broken_service_fk"],
                        samples=broken_service_samples,
                    )

        # Compute actual operating date span for all services used by trips.txt
        actual_op_min: date | None = None
        actual_op_max: date | None = None
        zero_active_day_services = 0
        for svc in used_service_ids:
            active_days: set[date] = set()
            if svc in calendar_rules:
                sd, ed, day_flags = calendar_rules[svc]
                # Guard against absurdly wide erroneous ranges (> 10 years)
                if (ed - sd).days <= 3660:
                    cur = sd
                    while cur <= ed:
                        if day_flags[cur.weekday()] == 1:
                            active_days.add(cur)
                        cur += timedelta(days=1)
            if svc in calendar_dates_by_service:
                active_days.update(calendar_dates_by_service[svc]["add"])
                active_days.difference_update(calendar_dates_by_service[svc]["remove"])
            if not active_days:
                zero_active_day_services += 1
            else:
                s_min = min(active_days)
                s_max = max(active_days)
                actual_op_min = (
                    s_min if actual_op_min is None else min(actual_op_min, s_min)
                )
                actual_op_max = (
                    s_max if actual_op_max is None else max(actual_op_max, s_max)
                )

        if zero_active_day_services > 0 and service_ids:
            report.add_warning(
                "SERVICE_WITH_NO_ACTIVE_DAYS",
                f"{zero_active_day_services} service_id(s) referenced in 'trips.txt' have zero active operating days after applying weekday flags and calendar_dates exceptions.",
                count=zero_active_day_services,
            )

        # 7. stop_times.txt (streamed with trip contiguity, per-trip sequence uniqueness, & GTFS-Flex endpoint check)
        if "stop_times.txt" in member_map:
            col_map, row_iter = _open_and_check("stop_times.txt", required=True)
            if col_map is not None and row_iter is not None:
                tid_idx = col_map["trip_id"]
                sid_idx = col_map["stop_id"]
                seq_idx = col_map["stop_sequence"]
                arr_idx = col_map.get("arrival_time")
                dep_idx = col_map.get("departure_time")
                win_start_idx = col_map.get("start_pickup_drop_off_window")
                win_end_idx = col_map.get("end_pickup_drop_off_window")

                seen_finished_trips: set[str] = set()
                current_trip: str | None = None
                current_trip_seqs: set[int] = set()
                prev_seq: int | None = None
                prev_dep_sec: int | None = None
                current_trip_rows = 0
                current_trip_first_missing_nonflex = False
                current_trip_last_missing_nonflex = False
                current_trip_has_flex = False

                bad_trip_fk_samples: list[str] = []
                bad_stop_fk_samples: list[str] = []
                bad_time_samples: list[str] = []
                bad_seq_samples: list[str] = []
                non_contig_samples: list[str] = []
                missing_endpoint_samples: list[str] = []

                def _finalize_trip_block() -> None:
                    if current_trip is None:
                        return
                    if current_trip_rows < 2:
                        stop_time_stats["trips_with_lt_2_stop_times"] += 1
                    if current_trip_has_flex:
                        stop_time_stats["gtfs_flex_window_trips"] += 1
                    if current_trip_first_missing_nonflex or current_trip_last_missing_nonflex:
                        stop_time_stats["missing_endpoint_stop_times"] += 1
                        if len(missing_endpoint_samples) < _MAX_SAMPLES:
                            missing_endpoint_samples.append(current_trip)

                for ln, row in _consume_rows(
                    "stop_times.txt", len(headers_by_file["stop_times.txt"]), row_iter
                ):
                    tid = row[tid_idx].strip()
                    sid = row[sid_idx].strip()
                    raw_seq = row[seq_idx].strip()

                    if trip_ids and tid not in trip_ids:
                        fk_stats["stop_times_broken_trip_fk"] += 1
                        if len(bad_trip_fk_samples) < _MAX_SAMPLES:
                            bad_trip_fk_samples.append(f"L{ln}:{tid}")

                    if stop_location_types and sid not in stop_location_types:
                        fk_stats["stop_times_broken_stop_fk"] += 1
                        if len(bad_stop_fk_samples) < _MAX_SAMPLES:
                            bad_stop_fk_samples.append(f"L{ln}:{sid}")

                    seq_val: int | None = None
                    try:
                        seq_val = int(raw_seq)
                        if seq_val < 0:
                            raise ValueError("negative stop_sequence")
                    except ValueError:
                        stop_time_stats["invalid_stop_sequences"] += 1
                        if len(bad_seq_samples) < _MAX_SAMPLES:
                            bad_seq_samples.append(f"L{ln}:{raw_seq}")

                    raw_arr = row[arr_idx].strip() if arr_idx is not None else ""
                    raw_dep = row[dep_idx].strip() if dep_idx is not None else ""
                    has_flex_window = bool(
                        win_start_idx is not None
                        and win_end_idx is not None
                        and row[win_start_idx].strip()
                        and row[win_end_idx].strip()
                    )
                    if has_flex_window:
                        stop_time_stats["gtfs_flex_window_rows"] += 1

                    arr_sec: int | None = None
                    dep_sec: int | None = None
                    if raw_arr != "":
                        arr_sec = parse_gtfs_time_seconds(raw_arr)
                        if arr_sec is None:
                            stop_time_stats["invalid_arrival_times"] += 1
                            if len(bad_time_samples) < _MAX_SAMPLES:
                                bad_time_samples.append(f"L{ln}:arr={raw_arr}")
                        elif arr_sec >= 86400:
                            stop_time_stats["post_midnight_times"] += 1

                    if raw_dep != "":
                        dep_sec = parse_gtfs_time_seconds(raw_dep)
                        if dep_sec is None:
                            stop_time_stats["invalid_departure_times"] += 1
                            if len(bad_time_samples) < _MAX_SAMPLES:
                                bad_time_samples.append(f"L{ln}:dep={raw_dep}")
                        elif dep_sec >= 86400:
                            stop_time_stats["post_midnight_times"] += 1

                    if arr_sec is not None and dep_sec is not None and dep_sec < arr_sec:
                        stop_time_stats["negative_dwell_times"] += 1

                    row_missing_nonflex = (
                        (arr_idx is not None or dep_idx is not None)
                        and (raw_arr == "" or raw_dep == "")
                        and not has_flex_window
                    )

                    if tid != current_trip:
                        if current_trip is not None:
                            _finalize_trip_block()
                            seen_finished_trips.add(current_trip)
                        if tid in seen_finished_trips:
                            stop_time_stats["non_contiguous_trip_blocks"] += 1
                            if len(non_contig_samples) < _MAX_SAMPLES:
                                non_contig_samples.append(tid)
                        current_trip = tid
                        current_trip_seqs = {seq_val} if seq_val is not None else set()
                        prev_seq = seq_val
                        prev_dep_sec = dep_sec
                        current_trip_rows = 1
                        current_trip_first_missing_nonflex = row_missing_nonflex
                        current_trip_last_missing_nonflex = row_missing_nonflex
                        current_trip_has_flex = has_flex_window
                    else:
                        current_trip_rows += 1
                        if has_flex_window:
                            current_trip_has_flex = True
                        current_trip_last_missing_nonflex = row_missing_nonflex
                        if seq_val is not None:
                            if seq_val in current_trip_seqs:
                                stop_time_stats["duplicate_stop_sequences"] += 1
                            else:
                                current_trip_seqs.add(seq_val)
                            if prev_seq is not None and seq_val < prev_seq:
                                stop_time_stats["non_monotonic_stop_sequences"] += 1
                            prev_seq = seq_val
                        if (
                            arr_sec is not None
                            and prev_dep_sec is not None
                            and arr_sec == prev_dep_sec
                        ):
                            stop_time_stats["null_duration_segments"] += 1
                        prev_dep_sec = dep_sec

                _finalize_trip_block()
                if current_trip is not None:
                    seen_finished_trips.add(current_trip)

                if trip_ids:
                    missing_st_trips = len(trip_ids - seen_finished_trips)
                    stop_time_stats["trips_without_stop_times"] = missing_st_trips
                else:
                    missing_st_trips = 0

                if record_counts.get("stop_times.txt", 0) == 0:
                    report.add_error(
                        "NO_RECORDS",
                        "Required GTFS file 'stop_times.txt' contains zero data rows.",
                        file="stop_times.txt",
                    )
                if fk_stats["stop_times_broken_trip_fk"] > 0:
                    report.add_error(
                        "BROKEN_STOP_TIMES_TRIP_FK",
                        f"'stop_times.txt' has {fk_stats['stop_times_broken_trip_fk']} row(s) referencing non-existent 'trip_id'.",
                        count=fk_stats["stop_times_broken_trip_fk"],
                        samples=bad_trip_fk_samples,
                    )
                if fk_stats["stop_times_broken_stop_fk"] > 0:
                    report.add_error(
                        "BROKEN_STOP_TIMES_STOP_FK",
                        f"'stop_times.txt' has {fk_stats['stop_times_broken_stop_fk']} row(s) referencing non-existent 'stop_id'.",
                        count=fk_stats["stop_times_broken_stop_fk"],
                        samples=bad_stop_fk_samples,
                    )
                if stop_time_stats["invalid_stop_sequences"] > 0:
                    report.add_error(
                        "INVALID_STOP_SEQUENCE",
                        f"'stop_times.txt' has {stop_time_stats['invalid_stop_sequences']} invalid or negative 'stop_sequence' value(s).",
                        count=stop_time_stats["invalid_stop_sequences"],
                        samples=bad_seq_samples,
                    )
                if stop_time_stats["duplicate_stop_sequences"] > 0:
                    report.add_error(
                        "DUPLICATE_STOP_SEQUENCE",
                        f"'stop_times.txt' has {stop_time_stats['duplicate_stop_sequences']} duplicate 'stop_sequence' value(s) within trip blocks.",
                        count=stop_time_stats["duplicate_stop_sequences"],
                    )
                if stop_time_stats["non_monotonic_stop_sequences"] > 0:
                    report.add_warning(
                        "NON_MONOTONIC_STOP_SEQUENCE",
                        f"'stop_times.txt' has {stop_time_stats['non_monotonic_stop_sequences']} out-of-order 'stop_sequence' row(s) within trip blocks.",
                        count=stop_time_stats["non_monotonic_stop_sequences"],
                    )
                if stop_time_stats["non_contiguous_trip_blocks"] > 0:
                    report.add_warning(
                        "NON_CONTIGUOUS_TRIP_BLOCK",
                        f"'stop_times.txt' is not fully grouped by 'trip_id': {stop_time_stats['non_contiguous_trip_blocks']} trip block re-entry(ies) detected.",
                        count=stop_time_stats["non_contiguous_trip_blocks"],
                        samples=non_contig_samples,
                    )
                if stop_time_stats["missing_endpoint_stop_times"] > 0:
                    report.add_error(
                        "MISSING_ENDPOINT_STOP_TIME",
                        f"{stop_time_stats['missing_endpoint_stop_times']} non-Flex trip(s) have empty arrival/departure times on their first or last stop_time.",
                        count=stop_time_stats["missing_endpoint_stop_times"],
                        samples=missing_endpoint_samples,
                    )
                if stop_time_stats["gtfs_flex_window_trips"] > 0:
                    report.add_info(
                        "GTFS_FLEX_WINDOW_TRIPS_DETECTED",
                        (
                            f"{stop_time_stats['gtfs_flex_window_trips']} trip(s) "
                            f"({stop_time_stats['gtfs_flex_window_rows']} stop_times rows) use GTFS-Flex "
                            f"pickup/drop-off windows instead of fixed arrival/departure times "
                            f"(valid under GTFS-Flex; legacy non-Flex validators may flag these as interpolation errors)."
                        ),
                        trips=stop_time_stats["gtfs_flex_window_trips"],
                        rows=stop_time_stats["gtfs_flex_window_rows"],
                    )
                if stop_time_stats["trips_with_lt_2_stop_times"] > 0:
                    report.add_warning(
                        "UNUSABLE_TRIP_FEW_STOPS",
                        f"{stop_time_stats['trips_with_lt_2_stop_times']} trip block(s) have fewer than 2 stop_times.",
                        count=stop_time_stats["trips_with_lt_2_stop_times"],
                    )
                if missing_st_trips > 0:
                    report.add_warning(
                        "TRIP_WITHOUT_STOP_TIMES",
                        f"{missing_st_trips} trip(s) in 'trips.txt' have zero rows in 'stop_times.txt'.",
                        count=missing_st_trips,
                    )
                invalid_times_total = (
                    stop_time_stats["invalid_arrival_times"]
                    + stop_time_stats["invalid_departure_times"]
                )
                if invalid_times_total > 0:
                    report.add_error(
                        "INVALID_GTFS_TIME",
                        f"'stop_times.txt' has {invalid_times_total} invalid GTFS time value(s).",
                        count=invalid_times_total,
                        samples=bad_time_samples,
                    )
                if stop_time_stats["negative_dwell_times"] > 0:
                    report.add_warning(
                        "NEGATIVE_DWELL_TIME",
                        f"'stop_times.txt' has {stop_time_stats['negative_dwell_times']} row(s) where departure_time < arrival_time.",
                        count=stop_time_stats["negative_dwell_times"],
                    )

        # 8. Optional files: transfers.txt, shapes.txt, feed_info.txt, and row counts for remaining .txt
        if "transfers.txt" in member_map:
            col_map, row_iter = _open_and_check("transfers.txt", required=False)
            if col_map is not None and row_iter is not None:
                from_idx = col_map.get("from_stop_id")
                to_idx = col_map.get("to_stop_id")
                for _ln, row in _consume_rows(
                    "transfers.txt", len(headers_by_file["transfers.txt"]), row_iter
                ):
                    if from_idx is not None:
                        fs = row[from_idx].strip()
                        if fs and stop_location_types and fs not in stop_location_types:
                            fk_stats["transfers_broken_stop_fk"] += 1
                    if to_idx is not None:
                        ts = row[to_idx].strip()
                        if ts and stop_location_types and ts not in stop_location_types:
                            fk_stats["transfers_broken_stop_fk"] += 1
                if fk_stats["transfers_broken_stop_fk"] > 0:
                    report.add_warning(
                        "BROKEN_TRANSFER_STOP_FK",
                        f"'transfers.txt' has {fk_stats['transfers_broken_stop_fk']} stop reference(s) not found in 'stops.txt'.",
                        count=fk_stats["transfers_broken_stop_fk"],
                    )

        if "shapes.txt" in member_map:
            col_map, row_iter = _open_and_check("shapes.txt", required=False)
            if col_map is not None and row_iter is not None:
                for _ln, _row in _consume_rows(
                    "shapes.txt", len(headers_by_file["shapes.txt"]), row_iter
                ):
                    pass

        feed_info_records: list[dict[str, str]] = []
        if "feed_info.txt" in member_map:
            col_map, row_iter = _open_and_check("feed_info.txt", required=False)
            if col_map is not None and row_iter is not None:
                hdrs = headers_by_file["feed_info.txt"]
                for _ln, row in _consume_rows("feed_info.txt", len(hdrs), row_iter):
                    rec = {hdrs[i]: row[i].strip() for i in range(len(hdrs))}
                    feed_info_records.append(rec)
                    if rec.get("feed_start_date"):
                        parsed_fs = parse_gtfs_date(rec["feed_start_date"])
                        if parsed_fs:
                            _track_declared_date(parsed_fs)
                    if rec.get("feed_end_date"):
                        parsed_fe = parse_gtfs_date(rec["feed_end_date"])
                        if parsed_fe:
                            _track_declared_date(parsed_fe)

        already_processed = {
            "agency.txt",
            "stops.txt",
            "routes.txt",
            "calendar.txt",
            "calendar_dates.txt",
            "trips.txt",
            "stop_times.txt",
            "transfers.txt",
            "shapes.txt",
            "feed_info.txt",
        }
        for fname in files_detected:
            if fname in already_processed or not fname.lower().endswith(".txt"):
                continue
            col_map, row_iter = _open_and_check(fname, required=False)
            if col_map is not None and row_iter is not None:
                for _ln, _row in _consume_rows(
                    fname, len(headers_by_file[fname]), row_iter
                ):
                    pass

        if bom_files:
            report.add_info(
                "UTF8_BOM_DETECTED",
                f"UTF-8 BOM detected and handled cleanly in {len(bom_files)} file(s).",
                files=sorted(bom_files),
            )

        effective_start = actual_op_min or min_declared_date
        effective_end = actual_op_max or max_declared_date

        report.metrics["record_counts"] = record_counts
        report.metrics["headers_by_file"] = headers_by_file
        report.metrics["bom_files"] = sorted(bom_files)
        report.metrics["malformed_rows_by_file"] = malformed_rows_by_file
        report.metrics["stops_hierarchy"] = stops_hierarchy
        report.metrics["service_date_coverage"] = {
            "start_date": effective_start.isoformat() if effective_start else None,
            "end_date": effective_end.isoformat() if effective_end else None,
            "calendar_start_date_min": (
                cal_start_min.isoformat() if cal_start_min else None
            ),
            "calendar_end_date_max": cal_end_max.isoformat() if cal_end_max else None,
            "calendar_dates_added_count": cd_added_count,
            "calendar_dates_added_min": (
                cd_added_min.isoformat() if cd_added_min else None
            ),
            "calendar_dates_added_max": (
                cd_added_max.isoformat() if cd_added_max else None
            ),
            "calendar_dates_removed_count": cd_removed_count,
            "calendar_dates_removed_min": (
                cd_removed_min.isoformat() if cd_removed_min else None
            ),
            "calendar_dates_removed_max": (
                cd_removed_max.isoformat() if cd_removed_max else None
            ),
            "actual_operating_start_date": (
                actual_op_min.isoformat() if actual_op_min else None
            ),
            "actual_operating_end_date": (
                actual_op_max.isoformat() if actual_op_max else None
            ),
            "used_service_ids_count": len(used_service_ids),
            "services_with_zero_active_days": zero_active_day_services,
        }
        report.metrics["geographic_stats"] = geo_stats
        report.metrics["foreign_key_checks"] = fk_stats
        report.metrics["stop_time_checks"] = stop_time_stats
        if feed_info_records:
            report.metrics["feed_info"] = feed_info_records[0]

    return report
