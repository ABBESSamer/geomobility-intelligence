# Data Sources Catalog

Authoritative data sources targeted by the GeoMobility Intelligence Data Acquisition Engine for **Paris and Petite Couronne** (departments `75`, `92`, `93`, `94`).

| Source Key | Dataset | Provider | Official URL | Phase / Status | License Status | Details |
| --- | --- | --- | --- | --- | --- | --- |
| `gtfs` | Static Public Transport Feed (Île-de-France) | Île-de-France Mobilités / transport.data.gouv.fr | https://transport.data.gouv.fr/datasets/reseau-urbain-et-interurbain-dile-de-france-mobilites | Phase 1.2 (**Implemented & Audited**) | `verified` (**Licence Mobilités** — ODbL-derived, scoped share-alike) | [idfm-gtfs.md](idfm-gtfs.md) |
| `osm` | Street Networks & Essential Facilities | OpenStreetMap (via OSMnx / Overpass) | https://www.openstreetmap.org/ | Phase 1.3 (Planned) | `requires_verification` (record ODbL attribution upon extraction) | — |
| `insee` | 2023 Infracommunal Population (IRIS) | INSEE | https://www.insee.fr/fr/statistiques/9054349 | Phase 1.4 (Planned) | `requires_verification` (verify upon download) | — |
| `ign` | Administrative & IRIS Reference Geometries | IGN (cartes.gouv.fr) | https://cartes.gouv.fr/ | Phase 1.5 (Planned) | `requires_verification` (verify upon download) | — |

## Governance Rules

1. **Immutability:** Raw downloaded files are stored verbatim under `data/raw/<source_key>/` and never modified in place.
2. **No Assumed Schemas or Optional Files:** GTFS optional files (`shapes.txt`, `transfers.txt`, `feed_info.txt`, etc.) and INSEE 2023 column schemas must be inspected directly during acquisition rather than assumed from older releases.
3. **Geographic Vintage Alignment:** INSEE 2023 infracommunal records reference French administrative/IRIS geography as of **1 January 2025 (`2025-01-01`)**. Any IGN boundary dataset joined to INSEE records must have its vintage explicitly verified before joining; mismatches must be documented and reconciled rather than silently joined.
4. **No Fabricated Licenses:** Until each source's exact license terms are verified directly from the official publication page during acquisition, metadata records keep `license.status = "requires_verification"`.
