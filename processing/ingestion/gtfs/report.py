"""Human-readable Markdown validation report generator for GTFS feeds."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from processing.common.metadata import DatasetMetadata
from processing.validation.models import ValidationReport, ValidationSeverity


def render_gtfs_validation_report(
    report: ValidationReport,
    metadata: DatasetMetadata,
    *,
    extracted_dir: Path | None = None,
) -> str:
    """Render a structured Markdown validation report for a GTFS acquisition run."""
    metrics = report.metrics
    files_detected: list[str] = metrics.get("files_detected", [])
    req_status: dict[str, bool] = metrics.get("required_files_status", {})
    opt_status: dict[str, bool] = metrics.get("optional_files_status", {})
    cal_status: dict[str, bool] = metrics.get("calendar_files_status", {})
    cal_mode: str = metrics.get("calendar_mode", "unknown")
    record_counts: dict[str, int] = metrics.get("record_counts", {})
    service_cov: dict[str, Any] = metrics.get("service_date_coverage", {})
    stops_hier: dict[str, Any] = metrics.get("stops_hierarchy", {})
    geo_stats: dict[str, Any] = metrics.get("geographic_stats", {})
    fk_checks: dict[str, int] = metrics.get("foreign_key_checks", {})
    st_checks: dict[str, int] = metrics.get("stop_time_checks", {})

    errors = [i for i in report.issues if i.severity == ValidationSeverity.ERROR]
    warnings = [i for i in report.issues if i.severity == ValidationSeverity.WARNING]
    infos = [i for i in report.issues if i.severity == ValidationSeverity.INFO]

    by_lt = stops_hier.get("by_location_type") or {}
    bounds_by_lt = geo_stats.get("bounds_by_location_type") or {}
    missing_by_lt = stops_hier.get("missing_coordinates_by_location_type") or {}

    lines: list[str] = [
        f"# GTFS Validation Report — {metadata.dataset_name}",
        "",
        "> **Scope Disclaimer:** This report reflects the GeoMobility Intelligence custom streaming structural and semantic validator. It verifies archive integrity, headers, key uniqueness, foreign-key references, `stops.txt` hierarchy, `stop_times.txt` ordering/GTFS-Flex windows, and active calendar dates, and does **not** by itself constitute complete GTFS specification certification.",
        "",
        "## 1. Archive & Provenance Status",
        "",
        f"- **Custom Validator Result:** `{report.status.value.upper()}` (`is_valid={report.is_valid}`)",
        f"- **Validated At (UTC):** `{report.validated_at.isoformat()}`",
        f"- **Dataset Version:** `{metadata.dataset_version}`",
        f"- **Source Organization:** {metadata.source_organization}",
        f"- **Official Dataset URL:** {metadata.official_source_url}",
        f"- **Download URL:** {metadata.download_url or 'N/A'}",
        f"- **Final Resolved URL:** {metadata.final_url or 'N/A'}",
        f"- **Raw Archive Path:** `{metadata.file_path}`",
        f"- **Archive Size:** `{metadata.file_size_bytes:,}` bytes ({metadata.file_size_bytes / (1024 * 1024):.2f} MiB)",
        f"- **SHA-256:** `{metadata.checksum}`",
        f"- **Extracted Directory:** `{extracted_dir.as_posix() if extracted_dir else 'Not extracted'}`",
        f"- **License:** {metadata.license.name or 'Unspecified'} (`{metadata.license.status.value}`)",
        "",
        "## 2. Files Detected",
        "",
        f"Total files detected in archive: **{len(files_detected)}**",
        "",
        ", ".join(f"`{f}`" for f in files_detected) if files_detected else "_None_",
        "",
        "## 3. Required & Conditional Files Status",
        "",
        "| File | Requirement | Present | Record Count |",
        "| --- | --- | --- | ---: |",
    ]

    for fname, present in req_status.items():
        count = record_counts.get(fname, 0)
        lines.append(f"| `{fname}` | Required | {'Yes' if present else '**NO**'} | {count:,} |")

    for fname, present in cal_status.items():
        count = record_counts.get(fname, 0)
        lines.append(
            f"| `{fname}` | Conditional Calendar (`{cal_mode}`) | {'Yes' if present else 'No'} | {count:,} |"
        )

    lines.extend(
        [
            "",
            "## 4. Optional Files Status",
            "",
            "| File | Present | Record Count |",
            "| --- | --- | ---: |",
        ]
    )
    for fname, present in opt_status.items():
        count = record_counts.get(fname, 0)
        lines.append(f"| `{fname}` | {'Yes' if present else 'No'} | {count:,} |")

    extra_files = [
        f
        for f in files_detected
        if f not in req_status and f not in cal_status and f not in opt_status
    ]
    if extra_files:
        lines.extend(
            [
                "",
                "### Additional Non-Standard / Extended Files",
                "",
                "| File | Record Count |",
                "| --- | ---: |",
            ]
        )
        for fname in extra_files:
            lines.append(f"| `{fname}` | {record_counts.get(fname, 0):,} |")

    lines.extend(
        [
            "",
            "## 5. `stops.txt` Semantics, Hierarchy & Geographic Statistics (WGS84 / EPSG:4326)",
            "",
            "> **Note:** Not every record in `stops.txt` represents a passenger boarding point. GTFS stores platforms/stop points (`location_type=0`), parent stations (`location_type=1`), entrances/exits (`location_type=2`), generic nodes (`location_type=3`), and boarding areas (`location_type=4`) in the same table.",
            "",
            f"- **Total `stops.txt` Records:** `{stops_hier.get('total_records', record_counts.get('stops.txt', 0)):,}`",
            f"- **Passenger Stop Points (`location_type=0` / empty):** `{by_lt.get('0', 0):,}`",
            f"- **Stations / Stop Areas (`location_type=1`):** `{by_lt.get('1', 0):,}`",
            f"- **Entrances / Exits (`location_type=2`):** `{by_lt.get('2', 0):,}`",
            f"- **Generic Nodes (`location_type=3`):** `{by_lt.get('3', 0):,}`",
            f"- **Boarding Areas (`location_type=4`):** `{by_lt.get('4', 0):,}`",
            f"- **Records with `parent_station`:** `{stops_hier.get('records_with_parent_station', 0):,}`",
            f"- **Broken `parent_station` References:** `{stops_hier.get('invalid_parent_station_refs', 0):,}`",
            f"- **Invalid `parent_station` Target Type:** `{stops_hier.get('invalid_parent_station_type', 0):,}`",
            f"- **Stations Declaring a `parent_station`:** `{stops_hier.get('station_with_parent_station', 0):,}`",
            "",
            "### Coordinate Distribution by `location_type`",
            "",
            "| `location_type` | Valid Coords | Missing Coords | Min Lat | Max Lat | Min Lon | Max Lon |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )

    for lt_key in ("0", "1", "2", "3", "4"):
        lt_b = bounds_by_lt.get(lt_key)
        miss = missing_by_lt.get(lt_key, 0)
        if lt_b:
            lines.append(
                f"| `{lt_key}` | {lt_b['count']:,} | {miss:,} | {lt_b['min_lat']:.6f} | {lt_b['max_lat']:.6f} | {lt_b['min_lon']:.6f} | {lt_b['max_lon']:.6f} |"
            )
        elif by_lt.get(lt_key, 0) > 0 or miss > 0:
            lines.append(f"| `{lt_key}` | 0 | {miss:,} | — | — | — | — |")

    lines.extend(
        [
            "",
            f"- **Overall Valid Coordinate Records:** `{geo_stats.get('valid_coordinate_stops', 0):,}`",
            f"- **Invalid / Missing Required Coordinate Records:** `{geo_stats.get('invalid_coordinate_stops', 0):,}`",
            f"- **Null-Island `(0, 0)` Records:** `{geo_stats.get('null_island_stops', 0):,}`",
        ]
    )
    if geo_stats.get("study_area_name") and geo_stats.get("in_study_area_reference_bounds") is not None:
        lines.extend(
            [
                f"- **Within `{geo_stats['study_area_name']}` Reference Envelope (Informational):** `{geo_stats['in_study_area_reference_bounds']:,}`",
                f"- **Outside `{geo_stats['study_area_name']}` Reference Envelope (Regional / Grande Couronne):** `{geo_stats['outside_study_area_reference_bounds']:,}`",
            ]
        )

    lines.extend(
        [
            "",
            "## 6. Calendar & Operating Date Reconciliation",
            "",
            f"- **Catalog Publication Date (`data.gouv.fr`):** `{metadata.publication_date.isoformat() if metadata.publication_date else 'N/A'}`",
            f"- **`calendar.txt` Declared Range:** `{service_cov.get('calendar_start_date_min') or 'N/A'}` to `{service_cov.get('calendar_end_date_max') or 'N/A'}`",
            f"- **`calendar_dates.txt` Additions (`exception_type=1`):** `{service_cov.get('calendar_dates_added_count', 0):,}` (`{service_cov.get('calendar_dates_added_min') or 'N/A'}` to `{service_cov.get('calendar_dates_added_max') or 'N/A'}`)",
            f"- **`calendar_dates.txt` Removals (`exception_type=2`):** `{service_cov.get('calendar_dates_removed_count', 0):,}` (`{service_cov.get('calendar_dates_removed_min') or 'N/A'}` to `{service_cov.get('calendar_dates_removed_max') or 'N/A'}`)",
            f"- **Actual Active Operating Date Range (across `{service_cov.get('used_service_ids_count', 0):,}` used services):** `{service_cov.get('actual_operating_start_date') or 'N/A'}` to `{service_cov.get('actual_operating_end_date') or 'N/A'}`",
            f"- **Used Services with Zero Active Operating Days:** `{service_cov.get('services_with_zero_active_days', 0):,}`",
            "",
            "## 7. Referential Integrity, `stop_times.txt` Ordering & Timing Statistics",
            "",
            f"- `stops.parent_station` broken references: `{fk_checks.get('stops_broken_parent_station_fk', 0):,}`",
            f"- `trips.route_id` broken references: `{fk_checks.get('trips_broken_route_fk', 0):,}`",
            f"- `trips.service_id` broken references: `{fk_checks.get('trips_broken_service_fk', 0):,}`",
            f"- `stop_times.trip_id` broken references: `{fk_checks.get('stop_times_broken_trip_fk', 0):,}`",
            f"- `stop_times.stop_id` broken references: `{fk_checks.get('stop_times_broken_stop_fk', 0):,}`",
            f"- `transfers` broken stop references: `{fk_checks.get('transfers_broken_stop_fk', 0):,}`",
            f"- Non-contiguous `trip_id` block re-entries: `{st_checks.get('non_contiguous_trip_blocks', 0):,}`",
            f"- Invalid / negative `stop_sequence` values: `{st_checks.get('invalid_stop_sequences', 0):,}`",
            f"- Duplicate `stop_sequence` values within trip blocks: `{st_checks.get('duplicate_stop_sequences', 0):,}`",
            f"- Out-of-order `stop_sequence` rows within trip blocks: `{st_checks.get('non_monotonic_stop_sequences', 0):,}`",
            f"- Non-Flex trips missing first/last arrival or departure time: `{st_checks.get('missing_endpoint_stop_times', 0):,}`",
            f"- GTFS-Flex window trips (`start/end_pickup_drop_off_window`): `{st_checks.get('gtfs_flex_window_trips', 0):,}` trips (`{st_checks.get('gtfs_flex_window_rows', 0):,}` rows)",
            f"- Trips with `< 2` stop_times: `{st_checks.get('trips_with_lt_2_stop_times', 0):,}`",
            f"- Trips in `trips.txt` with `0` stop_times: `{st_checks.get('trips_without_stop_times', 0):,}`",
            f"- Post-midnight GTFS times (`>= 24:00:00`, valid per spec): `{st_checks.get('post_midnight_times', 0):,}`",
            f"- Invalid arrival/departure times: `{st_checks.get('invalid_arrival_times', 0) + st_checks.get('invalid_departure_times', 0):,}`",
            f"- Negative dwell times (`departure < arrival`): `{st_checks.get('negative_dwell_times', 0):,}`",
            f"- Consecutive zero-duration segments (`arrival == prev_departure`, informational): `{st_checks.get('null_duration_segments', 0):,}`",
            "",
            f"## 8. Validation Errors ({len(errors)})",
            "",
        ]
    )
    if errors:
        for issue in errors:
            lines.append(f"- **[{issue.code}]** {issue.message}")
    else:
        lines.append("_No blocking validation errors detected by custom validator._")

    lines.extend(["", f"## 9. Validation Warnings ({len(warnings)})", ""])
    if warnings:
        for issue in warnings:
            lines.append(f"- **[{issue.code}]** {issue.message}")
    else:
        lines.append("_No warnings detected._")

    if infos:
        lines.extend(["", f"## 10. Informational Notes ({len(infos)})", ""])
        for issue in infos:
            lines.append(f"- **[{issue.code}]** {issue.message}")

    lines.append("")
    return "\n".join(lines)


def save_gtfs_validation_report(
    report: ValidationReport,
    metadata: DatasetMetadata,
    output_path: Path,
    *,
    extracted_dir: Path | None = None,
) -> Path:
    """Write the rendered Markdown GTFS validation report to disk."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = render_gtfs_validation_report(
        report, metadata, extracted_dir=extracted_dir
    )
    target.write_text(content, encoding="utf-8")
    return target
