# Île-de-France Mobilités (IDFM) — Official Static GTFS

## 1. Source Identification

- **Dataset Title:** Réseau urbain et interurbain d'Île-de-France Mobilités (IDFM)
- **Source Organization / Publisher:** Île-de-France Mobilités (`organization_id: 568e5e9488ee38033aaf0bf4`)
- **Official Catalog Page (`transport.data.gouv.fr`):** https://transport.data.gouv.fr/datasets/reseau-urbain-et-interurbain-dile-de-france-mobilites
- **Official `data.gouv.fr` Dataset ID:** `6449c52caeceb71273a42dd3`
- **Dataset API Endpoints:**
  - `https://www.data.gouv.fr/api/1/datasets/6449c52caeceb71273a42dd3/`
  - `https://transport.data.gouv.fr/api/datasets/6449c52caeceb71273a42dd3`
- **Selected Static GTFS Resource:**
  - **Title:** `Horaires au format GTFS`
  - **Resource ID (`data.gouv.fr`):** `413988ed-d340-467b-8be2-7b999fcd207a` (`transport.data.gouv.fr` ID `80921`)
  - **Type / Format:** `main` / `GTFS` (`application/zip`) — explicitly verified as static GTFS (excluding SIRI-Lite real-time APIs and NeTEx)
  - **Stable Download URL:** `https://www.data.gouv.fr/api/1/datasets/r/413988ed-d340-467b-8be2-7b999fcd207a`
  - **Resolved Upstream URL:** `https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip`
  - **Official IDFM GTFS PDF Documentation:** `https://eu.ftp.opendatasoft.com/stif/GTFS/opendata_gtfs.pdf`

## 2. Verified License and Attribution — Licence Mobilités

> **Important Governance Notice:** **Licence Mobilités** is a dedicated mobility-sector data license, **not** an unrestricted generic open-data license (such as Etalab Licence Ouverte v2.0). The summary below reflects the official Fabrique des Mobilités documentation and does not constitute legal advice; consult the full license text and IDFM's prescriptions before public or commercial redistribution.

- **Verified License:** **Licence Mobilités** (`mobility-licence` on `transport.data.gouv.fr`; mapped to `other-open` on `data.gouv.fr`)
- **Official Documentation:** https://wiki.lafabriquedesmobilites.fr/wiki/Licence_Mobilités
- **IDFM Usage Prescriptions (Chartes et prescriptions):** https://prim.iledefrance-mobilites.fr/fr/chartes-et-prescriptions/prescriptions/en-resume
- **Required Attribution:**
  `Île-de-France Mobilités — Horaires au format GTFS (via transport.data.gouv.fr, Licence Mobilités)`

### Key Obligations Documented by the Official Licence Mobilités Wiki

1. **Legal Context:** Drafted collaboratively by GART, UTP, Île-de-France Mobilités, Métropole de Lyon, and ~40 partner organizations under the French *Loi d'Orientation des Mobilités* (LOM) and EU Delegated Regulation 2017/1926—a framework distinct from general French public-data licenses (*Loi pour une République Numérique*). For IDFM specifically, Licence Mobilités applies to scheduled and real-time transit timetable data (while general geographic/statistical open datasets remain under Etalab/ODbL).
2. **ODbL-Derived Scoped Database Share-Alike:** Based on ODbL with a *Condition Particulière d'Utilisation* scoping share-alike to derived or modified databases containing information of the *"same nature, same granularity, same temporal conditions, and same geographic extent"* (`A'` modified transit data must be republished under Licence Mobilités/ODbL if publicly used, whereas newly combined distinct datasets `B` of a different nature are not pulled into share-alike per the official wiki's practical example).
3. **Reuser Identification Principle:** Establishes a principle of reuser identification (*principe d'identification du réutilisateur*) to support producer–reuser dialogue (enforced via account/CGU on producer portals such as IDFM PRIM; the national access point `transport.data.gouv.fr` currently does not operate an identification service).
4. **Compatibility with Local Mobility Strategy:** Includes a commitment to compatibility with the mobility strategy defined by the local transport organizing authority (AOM), paired with reciprocal guidance from the AOM and suspension of data access only as a last resort for unresolved non-compliance.

## 3. Scope: Static Scheduled Offer vs. Real-Time Operations

> **Important Analytical Distinction:** Static GTFS represents the **scheduled (theoretical) public transport offer** published by Île-de-France transport operators (Metro, RER, Transilien, TER, Tramway, Bus, Cable/Funicular, and TAD on-demand lines). It does **not** contain real-time vehicle positions, live service disruptions, unplanned cancellations, or observed delays. Real-time operational metrics require separate integration with IDFM's SIRI-Lite real-time APIs.

## 4. Update Frequency, Validity Reconciliation & Coverage

- **Update Frequency:** Updated **3 times daily** (`08:00`, `13:00`, and `17:00` local time) per the official dataset description (`frequency: daily` on `data.gouv.fr`).
- **Catalog vs. Archive Date Differences:** Because the upstream OpenDataSoft FTP archive updates 3x daily faster than `data.gouv.fr` / `transport.data.gouv.fr` re-harvests cached metadata, the catalog `last_modified` (`2026-11-29`) and portal cached validity (`2026-11-27`–`2026-12-29`) may trail the freshly downloaded ZIP's actual operating window (`2026-11-28`–`2026-12-30`, HTTP `Last-Modified: 2026-12-01T06:23:25Z`) by 1–2 days. Always rely on the archive's actual operating dates calculated from `calendar.txt` + `calendar_dates.txt` rather than cached catalog dates.
- **Spatial Coverage:** Full Île-de-France region (`Region INSEE 11`) plus border stations served by Transilien/TER lines (`53,426` total `stops.txt` records, of which `35,499` are passenger stop points `location_type=0`, `15,412` are stations `location_type=1`, and `2,515` are entrances `location_type=2`).
- **Coordinate Reference System (CRS):** WGS84 (`EPSG:4326`).

## 5. Validation Comparison & Known Limitations

1. **Comparison with `transport.data.gouv.fr` (`gtfs-validator v0.3.0`):**
   - On `2026-12-01`, the portal displayed `16` errors (`ImpossibleToInterpolateStopTimes`), `617` warnings (`NullDuration: 524`, `UnusableTrip: 93`), and `204` informational notices (`CloseStops`, `DuplicateStops`, `ExcessiveSpeed`, `ExtraFile`, `Slow`, `UnusedStop`) computed against its `2026-11-29` harvested snapshot.
   - Independent inspection of those exact 16 trips (`2,008` rows) in our local `2026-12-01` archive confirmed that **all 16 are GTFS-Flex demand-responsive (TAD) trips** using `start_pickup_drop_off_window` / `end_pickup_drop_off_window` and `booking_rules.txt`. Under GTFS-Flex (adopted into GTFS Schedule in 2024), `arrival_time` and `departure_time` are intentionally blank when pickup/drop-off windows are set; legacy `gtfs-validator v0.3.0` flags them because it predates GTFS-Flex.
   - Our custom streaming validator does **not** claim complete GTFS specification certification (for example, it does not compute inter-stop travel speeds, geometric stop proximity/duplicates, or full route-graph usability); those quality diagnostics should be evaluated with an external validator (e.g., MobilityData GTFS Validator) when needed.
2. **Archive Size & Memory Footprint:** The compressed ZIP is ~142 MiB (`149.2 MB`), expanding to ~1.30 GB uncompressed (`stop_times.txt` ~998 MB / 12.45M rows). All ingestion and validation steps use streaming I/O.
3. **Regional Extent Beyond Study Area:** Valid regional stops outside Paris & Petite Couronne are retained during raw acquisition and reported separately in geographic QA statistics; territorial clipping to authoritative IGN polygons is deferred to transformation/loading phases.
4. **Optional Files Absent:** `feed_info.txt`, `frequencies.txt`, `levels.txt`, `fare_attributes.txt`, `fare_rules.txt`, and `translations.txt` are not present in this IDFM release.

## 6. Running Acquisition and Validation

Acquire, extract, and validate the official static GTFS feed:

```powershell
.\backend\.venv\Scripts\python.exe -m processing.ingestion.gtfs
```

Re-validate an existing local archive without re-downloading:

```powershell
.\backend\.venv\Scripts\python.exe -m processing.ingestion.gtfs --local-archive data\raw\gtfs\idfm_gtfs_20261201.zip
```

Run the synthetic offline unit tests:

```powershell
.\backend\.venv\Scripts\python.exe -m pytest tests/processing -v
```
