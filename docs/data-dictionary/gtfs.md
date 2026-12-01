# Data Dictionary — IDFM Static GTFS

Verified directly from the official Île-de-France Mobilités static GTFS snapshot (`idfm_gtfs_20261201.zip`, SHA-256 `45e09628dfc54fd6dcedea01c3cff3a6e31a05f06a4b74adf2bd620c842eb4f7`, actual operating date range `2026-11-28` to `2026-12-30`).

> **Scope Note:** This feed describes **scheduled (theoretical) public transport services**, not real-time vehicle positions or delays. Coordinates use **WGS84 (`EPSG:4326`)**. Encoding is UTF-8 (no BOM detected in the verified snapshot; parser supports UTF-8 BOM transparently).

## 1. Archive File Inventory (14 Files Detected)

| File | GTFS Category | Uncompressed Size | Record Count | Primary Key | Foreign Keys / Relationships |
| --- | --- | ---: | ---: | --- | --- |
| `agency.txt` | Required | 9.0 KB | 65 | `agency_id` | Referenced by `routes.agency_id` |
| `stops.txt` | Required | 5.03 MB | 53,426 | `stop_id` | Self-references via `parent_station` (`location_type=1`); referenced by `stop_times`, `transfers`, `pathways` |
| `routes.txt` | Required | 104.7 KB | 2,024 | `route_id` | `agency_id` → `agency.agency_id`; referenced by `trips.route_id` |
| `trips.txt` | Required | 61.61 MB | 547,846 | `trip_id` | `route_id` → `routes.route_id`; `service_id` → `calendar`/`calendar_dates`; `shape_id` → `shapes` |
| `stop_times.txt` | Required | 998.31 MB | 12,448,345 | `(trip_id, stop_sequence)` | `trip_id` → `trips.trip_id`; `stop_id` → `stops.stop_id` |
| `calendar.txt` | Conditional Calendar | 40.7 KB | 877 | `service_id` | Referenced by `trips.service_id` |
| `calendar_dates.txt` | Conditional Calendar | 47.9 KB | 1,860 | `(service_id, date)` | Referenced by `trips.service_id` |
| `shapes.txt` | Optional (Present) | 133.07 MB | 3,478,489 | `(shape_id, shape_pt_sequence)` | Referenced by `trips.shape_id` |
| `transfers.txt` | Optional (Present) | 5.54 MB | 191,485 | `(from_stop_id, to_stop_id)` | `from_stop_id`, `to_stop_id` → `stops.stop_id` |
| `pathways.txt` | Optional (Present) | 559.3 KB | 5,032 | `pathway_id` | `from_stop_id`, `to_stop_id` → `stops.stop_id` |
| `attributions.txt` | Optional (Present) | 88.2 KB | 2,024 | `attribution_id` | `route_id`, `trip_id` |
| `booking_rules.txt` | Extended (GTFS-Flex) | 7.6 KB | 22 | `booking_rule_id` | Referenced by `stop_times` pickup/drop-off booking rules |
| `object_codes_extension.txt` | Extended (IDFM) | 101.85 MB | 1,317,506 | `(object_type, object_id, object_system)` | Cross-walks IDFM/NeTEx identifiers to GTFS entities |
| `ticketing_deep_links.txt` | Extended (IDFM) | 197 B | 1 | `ticketing_deep_link_id` | Referenced by `agency.ticketing_deep_link_id` |

Optional GTFS files **absent** in this snapshot (legitimate per specification): `feed_info.txt`, `frequencies.txt`, `levels.txt`, `fare_attributes.txt`, `fare_rules.txt`, `translations.txt`.

## 2. `stops.txt` Hierarchy & Semantics (`53,426` Total Records ≠ Boarding Points)

Not every record in `stops.txt` is a passenger boarding point. GTFS models multi-level station hierarchies within `stops.txt` via `location_type` and `parent_station`:

| `location_type` | GTFS Meaning | Record Count | Coords Required | Missing Coords | Observed Lat Range | Observed Lon Range |
| --- | --- | ---: | --- | ---: | --- | --- |
| `0` (or empty) | Stop / Platform (**passenger boarding points**) | **35,499** | Yes | 0 | `47.961079` – `49.459332` | `1.149856` – `3.560668` |
| `1` | Station / Stop Area (parent hub) | **15,412** | Yes | 0 | `47.961079` – `49.459333` | `1.149856` – `3.560668` |
| `2` | Entrance / Exit | **2,515** | Yes | 0 | `48.006858` – `49.285130` | `1.370123` – `3.408853` |
| `3` | Generic Node | **0** | No | 0 | — | — |
| `4` | Boarding Area | **0** | No | 0 | — | — |
| **Total** | **All `stops.txt` records** | **53,426** | — | **0** | **`47.961079` – `49.459333`** | **`1.149856` – `3.560668`** |

- **`parent_station` Hierarchy:** `38,014` records (`35,499` stop points + `2,515` entrances) populate `parent_station`; **100%** reference a valid `location_type=1` station (`0` broken references, `0` stations with a parent).
- **Why the portal displays ~35,507 stop points:** `transport.data.gouv.fr` separates `stop_points_count` (`location_type=0`, `35,507` in its `2026-11-29` snapshot) from `stop_areas_count` (`location_type=1`, `15,412`) and `stops_count` (all records, `53,434`). Downstream pedestrian/transit accessibility analyses must filter to `location_type=0` (or join via `stop_times.stop_id`) rather than counting all `53,426` rows as boarding stops.

## 3. Principal Entities and Verified Columns

### `agency.txt`
- **Columns:** `agency_id`, `agency_name`, `agency_url`, `agency_timezone`, `agency_lang`, `agency_phone`, `agency_email`, `agency_fare_url`, `ticketing_deep_link_id`
- **Notes:** Lists the 65 transit operators/networks consolidated by IDFM (`Europe/Paris` timezone).

### `stops.txt`
- **Columns:** `stop_id`, `stop_code`, `stop_name`, `stop_desc`, `stop_lon`, `stop_lat`, `zone_id`, `stop_url`, `location_type`, `parent_station`, `stop_timezone`, `level_id`, `wheelchair_boarding`, `platform_code`, `stop_access`

### `routes.txt`
- **Columns:** `route_id`, `agency_id`, `route_short_name`, `route_long_name`, `route_desc`, `route_type`, `route_url`, `route_color`, `route_text_color`, `route_sort_order`
- **Notes:** `route_type` follows GTFS mode codes (`0` Tramway, `1` Metro/Subway, `2` Rail/RER/Transilien/TER, `3` Bus, `6` Cable/Gondola, `7` Funicular).

### `trips.txt`
- **Columns:** `route_id`, `service_id`, `trip_id`, `trip_headsign`, `trip_short_name`, `direction_id`, `block_id`, `shape_id`, `wheelchair_accessible`, `bikes_allowed`

### `stop_times.txt`
- **Columns:** `trip_id`, `arrival_time`, `departure_time`, `start_pickup_drop_off_window`, `end_pickup_drop_off_window`, `stop_id`, `stop_sequence`, `pickup_type`, `drop_off_type`, `local_zone_id`, `stop_headsign`, `timepoint`, `pickup_booking_rule_id`, `drop_off_booking_rule_id`
- **Ordering & Grouping Audit:** Across all `12,448,345` rows (`547,846` trips), records in `idfm_gtfs_20261201` are **100% contiguously grouped by `trip_id`** (`0` re-entries) and **strictly increasing by `stop_sequence`** (`0` duplicates, `0` out-of-order rows).
- **Time Conventions & GTFS-Flex:** Uses `HH:MM:SS` relative to the service day (`>= 24:00:00` permitted for post-midnight trips; `443,817` verified). Sixteen demand-responsive (TAD) trips (`2,008` rows) use GTFS-Flex `start_pickup_drop_off_window` / `end_pickup_drop_off_window` with empty `arrival_time`/`departure_time` and `booking_rules.txt` references.

### `calendar.txt` & `calendar_dates.txt`
- **`calendar.txt` Columns:** `service_id`, `monday`, `tuesday`, `wednesday`, `thursday`, `friday`, `saturday`, `sunday`, `start_date`, `end_date` (`877` services, declared range `2026-11-28` to `2026-12-30`).
- **`calendar_dates.txt` Columns:** `service_id`, `date`, `exception_type` (`1,860` rows across `561` service IDs: `1,285` additions `exception_type=1` from `2026-12-03` to `2026-12-30`, `575` removals `exception_type=2` from `2026-12-01` to `2026-12-29`; `32` services are defined exclusively in `calendar_dates.txt`).
- **Actual Operating Date Range:** Evaluating weekday masks + additions − removals across all `909` service IDs used in `trips.txt` yields active operating dates from **`2026-11-28` to `2026-12-30`** (`0` services with zero active days).

### `shapes.txt` & `transfers.txt`
- **`shapes.txt` Columns:** `shape_id`, `shape_pt_lat`, `shape_pt_lon`, `shape_pt_sequence` (`3,478,489` vertices in WGS84).
- **`transfers.txt` Columns:** `from_stop_id`, `to_stop_id`, `transfer_type`, `min_transfer_time` (`191,485` inter-stop transfer rules).
