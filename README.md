# GeoMobility Intelligence

A Geospatial Urban Mobility and Accessibility Intelligence Platform focused on **Paris and Île-de-France, France**.

## Overview

GeoMobility Intelligence is a full-stack geospatial application designed to analyze public transport accessibility, urban mobility networks, and territorial inequalities. The platform combines spatial databases, network analysis, geospatial APIs, and interactive cartography.

## Main Features (Planned Roadmap)

- Public transport network exploration
- Pedestrian accessibility analysis
- Isochrone generation
- Essential services accessibility
- Spatial equity assessment
- Multimodal route planning
- Geospatial analytics dashboard

## Technology Stack & Verified Local Versions

### Database & Geospatial Infrastructure
- **Docker Engine:** 28.3.0 / **Docker Compose:** v2.38.1
- **PostgreSQL:** 16.4 (container image `postgis/postgis:16-3.4`)
- **PostGIS:** 3.4.3 (`GEOS 3.9.0`, `PROJ 7.2.1`)
- Planned Phase 1+ data/routing stack: OpenStreetMap, GTFS, OpenTripPlanner, GeoPandas, OSMnx

### Backend
- **Python:** 3.12.10 (virtual environment in `backend/.venv`)
- **FastAPI:** 0.165.0
- **Uvicorn (`uvicorn[standard]`):** 0.55.0
- **SQLAlchemy:** 2.1.9
- **psycopg (`psycopg[binary]`):** 3.3.9
- **Pydantic Settings:** 2.16.3

### Frontend
- **Node.js:** v26.13.1 / **npm:** 11.20.0
- **React:** 19.3.x
- **TypeScript:** ~7.0.2
- **Vite:** 8.4.0
- **MapLibre GL JS:** ^6.20.0
- **Lucide React:** ^1.84.0
- **Recharts:** ^3.11.3

## Project Structure

```text
geomobility-intelligence/
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── config.py        # Pydantic Settings loader (reads root .env)
│   │   ├── database.py      # SQLAlchemy engine & PostGIS health check
│   │   └── main.py          # FastAPI application and health endpoints
│   ├── Dockerfile
│   └── requirements.txt
├── database/
│   ├── init/
│   │   └── 01-extensions.sql
│   ├── migrations/
│   └── seeds/
├── data/
│   ├── raw/                 # Immutable source downloads (excluded from Git)
│   ├── interim/             # Working intermediates (excluded from Git)
│   ├── processed/           # Validated analysis-ready outputs (excluded from Git)
│   └── metadata/            # Dataset provenance JSON manifests
├── docs/
│   ├── architecture/
│   │   └── data-acquisition-engine.md
│   ├── data-sources/
│   ├── data-dictionary/
│   └── methodology/
├── frontend/                # Vite + React + TypeScript application
├── processing/
│   ├── common/              # Config, logging, checksums, metadata, atomic HTTP client
│   ├── config/              # Declarative study-area configuration (YAML)
│   ├── ingestion/           # Source-specific ingestors (gtfs, osm, insee, ign)
│   ├── transformation/      # Post-validation standardization pipelines
│   ├── validation/          # Reusable file & archive validation utilities
│   └── requirements.txt
├── scripts/
├── tests/
│   ├── backend/
│   └── processing/
├── pyproject.toml           # Pytest configuration
├── .env.example             # Safe environment template
├── .gitignore
├── docker-compose.yml       # PostgreSQL 16 + PostGIS 3.4 service
└── README.md
```

## Local Development Setup

### 1. Environment Variables

If `.env` does not exist yet, create it from `.env.example` and set a strong alphanumeric local password for `POSTGRES_PASSWORD`:

```powershell
Copy-Item .env.example .env
```

> **Security:** Never commit `.env`, passwords, or API keys. `.env` is excluded by `.gitignore`.

### 2. Start the Spatial Database (PostgreSQL 16 + PostGIS 3.4)

Ensure Docker Desktop is running. The Docker container exposes PostgreSQL on host port **`5433`** mapped to internal container port **`5432`** (`5433:5432`, configured via `POSTGRES_PORT=5433` in `.env`) so it coexists safely alongside any native Windows PostgreSQL service running on port `5432`:

```powershell
docker compose up -d
```

Verify the container status, port mapping (`0.0.0.0:5433->5432/tcp`), and health check:

```powershell
docker ps --filter "name=geomobility-db"
```

Verify PostgreSQL and PostGIS inside the container:

```powershell
docker exec geomobility-db psql -U geoapp -d geomobility -c "SELECT version();" -c "SELECT PostGIS_Full_Version();"
```

> **Safety Note:** To stop the database without losing data, run `docker compose stop` or `docker compose down` (never use `-v` unless you intentionally want to wipe the `geomobility_data` volume).

### 3. Start the FastAPI Backend

Create the Python 3.12 virtual environment and install dependencies (first time only):

```powershell
py -3.12 -m venv backend\.venv
.\backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

Run the FastAPI development server from the `backend` directory:

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Interactive OpenAPI docs will be available at `http://127.0.0.1:8000/docs`.

### 4. Start the React Frontend

Install dependencies (first time only):

```powershell
cd frontend
npm install
```

Start the Vite development server:

```powershell
npm run dev
```

Create a production build:

```powershell
npm run build
```

## Service Verification Checklist

| Service | Verification Command / URL | Expected Result |
| --- | --- | --- |
| Database container | `docker ps --filter "name=geomobility-db"` | `Up ... (healthy)` |
| PostGIS extension | `docker exec geomobility-db psql -U geoapp -d geomobility -c "SELECT PostGIS_Full_Version();"` | Returns `POSTGIS="3.4.3 ..."` |
| Backend root | `GET http://127.0.0.1:8000/` | HTTP `200`, JSON service metadata |
| Backend liveness | `GET http://127.0.0.1:8000/api/v1/health` | HTTP `200`, `{"status": "ok", ...}` |
| Backend DB health | `GET http://127.0.0.1:8000/api/v1/health/database` | HTTP `200`, `database: "connected"`, `postgis_enabled: true` |
| Frontend dev server | `http://localhost:5173/` | HTTP `200`, Vite React app loads |

## Remaining Manual Configuration

- **Database Port (`5433:5432`):** Local tools (such as pgAdmin, DBeaver, `psql`, or the local FastAPI backend) should connect to `localhost:5433` (database `geomobility`, user `geoapp`). Inside the Docker network, PostgreSQL continues to listen on standard port `5432`. Your native Windows `postgresql-x64-15` service on port `5432` remains untouched.
- **Git & GitHub:** Initialize the local Git repository and configure your GitHub remote manually when ready. Confirm `.env` is ignored before making your first commit.

## Data Acquisition Engine (Phase 1)

### Acquiring Official IDFM Static GTFS (Phase 1.2)

> **Note:** Static GTFS represents the **scheduled (theoretical) public transport offer** across Île-de-France, not real-time vehicle positions or delays. See [`docs/data-sources/idfm-gtfs.md`](docs/data-sources/idfm-gtfs.md) and [`docs/data-dictionary/gtfs.md`](docs/data-dictionary/gtfs.md) for license, attribution, and schema details.

Download, extract, validate, and generate provenance metadata & validation report for the official Île-de-France Mobilités static GTFS feed:

```powershell
.\backend\.venv\Scripts\python.exe -m processing.ingestion.gtfs
```

Re-validate an existing immutable archive in `data/raw/gtfs/` without re-downloading:

```powershell
.\backend\.venv\Scripts\python.exe -m processing.ingestion.gtfs --local-archive data\raw\gtfs\idfm_gtfs_20261201.zip
```

### Running Processing Tests

Install processing dependencies (if not already installed in `backend/.venv`) and run the unit test suite from the project root:

```powershell
.\backend\.venv\Scripts\python.exe -m pip install -r processing\requirements.txt
.\backend\.venv\Scripts\python.exe -m pytest tests/processing -v
```

## Project Status

**Phase 1.2** — Official Île-de-France Mobilités static GTFS acquisition, streaming structural/semantic validation, provenance metadata, Markdown validation reporting, and synthetic unit tests completed. Next: **Phase 1.3 (OpenStreetMap acquisition via OSMnx)**.

## License

MIT License.
