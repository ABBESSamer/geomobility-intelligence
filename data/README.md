# Local Data Directory

This directory stores local geospatial datasets used by the GeoMobility Intelligence processing pipeline.

## Data Tiers

- `raw/`: **Immutable** source files exactly as downloaded from official providers (`gtfs/`, `osm/`, `insee/`, `ign/`). Never edit files in `raw/` in place.
- `interim/`: Unpacked, filtered, reprojected, or intermediate working datasets.
- `processed/`: Validated, vintage-aligned, analysis-ready outputs prepared for PostGIS loading or downstream modeling.
- `metadata/`: Structured JSON provenance and governance manifests generated for every acquired dataset.

## Git Policy

Large local datasets under `raw/`, `interim/`, `processed/`, and generated manifests under `metadata/` are excluded from Git via the root `.gitignore` file. Only directory placeholders (`.gitkeep`) and documentation are version-controlled.
