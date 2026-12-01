"""Human-readable Markdown validation report generator for IGN Admin Express layers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from processing.common.metadata import DatasetMetadata
from processing.validation.models import ValidationReport, ValidationSeverity
from processing.validation.spatial import PETITE_COURONNE_REFERENCE_AREAS_KM2


def render_ign_validation_report(
    report: ValidationReport,
    metadata: DatasetMetadata,
    *,
    derived_outputs: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Render a structured Markdown validation report for IGN Admin Express acquisition."""
    metrics = report.metrics
    admin_m: dict[str, Any] = metrics.get("admin_boundaries") or {}
    union_m: dict[str, Any] = metrics.get("union_coherence") or {}
    wfs_m: dict[str, Any] = metrics.get("wfs_discovery") or {}

    errors = [i for i in report.issues if i.severity == ValidationSeverity.ERROR]
    warnings = [i for i in report.issues if i.severity == ValidationSeverity.WARNING]
    infos = [i for i in report.issues if i.severity == ValidationSeverity.INFO]

    lines: list[str] = [
        f"# IGN Admin Express Validation Report — {metadata.dataset_name}",
        "",
        "## 1. Provenance & Raw Archive Status",
        "",
        f"- **Final Validation Result:** `{report.status.value.upper()}` (`is_valid={report.is_valid}`)",
        f"- **Validated At (UTC):** `{report.validated_at.isoformat()}`",
        f"- **Source Organization:** {metadata.source_organization}",
        f"- **Official Portal URL:** {metadata.official_source_url}",
        f"- **WFS Service URL:** {wfs_m.get('service_url', 'https://data.geopf.fr/wfs/ows')}",
        f"- **WFS Layer:** `{wfs_m.get('layer_name', 'ADMINEXPRESS-COG.2026:departement')}`",
        f"- **Filtering Strategy:** `{wfs_m.get('filter_strategy', 'N/A')}`",
        f"- **Geographic Vintage:** `{metadata.geographic_vintage}`",
        f"- **Raw File Path:** `{metadata.file_path}`",
        f"- **Raw File Format / CRS:** `{metadata.file_format}` / `{metadata.crs}`",
        f"- **Raw File Size:** `{metadata.file_size_bytes:,}` bytes",
        f"- **Raw SHA-256:** `{metadata.checksum}`",
        f"- **License:** {metadata.license.name} (`{metadata.license.status.value}`)",
        f"- **Attribution:** {metadata.license.attribution}",
        "",
        "## 2. Department Coverage & Metric Areas (`EPSG:2154`)",
        "",
        f"- **Code Attribute:** `{admin_m.get('code_column', 'code_insee')}`",
        f"- **Expected Codes:** `{admin_m.get('expected_codes', [])}`",
        f"- **Observed Codes:** `{admin_m.get('observed_codes', [])}`",
        f"- **Missing Codes:** `{admin_m.get('missing_codes', [])}`",
        f"- **Duplicate Codes:** `{admin_m.get('duplicate_codes', [])}`",
        f"- **Geometry Types:** `{metrics.get('geometry_types', {})}`",
        f"- **Null / Empty / Invalid Geometries:** `{metrics.get('null_geometry_count', 0)}` / `{metrics.get('empty_geometry_count', 0)}` / `{metrics.get('invalid_geometry_count', 0)}`",
        "",
        "| Code INSEE | Surface mesurée (`EPSG:2154`, km²) | Surface de référence (km²) | Écart (%) |",
        "| --- | ---: | ---: | ---: |",
    ]

    areas_by_code: dict[str, float] = admin_m.get("areas_km2_by_code") or {}
    for code, area_km2 in sorted(areas_by_code.items()):
        ref_km2 = PETITE_COURONNE_REFERENCE_AREAS_KM2.get(code)
        if ref_km2:
            delta_pct = ((area_km2 - ref_km2) / ref_km2) * 100.0
            lines.append(f"| `{code}` | {area_km2:.4f} | {ref_km2:.1f} | {delta_pct:+.2f}% |")
        else:
            lines.append(f"| `{code}` | {area_km2:.4f} | — | — |")

    if admin_m.get("total_area_km2") is not None:
        lines.append(
            f"| **Total** | **{admin_m['total_area_km2']:.4f}** | **762.2** | — |"
        )

    lines.extend(
        [
            "",
            "## 3. Topological Union Coherence (`departments` vs. `study_area_union`)",
            "",
            f"- **Sum of Department Areas (`EPSG:2154`):** `{union_m.get('sum_departments_area_km2', 'N/A')}` km²",
            f"- **Union Polygon Area (`EPSG:2154`):** `{union_m.get('union_area_km2', 'N/A')}` km²",
            f"- **Absolute Area Difference:** `{union_m.get('area_diff_km2', 'N/A')}` km²",
            f"- **Symmetric Difference Area:** `{union_m.get('symmetric_diff_m2', 'N/A')}` m²",
        ]
    )

    if derived_outputs:
        lines.extend(
            [
                "",
                "## 4. Derived GeoPackage Artifacts",
                "",
                "| File | CRS | Layers | Size (bytes) | SHA-256 |",
                "| --- | --- | --- | ---: | --- |",
            ]
        )
        for label, info in derived_outputs.items():
            lines.append(
                f"| `{info.get('path', label)}` | `{info.get('crs')}` | `{', '.join(info.get('layers', []))}` | {info.get('size_bytes', 0):,} | `{info.get('sha256')}` |"
            )

    lines.extend(["", f"## 5. Validation Errors ({len(errors)})", ""])
    if errors:
        for issue in errors:
            lines.append(f"- **[{issue.code}]** {issue.message}")
    else:
        lines.append("_No blocking validation errors detected._")

    lines.extend(["", f"## 6. Validation Warnings ({len(warnings)})", ""])
    if warnings:
        for issue in warnings:
            lines.append(f"- **[{issue.code}]** {issue.message}")
    else:
        lines.append("_No warnings detected._")

    if infos:
        lines.extend(["", f"## 7. Informational Notes ({len(infos)})", ""])
        for issue in infos:
            lines.append(f"- **[{issue.code}]** {issue.message}")

    lines.append("")
    return "\n".join(lines)


def save_ign_validation_report(
    report: ValidationReport,
    metadata: DatasetMetadata,
    output_path: Path,
    *,
    derived_outputs: dict[str, dict[str, Any]] | None = None,
) -> Path:
    """Write the rendered IGN Markdown validation report to disk."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render_ign_validation_report(
            report, metadata, derived_outputs=derived_outputs
        ),
        encoding="utf-8",
    )
    return target
