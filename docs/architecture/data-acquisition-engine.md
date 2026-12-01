# Data Acquisition Engine — Architecture & Technical Foundation (Phase 1.1)

## 1. Purpose

The GeoMobility Intelligence Data Acquisition Engine is a modular, reproducible Python pipeline responsible for acquiring, validating, documenting, and preparing authoritative geospatial datasets for **Paris and Petite Couronne** (departments `75`, `92`, `93`, `94` — Île-de-France, France).

It is intentionally separated from the FastAPI web service (`backend/`) so heavy geospatial processing, ingestion retries, and data-quality gates remain isolated from online API request handling without prematurely introducing distributed task queues (Celery/Redis).

## 2. Module Architecture

```text
processing/
├── config/
│   └── study_area.yaml      # Declarative territorial scope, CRS conventions, HTTP defaults
├── common/
│   ├── config.py            # Typed YAML + env-override configuration loader
│   ├── exceptions.py        # Domain-specific exception hierarchy
│   ├── logging.py           # Idempotent structured logger factory
│   ├── checksum.py          # Chunked streaming SHA-256 / SHA-512 / MD5 utilities
│   ├── metadata.py          # Canonical governance manifest (Pydantic v2) + JSON I/O
│   └── http.py              # Atomic streaming HTTP downloader with retry/backoff
├── validation/
│   ├── models.py            # ValidationSeverity, ValidationIssue, ValidationReport
│   ├── files.py             # Reusable file and ZIP archive integrity validators
│   └── gtfs.py              # Streaming structural & semantic GTFS validator
├── ingestion/
│   ├── base.py              # Lightweight BaseSourceIngestor & AcquisitionResult contract
│   ├── gtfs/                # Phase 1.2 — IDFM GTFS (discovery, extractor, report, ingestor, CLI)
│   ├── osm/                 # Phase 1.3 — OpenStreetMap via OSMnx
│   ├── insee/               # Phase 1.4 — INSEE 2023 IRIS demographics
│   └── ign/                 # Phase 1.5 — IGN administrative & IRIS geometries
└── transformation/          # Post-validation cleaning, CRS alignment, staging
```

## 3. Data Lifecycle & Storage Tiers

Local datasets follow an immutable three-tier storage layout plus provenance manifests under `data/`:

1. **`data/raw/<source>/` (Immutable Bronze Tier):** Stores downloaded archives and extracts verbatim. `download_file()` refuses to overwrite existing raw files by default (`overwrite=False`) and writes through a `.part` temporary file followed by atomic `os.replace()`.
2. **`data/interim/` (Working Tier):** Holds unpacked archives, filtered subsets, and intermediate reprojections.
3. **`data/processed/` (Validated Silver/Gold Tier):** Holds schema-checked, vintage-aligned datasets ready for PostGIS ingestion.
4. **`data/metadata/` (Governance Tier):** Stores structured JSON manifests (`DatasetMetadata`) recording source URL, acquisition timestamp, file size, SHA-256 checksum, geographic vintage, CRS, license status, validation status, and append-only processing history.

## 4. Core Engineering & Governance Decisions

| Concern | Decision | Rationale |
| --- | --- | --- |
| **Memory efficiency** | Chunked streaming I/O (`64 KB`) for HTTP downloads and checksums | Multi-hundred-MB GTFS/IGN archives never require loading full files into RAM. |
| **Crash safety** | Write to `<file>.part` → atomic `os.replace()` | Prevents partial/corrupt files from ever appearing in `data/raw/`. |
| **Retry discipline** | Exponential backoff only on timeouts, transport errors, and HTTP `429/5xx`; fail fast on permanent `4xx` | Avoids hammering upstream open-data portals on broken URLs (`404`) while handling transient throttling/outages gracefully. |
| **License integrity** | `LicenseInfo.status` defaults to `requires_verification`; `verified` requires an explicit license name | Prevents fabricated licensing claims in provenance manifests. |
| **Territorial fidelity** | `allow_bbox_fallback: false` in `study_area.yaml` | Ensures OSM/spatial extractions use authoritative territorial boundaries instead of silently falling back to a rectangle. |
| **Geographic vintage safety** | `geographic_vintage` field + `assert_matching_vintage()` raising `VintageMismatchError` | Protects against silently joining INSEE 2023 statistical records (referencing geography on `2025-01-01`) with an incompatible IGN geometry release. |
| **CRS conventions** | `EPSG:2154` (RGF93 / Lambert-93) for metric spatial analysis; `EPSG:4326` for storage/web interop | Avoids metric distortion from computing distances/buffers in degrees. |
| **Dependency separation** | Separate `processing/requirements.txt` from `backend/requirements.txt` | Keeps the FastAPI API container lean while allowing Phase 1.2+ geospatial libraries (`geopandas`, `osmnx`, `pyogrio`) to evolve independently. |

## 5. Phase 1 Delivery Roadmap

- **Phase 1.1 (Completed):** Architecture, study-area config, logging, checksums, atomic HTTP client, governance metadata model, file/ZIP validators, and unit tests.
- **Phase 1.2 (Completed):** Official Île-de-France Mobilités static GTFS discovery (`data.gouv.fr` + `transport.data.gouv.fr`), immutable ZIP acquisition, safe extraction into `data/interim/gtfs/`, streaming structural & semantic validation across 12.4M+ `stop_times`, provenance metadata + Markdown validation report generation, and synthetic unit tests.
- **Phase 1.3 (Next):** OpenStreetMap street/cycling networks and essential facilities via OSMnx (boundary-clipped, Overpass-polite caching).
- **Phase 1.4:** INSEE 2023 infracommunal (IRIS) population & demographic dataset inspection and acquisition.
- **Phase 1.5:** IGN administrative & IRIS reference geometries verified against the `2025-01-01` geographic vintage.
