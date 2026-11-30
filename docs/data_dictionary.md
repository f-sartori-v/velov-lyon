# Data dictionary

Two layers:

1. **Collection database** (`velov.sqlite`, SQLite, not in the repository). The raw feed is stored as received, one row per change.
2. **Derived datasets** (`data/derived/`, in the repository). These are built from the database by `src/build_derived.py` after the cleaning rules of `src/velov_clean.py` are applied.

Conventions:
- All timestamps in the database are **Unix epoch seconds, UTC**. Derived files and figures use **Europe/Paris** local time, and their columns say so.
- Coordinates are **WGS84** (EPSG:4326), in decimal degrees.
- "GBFS" means the field is copied from the feed (GBFS 2.3). "Derived" means the collector or the build script computed it.

## `last_reported` vs collection time

A snapshot carries three different times:

| Time | Where | Set by | Meaning |
|---|---|---|---|
| `polls.last_updated` | feed header | the publisher | Moment the feed file was generated. It changes every 60 s. It is the time axis of the database: every `status` row is keyed on it. |
| `polls.polled_at` | collector clock | this project | Moment the collector received that file. It is typically 4–6 s after `last_updated`. A larger difference means a late poll. |
| `status.last_reported` | per station | the station | Last time the station itself reported to the operator's system. It can be hours older than `last_updated` for a station with no activity. A very old value on a station marked open can point to a communication fault. It is stored from 2026-11-30 onward and is NULL before. |

The counts in a snapshot are the publisher's view at `last_updated`. They are not necessarily the station's view at that moment.

## Database tables

### `stations`
One row per station ever listed in `station_information`. The row is updated in place: name, position and capacity hold the latest values.

| Field | Type | Unit | Origin | Description | Example |
|---|---|---|---|---|---|
| station_id | TEXT | – | GBFS `station_id` | Station identifier. It is stable across days. | `"1024"` |
| name | TEXT | – | GBFS `name` | Station name. | `"ROUVILLE"` |
| address | TEXT | – | GBFS `address` | Street address. | `"PLACE ROUVILLE"` |
| lat | REAL | degrees | GBFS `lat` | Latitude, WGS84. | `45.769684` |
| lon | REAL | degrees | GBFS `lon` | Longitude, WGS84. | `4.824607` |
| capacity | INTEGER | docks | GBFS `capacity` | Number of docks. | `17` |
| info_updated | INTEGER | epoch s UTC | GBFS header `last_updated` | Header time of the latest `station_information` stored. | `1796041720` |
| first_seen | INTEGER | epoch s UTC | derived | First `station_information` that listed the station. NULL for stations stored before 2026-11-30. | `1796053841` |
| last_seen | INTEGER | epoch s UTC | derived | Latest `station_information` that listed it. If it lags behind `info_updated`, the station was removed from the feed. NULL before 2026-11-30. | `1796053841` |

### `polls`
One row per distinct feed snapshot received.

| Field | Type | Unit | Origin | Description | Example |
|---|---|---|---|---|---|
| last_updated | INTEGER, PK | epoch s UTC | GBFS header `last_updated` | Snapshot time and the time key of `status`. | `1796052941` |
| polled_at | INTEGER | epoch s UTC | derived (collector clock) | When the collector received the snapshot. | `1796052946` |
| n_stations | INTEGER | stations | derived | Number of stations in the snapshot (466–467 so far). | `467` |

### `status`
One row per station and snapshot in which a tracked field changed. To get the full state at any snapshot, carry the last row of each station forward (`velov_clean.load_grid` does this). The first snapshot of every run stores every station that differs from the last stored state.

| Field | Type | Unit | Origin | Description | Example |
|---|---|---|---|---|---|
| last_updated | INTEGER | epoch s UTC | GBFS header `last_updated` | Snapshot in which the change was seen. PK with `station_id`. | `1796052941` |
| station_id | TEXT | – | GBFS `station_id` | Station. | `"9046"` |
| bikes | INTEGER | bikes | GBFS `num_bikes_available` | Bikes available for rent. | `6` |
| mech | INTEGER | bikes | GBFS `vehicle_types_available[mechanical].count` | Mechanical bikes available. The feed computes it as total minus electrical, so it is sometimes negative (see cleaning rules). | `6` |
| elec | INTEGER | bikes | GBFS `vehicle_types_available[electrical].count` | Electric bikes available. | `0` |
| docks | INTEGER | docks | GBFS `num_docks_available` | Free docks where a bike can be returned. | `14` |
| disabled | INTEGER | bikes | GBFS `num_bikes_disabled` | Bikes in the station that cannot be rented. | `1` |
| flags | INTEGER | bit field | GBFS `is_installed`, `is_renting`, `is_returning` | bit 0 = `is_installed`, bit 1 = `is_renting`, bit 2 = `is_returning`. `7` means fully operational. `5` means installed and returning but not renting. | `7` |
| docks_disabled | INTEGER | docks | GBFS `num_docks_disabled` | Docks out of service. NULL before 2026-11-30. | `0` |
| last_reported | INTEGER | epoch s UTC | GBFS `last_reported` | See the section above. It is stored with each row but does not by itself trigger a new row. NULL before 2026-11-30. | `1796040969` |

Decoding the flags in SQL: `flags & 1` (installed), `(flags >> 1) & 1` (renting), `(flags >> 2) & 1` (returning).

### `runs`
One row per collector run. It is the log used to explain gaps.

| Field | Type | Unit | Description |
|---|---|---|---|
| run_id | INTEGER, PK | – | Run number. |
| started_at | INTEGER | epoch s UTC | Start. |
| planned_start, planned_end | INTEGER | epoch s UTC | Planned window. `planned_end` NULL means it runs until stopped. |
| mode | TEXT | – | `continuous` or a duration such as `168h`. |
| pid, host | INTEGER, TEXT | – | Process and machine, used by the one-collector check. |
| contact | TEXT | – | Contact string sent in the HTTP User-Agent. |
| last_heartbeat | INTEGER | epoch s UTC | Updated at every poll. When `ended_at` is NULL, this is the last sign of life. |
| ended_at, end_reason | INTEGER, TEXT | epoch s UTC, – | How the run ended: `stopped by user`, `error: …`, `process gone (end not logged)`. NULL means the end was not logged (sleep, power cut, or a window closed before 2026-11-30). |

### `meta`
Key–value pairs:
- `info_last_updated`: header time of the latest `station_information`.
- `station_status_version`, `station_information_version`: GBFS version last seen.
- `*_version_log`: list of `version@last_updated`, one entry per version change. These keys exist from 2026-11-30 onward.

## Derived datasets (`data/derived/`)

### `stations.csv`
| Field | Type | Unit | Origin | Description | Example |
|---|---|---|---|---|---|
| station_id, name, address, lat, lon, capacity | as above | | GBFS | Latest metadata. | `1024, ROUVILLE, …` |
| station_class | text | – | derived | `main` (used in the profiles) or `extra`. | `main` |
| extra_reason | text | – | derived | Why a station is `extra`: no name or capacity, outside the Lyon area, event station, or workshop. | `outside the Lyon area` |
| first_seen, last_seen | integer | epoch s UTC | derived | As in `stations`. | |

### `coverage_hourly.csv`
One row per local clock hour, from the first snapshot to the end of the build window. This is the source of the coverage figure.

| Field | Type | Unit | Description | Example |
|---|---|---|---|---|
| hour_start_local | text (ISO 8601 with offset) | – | Start of the hour, Europe/Paris. | `2026-11-12T08:00+0100` |
| date, weekday, hour | text, text, int | – | Same hour, split. | `2026-11-12, Thu, 8` |
| snapshots | int | snapshots | Snapshots received in that hour. | `60` |
| status_rows | int | rows | `status` rows written in that hour (activity indicator). | `5112` |
| coverage | float 0–1 | share | `snapshots / 60`, capped at 1. The feed publishes one snapshot per 60 s. | `1.0` |
| period | text | – | `pilot` (October 2026 test runs) or `continuous`. | `continuous` |

### `profile_5min.parquet`
The typical day of each `main` station. There is one row per weekday, 5-minute slot and station, and only cells with data are present. The profile is built from the cleaned grid (`velov_clean`). Days used and excluded are listed in `manifest.json`. Public holidays falling Monday to Friday are excluded.

| Field | Type | Unit | Description | Example |
|---|---|---|---|---|
| weekday | category | – | `Mon` … `Sun`. | `Fri` |
| time_local | text | HH:MM, Europe/Paris | Start of the 5-minute slot. | `08:00` |
| station_id | text | – | Station. | `"7024"` |
| n_days | int | days | Days that contributed to this cell. A day counts when the slot has at least 3 snapshots and the station was open in at least one of them. | `3` |
| n_snapshots | int | snapshots | Open-station snapshots behind the cell, summed over days. | `14` |
| bikes_mean | float | bikes | Mean `bikes` over the open snapshots of the slot, averaged over days. | `4.33` |
| docks_mean | float | docks | Same for `docks`. | `12.0` |
| occupancy_mean | float 0–1 | share | Mean of `bikes / (bikes + docks)`. | `0.265` |
| share_empty | float 0–1 | share of time | Share of open snapshots in which the station was **empty**: `bikes == 0` or occupancy < 0.10. | `0.333` |
| share_full | float 0–1 | share of time | Share of open snapshots in which it was **full**: `docks == 0` or occupancy > 0.90. | `0.0` |
| arrivals_per_5min | float | bikes per 5 min | Positive bike changes classed as user moves (`move` or `burst`), as a rate per 5 minutes. It is a lower bound (see below). | `0.67` |
| departures_per_5min | float | bikes per 5 min | Same, for negative changes. | `1.0` |

Thresholds are set in `src/settings.py`.

### `manifest.json`
Build metadata:
- source and licence;
- time of the last snapshot;
- profile window;
- days used, per weekday, and days excluded with the reason;
- weekdays without data;
- thresholds;
- row counts.

## Measurement limits

- **Net change only.** The feed gives the bike count per station once a minute. A rental and a return at the same station within one minute cancel out. Arrivals and departures are therefore lower bounds on the real number of trips.
- **No origin–destination.** The feed carries no trip or user information. Station-to-station links in the maps are estimates.
- **Operator moves.** Changes of 10 or more bikes in one minute, or 4 or more at night (00:00–05:59), are classed as rebalancing or maintenance. They are excluded from arrivals and departures.
- **Feed defects.** Defects are corrected when the data is read, never in the database. Examples are a nightly dropout around 03:15 and transient falls of the station total. Details are in `src/velov_clean.py`.
