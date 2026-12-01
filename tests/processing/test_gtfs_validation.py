"""Unit tests for GTFS structural and semantic validation on synthetic ZIP fixtures."""

from __future__ import annotations

from pathlib import Path
import zipfile

from processing.common.config import ReferenceBoundsWGS84, StudyAreaConfig
from processing.common.metadata import ValidationStatus
from processing.validation.gtfs import (
    parse_gtfs_date,
    parse_gtfs_time_seconds,
    validate_gtfs_archive,
)


def _base_gtfs_files() -> dict[str, str | bytes]:
    """Return a minimal spec-compliant synthetic GTFS feed centered on Paris."""
    return {
        "agency.txt": (
            "agency_id,agency_name,agency_url,agency_timezone\n"
            "IDFM,Ile-de-France Mobilites,https://www.iledefrance-mobilites.fr,Europe/Paris\n"
        ),
        "stops.txt": (
            "stop_id,stop_name,stop_lat,stop_lon,location_type\n"
            "S1,Chatelet,48.8584,2.3470,0\n"
            "S2,Nation,48.8483,2.3959,0\n"
            "S3,Melun Regional,48.5276,2.6554,0\n"
        ),
        "routes.txt": (
            "route_id,agency_id,route_short_name,route_long_name,route_type\n"
            "R1,IDFM,1,La Defense - Chateau de Vincennes,1\n"
        ),
        "calendar.txt": (
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
            "SVC1,1,1,1,1,1,1,1,20261127,20261229\n"
        ),
        "trips.txt": (
            "route_id,service_id,trip_id\n"
            "R1,SVC1,T1\n"
        ),
        "stop_times.txt": (
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
            "T1,23:55:00,23:56:00,S1,1\n"
            "T1,24:10:00,24:11:00,S2,2\n"
            "T1,25:05:00,25:05:00,S3,3\n"
        ),
    }


def _write_gtfs_zip(path: Path, files: dict[str, str | bytes]) -> Path:
    with zipfile.ZipFile(path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            if isinstance(content, bytes):
                zf.writestr(name, content)
            else:
                zf.writestr(name, content.encode("utf-8"))
    return path


def _paris_study_area() -> StudyAreaConfig:
    return StudyAreaConfig(
        name="Paris and Petite Couronne",
        code="IDF_PETITE_COURONNE",
        region="Île-de-France",
        country="France",
        departments=["75", "92", "93", "94"],
        reference_geographic_vintage="2025-01-01",
        reference_bounds_wgs84=ReferenceBoundsWGS84(
            min_lon=2.15,
            min_lat=48.72,
            max_lon=2.61,
            max_lat=49.01,
        ),
    )


def test_valid_gtfs_archive_with_post_midnight_times_bom_and_regional_stops(
    tmp_path: Path,
) -> None:
    files = _base_gtfs_files()
    # Add UTF-8 BOM to stops.txt to confirm transparent BOM handling
    files["stops.txt"] = b"\xef\xbb\xbf" + str(files["stops.txt"]).encode("utf-8")
    archive = _write_gtfs_zip(tmp_path / "valid_gtfs.zip", files)

    report = validate_gtfs_archive(archive, study_area=_paris_study_area())

    assert report.is_valid is True
    assert report.status == ValidationStatus.PASSED
    assert report.metrics["calendar_mode"] == "calendar_only"
    assert report.metrics["bom_files"] == ["stops.txt"]
    assert report.metrics["record_counts"]["stops.txt"] == 3
    assert report.metrics["record_counts"]["stop_times.txt"] == 3
    assert report.metrics["stop_time_checks"]["post_midnight_times"] == 4
    assert report.metrics["service_date_coverage"]["start_date"] == "2026-11-27"
    assert report.metrics["service_date_coverage"]["end_date"] == "2026-12-29"
    assert report.metrics["service_date_coverage"]["actual_operating_start_date"] == "2026-11-27"
    assert report.metrics["service_date_coverage"]["actual_operating_end_date"] == "2026-12-29"
    # Regional stop S3 (Melun) is reported separately, never rejected as invalid
    geo = report.metrics["geographic_stats"]
    assert geo["valid_coordinate_stops"] == 3
    assert geo["in_study_area_reference_bounds"] == 2
    assert geo["outside_study_area_reference_bounds"] == 1
    # Missing optional files (shapes.txt, transfers.txt) do not fail validation
    assert report.metrics["optional_files_status"]["shapes.txt"] is False
    assert report.metrics["optional_files_status"]["transfers.txt"] is False


def test_calendar_conditional_requirements(tmp_path: Path) -> None:
    # Case 1: calendar_dates.txt only (no calendar.txt) -> VALID
    files_cd = _base_gtfs_files()
    del files_cd["calendar.txt"]
    files_cd["calendar_dates.txt"] = (
        "service_id,date,exception_type\n"
        "SVC1,20261201,1\n"
    )
    report_cd = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "cd_only.zip", files_cd))
    assert report_cd.is_valid is True
    assert report_cd.metrics["calendar_mode"] == "calendar_dates_only"

    # Case 2: neither calendar.txt nor calendar_dates.txt -> INVALID
    files_none = _base_gtfs_files()
    del files_none["calendar.txt"]
    report_none = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "no_cal.zip", files_none))
    assert report_none.is_valid is False
    assert any(i.code == "MISSING_CALENDAR_FILES" for i in report_none.errors)


def test_missing_required_file_and_invalid_zip(tmp_path: Path) -> None:
    files = _base_gtfs_files()
    del files["routes.txt"]
    report_missing = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "missing_routes.zip", files))
    assert report_missing.is_valid is False
    assert any(i.code == "MISSING_REQUIRED_MEMBER" for i in report_missing.errors)

    corrupt = tmp_path / "corrupt.zip"
    corrupt.write_bytes(b"not-a-zip-archive")
    report_corrupt = validate_gtfs_archive(corrupt)
    assert report_corrupt.is_valid is False
    assert any(i.code == "INVALID_ZIP" for i in report_corrupt.errors)


def test_missing_required_columns_duplicate_headers_and_malformed_rows(
    tmp_path: Path,
) -> None:
    files = _base_gtfs_files()
    files["stops.txt"] = "stop_id,stop_name\nS1,Chatelet\n"  # missing stop_lat, stop_lon
    files["routes.txt"] = "route_id,route_id,route_short_name,route_type\nR1,R1,1,1\n"
    files["agency.txt"] = (
        "agency_id,agency_name,agency_url,agency_timezone\n"
        "IDFM,OnlyThreeCols,https://example.org\n"
    )
    report = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "bad_structure.zip", files))
    codes = {i.code for i in report.errors}
    assert "MISSING_REQUIRED_COLUMNS" in codes
    assert "DUPLICATE_HEADER" in codes
    assert "MALFORMED_CSV_ROW" in codes


def test_duplicate_ids_and_invalid_coordinates(tmp_path: Path) -> None:
    files = _base_gtfs_files()
    files["stops.txt"] = (
        "stop_id,stop_name,stop_lat,stop_lon,location_type\n"
        "S1,Chatelet,48.8584,2.3470,0\n"
        "S1,DuplicateStop,95.0000,2.3500,0\n"
        "S2,BadCoord,not_a_number,2.3959,0\n"
    )
    files["routes.txt"] = (
        "route_id,route_short_name,route_type\n"
        "R1,1,1\n"
        "R1,1-dup,1\n"
    )
    files["trips.txt"] = (
        "route_id,service_id,trip_id\n"
        "R1,SVC1,T1\n"
        "R1,SVC1,T1\n"
    )
    report = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "dups_coords.zip", files))
    codes = {i.code for i in report.errors}
    assert {
        "DUPLICATE_STOP_ID",
        "INVALID_STOP_COORDINATES",
        "DUPLICATE_ROUTE_ID",
        "DUPLICATE_TRIP_ID",
    } <= codes


def test_broken_foreign_keys_and_invalid_stop_times(tmp_path: Path) -> None:
    files = _base_gtfs_files()
    files["trips.txt"] = (
        "route_id,service_id,trip_id\n"
        "R1,SVC1,T1\n"
        "UNKNOWN_ROUTE,UNKNOWN_SVC,T2\n"
    )
    files["stop_times.txt"] = (
        "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
        "T1,08:10:00,08:05:00,S1,1\n"      # negative dwell time (warning)
        "T1,08:65:00,08:70:00,S2,1\n"      # invalid time + duplicate stop_sequence
        "UNKNOWN_TRIP,09:00:00,09:01:00,UNKNOWN_STOP,-3\n"  # broken FKs + negative sequence
    )
    report = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "broken_fk_times.zip", files))
    error_codes = {i.code for i in report.errors}
    warning_codes = {i.code for i in report.warnings}

    assert {
        "BROKEN_TRIP_ROUTE_FK",
        "BROKEN_TRIP_SERVICE_FK",
        "BROKEN_STOP_TIMES_TRIP_FK",
        "BROKEN_STOP_TIMES_STOP_FK",
        "INVALID_GTFS_TIME",
        "INVALID_STOP_SEQUENCE",
        "DUPLICATE_STOP_SEQUENCE",
    } <= error_codes
    assert "NEGATIVE_DWELL_TIME" in warning_codes


def test_gtfs_time_and_date_parsers() -> None:
    assert parse_gtfs_time_seconds("0:05:00") == 300
    assert parse_gtfs_time_seconds("25:30:15") == 25 * 3600 + 30 * 60 + 15
    assert parse_gtfs_time_seconds("12:60:00") is None
    assert parse_gtfs_time_seconds("-01:00:00") is None

    assert parse_gtfs_date("20261201") is not None
    assert parse_gtfs_date("20260230") is None
    assert parse_gtfs_date("2026-12-01") is None


def test_stops_hierarchy_location_types_and_parent_station_validation(
    tmp_path: Path,
) -> None:
    files = _base_gtfs_files()
    files["stops.txt"] = (
        "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
        "STA1,Chatelet Hub,48.8584,2.3470,1,\n"
        "S1,Chatelet Quai 1,48.8584,2.3470,0,STA1\n"
        "S2,Nation Quai 1,48.8483,2.3959,,STA1\n"
        "S3,Melun Regional,48.5276,2.6554,0,STA1\n"
        "ENT1,Chatelet Sortie Rivoli,48.8585,2.3471,2,STA1\n"
        "NODE1,Corridor Node,,,3,STA1\n"  # coords optional for location_type=3
        "BA1,Boarding Area 1,,,4,S1\n"    # coords optional; parent must be location_type=0
    )
    report = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "valid_hier.zip", files))
    assert report.is_valid is True
    hier = report.metrics["stops_hierarchy"]
    assert hier["total_records"] == 7
    assert hier["by_location_type"] == {"0": 3, "1": 1, "2": 1, "3": 1, "4": 1}
    assert hier["records_with_parent_station"] == 6
    assert hier["invalid_parent_station_refs"] == 0
    assert hier["invalid_parent_station_type"] == 0

    # Now introduce invalid parent_station references and invalid target types
    files_bad = _base_gtfs_files()
    files_bad["stops.txt"] = (
        "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
        "STA1,Hub,48.8584,2.3470,1,STA_OTHER\n"  # station with parent + missing parent
        "S1,Quai 1,48.8584,2.3470,0,S2\n"        # parent is location_type=0, not 1
        "S2,Quai 2,48.8483,2.3959,0,\n"
        "S3,Melun,48.5276,2.6554,0,\n"
    )
    bad_report = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "bad_hier.zip", files_bad))
    error_codes = {i.code for i in bad_report.errors}
    assert {
        "BROKEN_PARENT_STATION_FK",
        "STATION_WITH_PARENT_STATION",
        "INVALID_PARENT_STATION_TYPE",
    } <= error_codes


def test_stop_times_non_contiguous_blocks_duplicate_seq_and_unusable_trips(
    tmp_path: Path,
) -> None:
    files = _base_gtfs_files()
    files["trips.txt"] = (
        "route_id,service_id,trip_id\n"
        "R1,SVC1,T1\n"
        "R1,SVC1,T2\n"
        "R1,SVC1,T_EMPTY\n"
    )
    files["stop_times.txt"] = (
        "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
        "T1,08:00:00,08:00:00,S1,1\n"
        "T1,08:05:00,08:05:00,S2,2\n"
        "T1,08:10:00,08:10:00,S3,1\n"   # non-consecutive duplicate stop_sequence within T1
        "T2,09:00:00,09:00:00,S1,1\n"   # single-stop trip (< 2 stops)
        "T1,08:15:00,08:15:00,S1,3\n"   # non-contiguous re-entry of T1!
    )
    report = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "non_contig.zip", files))
    error_codes = {i.code for i in report.errors}
    warning_codes = {i.code for i in report.warnings}

    assert "DUPLICATE_STOP_SEQUENCE" in error_codes
    assert "NON_CONTIGUOUS_TRIP_BLOCK" in warning_codes
    assert "UNUSABLE_TRIP_FEW_STOPS" in warning_codes
    assert "TRIP_WITHOUT_STOP_TIMES" in warning_codes


def test_endpoint_stop_times_distinguish_gtfs_flex_from_non_flex_errors(
    tmp_path: Path,
) -> None:
    # Case 1: GTFS-Flex trip with pickup/drop-off windows and empty arrival/departure -> VALID
    files_flex = _base_gtfs_files()
    files_flex["stop_times.txt"] = (
        "trip_id,arrival_time,departure_time,start_pickup_drop_off_window,end_pickup_drop_off_window,stop_id,stop_sequence\n"
        "T1,,,06:10:00,09:30:00,S1,0\n"
        "T1,,,06:10:00,09:30:00,S2,1\n"
    )
    report_flex = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "flex.zip", files_flex))
    assert report_flex.is_valid is True
    assert report_flex.metrics["stop_time_checks"]["gtfs_flex_window_trips"] == 1
    assert report_flex.metrics["stop_time_checks"]["missing_endpoint_stop_times"] == 0
    assert any(i.code == "GTFS_FLEX_WINDOW_TRIPS_DETECTED" for i in report_flex.issues)

    # Case 2: Non-Flex trip missing endpoint arrival/departure times -> ERROR
    files_bad = _base_gtfs_files()
    files_bad["stop_times.txt"] = (
        "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
        "T1,,,S1,0\n"
        "T1,08:10:00,08:10:00,S2,1\n"
    )
    report_bad = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "bad_endpoint.zip", files_bad))
    assert report_bad.is_valid is False
    assert any(i.code == "MISSING_ENDPOINT_STOP_TIME" for i in report_bad.errors)


def test_calendar_operating_dates_reconciliation_and_zero_day_service_warning(
    tmp_path: Path,
) -> None:
    files = _base_gtfs_files()
    # SVC1 runs only Mondays from 2026-12-01 (Tue) to 2026-12-07 (Mon) -> active 2026-12-07,
    # removed on 2026-12-07 (exception_type=2), added on 2026-12-10 (exception_type=1).
    # SVC_DEAD has all weekday flags = 0 and no additions -> 0 active operating days (warning).
    files["calendar.txt"] = (
        "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
        "SVC1,1,0,0,0,0,0,0,20261201,20261207\n"
        "SVC_DEAD,0,0,0,0,0,0,0,20261201,20261207\n"
    )
    files["calendar_dates.txt"] = (
        "service_id,date,exception_type\n"
        "SVC1,20261207,2\n"
        "SVC1,20261210,1\n"
    )
    files["trips.txt"] = (
        "route_id,service_id,trip_id\n"
        "R1,SVC1,T1\n"
        "R1,SVC_DEAD,T2\n"
    )
    files["stop_times.txt"] = (
        "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
        "T1,08:00:00,08:00:00,S1,1\n"
        "T1,08:10:00,08:10:00,S2,2\n"
        "T2,09:00:00,09:00:00,S1,1\n"
        "T2,09:10:00,09:10:00,S2,2\n"
    )
    report = validate_gtfs_archive(_write_gtfs_zip(tmp_path / "cal_reconcile.zip", files))
    assert report.is_valid is True
    cov = report.metrics["service_date_coverage"]
    assert cov["calendar_start_date_min"] == "2026-12-01"
    assert cov["calendar_end_date_max"] == "2026-12-07"
    assert cov["actual_operating_start_date"] == "2026-12-10"
    assert cov["actual_operating_end_date"] == "2026-12-10"
    assert cov["services_with_zero_active_days"] == 1
    assert any(i.code == "SERVICE_WITH_NO_ACTIVE_DAYS" for i in report.warnings)
