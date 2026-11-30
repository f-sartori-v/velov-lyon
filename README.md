# Vélo'v Lyon: station-level flows and stress

A station's bike count hides what matters for mobility: how many bikes leave and arrive, when, and where. This project records the state of every Vélo'v station in Lyon once a minute from the open GBFS feed. From those records it derives arrivals and departures per station and the share of time a station is empty or full, the points where the system fails its users. The working question is how this stress spreads: when a station empties at a high-demand hour, do its neighbours follow in the next hours? Does the same happen when a station fills up?

Only open data is used, and only at station level. No personal data is collected (see [Data protection](#data-protection-gdpr)).

![Collection coverage](docs/figures/coverage.png)

*Share of each hour with a snapshot, by week (Europe/Paris). Weeks without collection are collapsed. Source: `data/derived/coverage_hourly.csv`.*

## What is measured

| | |
|---|---|
| Source | Vélo'v GBFS 2.3 feed, Métropole de Lyon / JCDecaux, [Licence Ouverte 2.0](docs/licensing.md) |
| Unit | Station × feed snapshot (one snapshot per 60 s) |
| Fields | Bikes available (mechanical / electric), free docks, disabled bikes and docks, open / closed flags, station-reported time; station name, position (WGS84), capacity |
| Stations | 467 in the feed, 460 in the network analysis (event stations, workshop and stations outside Lyon excluded) |
| Collected | Pilot 15–19 Oct 2026; continuous from 5 Nov 2026 (gaps 14–26 Nov and shorter ones, see figure) |
| Volume (30 Nov 2026) | 20 700 snapshots, 1.5 M station rows (changes only), about 110 MB |

**Derived measures.**
- **Arrivals and departures:** the positive and negative changes of a station's bike count between consecutive snapshots. Changes of 10 or more bikes, or 4 or more at night, are classed as operator rebalancing and kept apart.
- **Occupancy:** `bikes / (bikes + free docks)`.
- **Empty:** 0 bikes or occupancy < 10 %.
- **Full:** 0 free docks or occupancy > 90 %.
- The thresholds are configurable in `src/settings.py`.

**Limits.**
- The feed gives the net change per minute. A rental and a return within the same minute cancel out, so flows are lower bounds.
- There is no origin–destination information.
- Minutes the collector missed cannot be recovered.

## How the collection works

- **Fetching.** `src/collector.py` reads `station_status.json` once per minute, 4 s after each expected feed update. It reads `station_information.json` at start and every 24 h.
- **Storage.** It writes to SQLite and stores a station row only when one of its fields changed. The full state is rebuilt by carrying the last row forward. All timestamps are UTC epoch seconds.
- **Where it runs.** It runs on one laptop, as a single writer per database.
- **Failures.** Network or HTTP errors are retried with backoff (5 s → 120 s) without stopping. Every run is logged with start, heartbeat and end reason, so gaps can be explained.
- **Cleaning.** Feed defects, such as a nightly one-minute dropout or transient falls of the station total, are corrected when the data is read (`src/velov_clean.py`). The database keeps the feed as received.

Full rules: [docs/collection_protocol.md](docs/collection_protocol.md). Every field: [docs/data_dictionary.md](docs/data_dictionary.md).

## Data in this repository

`data/derived/` (Licence Ouverte 2.0, see `data/LICENSE.md`):

| File | Content |
|---|---|
| `stations.csv` | Station list: id, name, WGS84 position, capacity, main / extra class |
| `coverage_hourly.csv` | Snapshots received and share of each hour covered, from the first snapshot |
| `profile_5min.parquet` | Typical day per station: weekday × 5-minute slot (12 per hour), mean bikes, docks, occupancy, arrivals, departures, share of time empty / full, and the number of days behind each value. Weekday public holidays excluded. |
| `manifest.json` | Window, days used and excluded, thresholds, source and date of the last snapshot |

The raw database is not versioned (size, continuous writes). It is available on request. With 13 collected days so far, each weekday rests on 0 to 3 days, and Wednesday has none yet. `n_days` gives that count for every value.

## Run it locally

Requires Python 3.12+.

```bash
python -m venv .venv
.venv/Scripts/activate            # Windows; on Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# collect (runs until Ctrl+C); the database path defaults to data/velov.sqlite
export VELOV_DB=/path/outside/cloud/sync/velov.sqlite   # optional; Windows: set VELOV_DB=...
python src/collector.py --contact you@example.org

# rebuild data/derived/ and docs/figures/coverage.png (read-only on the database)
python src/build_derived.py

# tests (no network)
python tests/test_clean.py
python tests/test_collector.py
```

To try the analysis without collecting, read the derived files directly:

```python
import pandas as pd
p = pd.read_parquet("data/derived/profile_5min.parquet")
p[(p.weekday == "Fri") & (p.time_local == "08:00")].nlargest(10, "share_empty")
```

## Status

| | |
|---|---|
| Implemented | Continuous collection; run log and gap detection; read-time cleaning with tests; derived station list, hourly coverage and 5-minute weekday profiles |
| Implemented | Map page (`web/`): typical day and hour with collection coverage and an estimated potential network; recurrent stress (empty / full, emptying / filling, stress zones); current state from the database or the live feed |
| Planned | Short-term stress forecast (1–3 h) with a logged verification loop; origin–destination estimation, kept aggregated |

## Maps

`web/` is a static page with tabs: no server code and no build step. It reads pre-computed JSON (`web/data/`, built by `src/build_web.py` from `data/derived/`), so the browser only displays.

| Tab | Shows | Data |
|---|---|---|
| 1 · Typical day | Coverage of the collection by week, day and hour above the map (click a cell to select it). Per station, for a weekday and hour: mean bikes, free docks and occupancy, arrivals and departures per hour. Optional potential network, an **estimate** (origin-constrained gravity model within 15 min by bike, not observed trips). | `wd_<Day>.json`, `meta.json` |
| 2 · Recurrent stress | Share of open time empty (lack of bikes) or full (lack of docks), on two separate scales. Dashed ring: emptying or filling, when the share rises by at least 20 points in the next hour. Stress zones: areas where the stations within 400 m are on average in stress at least 40 % of the time. Values resting on fewer than 2 days are faded, and the tooltip gives the number of days. | same |
| 3 · Now | Bikes, free docks and stress class per station, with the snapshot time and the source always shown. Source: `web/data/now.json` (local database, `src/export_now.py`) when it is less than 10 min old, else the live `station_status` feed read directly by the browser (the feed sends CORS headers). | live |
| 4 · Next hours | Planned: 1–3 h stress forecast with a verification loop. | – |

```bash
python src/build_derived.py      # data/derived/
python src/build_web.py          # web/data/*.json
python src/export_now.py         # optional, local: web/data/now.json (add --every 60 to keep it fresh)
python -m http.server 8000 --directory web    # then open http://localhost:8000
```

Deployment: copy `web/` (about 3.5 MB) to any static host. On fsartori.com it is served as Cloudflare Workers static assets. Basemap: OpenStreetMap standard tiles, drawn in grey (© OpenStreetMap contributors, under the OSM tile usage policy).

## Repository layout

```
src/collector.py       collection (standard library only)
src/velov_db.py        feed URLs, schema, additive migrations
src/velov_clean.py     cleaning rules applied when reading
src/build_derived.py   derived datasets and coverage figure
src/build_web.py       JSON for the map page
src/export_now.py      local snapshot for map 3
src/settings.py        thresholds and profile window
src/calendar_fr.py     French public holidays
tests/                 offline tests
data/derived/          published derived data
web/                   map page (index.html, app.js, style.css, data/)
docs/                  data dictionary, collection protocol, licensing
```

## FAIR checklist

| Principle | Status |
|---|---|
| **Findable** | [x] Public repository with description and keywords: bike sharing, GBFS, Lyon, Vélo'v, station occupancy, urban mobility, open data. [x] `CITATION.cff`. [ ] DOI via Zenodo, at the first release. |
| **Accessible** | [x] Source is open and needs no key. [x] Derived data in the repository in open formats. [x] Raw database on request. |
| **Interoperable** | [x] Source in the GBFS standard; field names traced to GBFS in the dictionary. [x] CSV and Parquet. [x] WGS84 coordinates. [x] ISO 8601 times with offset; UTC in the database. |
| **Reusable** | [x] Code under MIT, data under Licence Ouverte 2.0, with the attribution text given. [x] [Data dictionary](docs/data_dictionary.md). [x] [Collection protocol](docs/collection_protocol.md). [x] Coverage published with the data. [x] Build script regenerates every derived file. |

## Licences

- **Code:** MIT, © 2026 Fabio Sartori (`LICENSE`).
- **Data:** derived from Métropole de Lyon / JCDecaux open data under Licence Ouverte 2.0 (`data/LICENSE.md`, `docs/licensing.md`).
- "Vélo'v" is a third-party trademark. This is an unofficial project.

## Data protection (GDPR)

The collection is at station level only: counts of bikes and docks, station flags and metadata. It contains no user identifiers, no individual trips and no bike identifiers, so no personal data is processed. Any future trip inference will produce only flows aggregated between stations or zones over time windows. Joining a source with personal data would require its own GDPR assessment first. Details: [docs/licensing.md](docs/licensing.md#data-protection-gdpr).

## Citation

See `CITATION.cff`. Source attribution: *Métropole de Lyon / JCDecaux, Vélo'v GBFS feed (data.grandlyon.com), Licence Ouverte 2.0.*
