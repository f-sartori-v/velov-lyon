# Collection protocol

## Source

| Item | Value |
|---|---|
| Feed | Vélo'v GBFS 2.3, published by Métropole de Lyon (data produced with JCDecaux) |
| Discovery file | `https://download.data.grandlyon.com/files/rdata/jcd_jcdecaux.jcdvelov/gbfs.json` |
| Read every minute | `station_status.json` (counts and flags per station) |
| Read at start, then every 24 h | `station_information.json` (name, position, capacity) |
| Not read | `system_information.json`, `vehicle_types.json`, `gbfs_versions.json` |
| Access | Open, no key. The collector sends a User-Agent with a contact string (`--contact`). |

## Frequency

The publisher regenerates `station_status.json` every 60 s, and the header `last_updated` advances by about 60 s each time. The collector sleeps until 4 s after the next expected `last_updated` (`--lag`), then makes one request. If the file has not changed yet, it retries after 10, 15, 20 … up to 30 s. The result is about one request per minute and one stored snapshot per published file. Snapshots are not interpolated or resampled.

## Where it runs

On one Windows laptop, as a foreground Python process, writing to a local SQLite file kept outside cloud-synced folders. Only one collector may write to a database at a time:
- **Same machine:** a second collector exits while the first one's process is still alive.
- **Different machine:** a second collector exits until the first one's heartbeat (`runs.last_heartbeat`, updated at every poll) is more than 5 minutes old.

## Time zone

- **Database:** UTC. All timestamps are Unix epoch seconds and are never stored in local time.
- **Derived files and figures:** Europe/Paris. Clock changes are handled by the time-zone database.
- The October 2026 clock change (25 Oct) fell inside a collection gap.

## Storage rule and duplicates

- `polls` has one row per distinct `last_updated` (primary key). A file fetched twice with the same `last_updated` is stored once.
- `status` holds one row for a station only when a tracked field differs from that station's last stored row. The tracked fields are bikes, mechanical, electrical, free docks, disabled bikes, flags and disabled docks. The primary key `(last_updated, station_id)` makes repeated inserts no-ops.
- `last_reported` is stored with each row but does not trigger a row. It moves whenever a station reports, even when nothing changed.
- After a restart, the last stored state is reloaded, so an unchanged station is not stored again. Exception: the first run after a schema change writes every station once.
- The raw feed is stored as received. Corrections happen when reading (`src/velov_clean.py`), never in the database.

## Failures and gaps

| Event | Collector behaviour | How it shows in the database |
|---|---|---|
| Network error, HTTP 429/5xx, invalid JSON | 5 attempts with backoff (5, 10, 20, 40, 80 s, capped at 120 s), then a 60 s pause, then the cycle repeats indefinitely | No `polls` rows for the minutes missed |
| Publisher pauses the feed (nightly, about 6 min around 01:35) | Same polling; `last_updated` does not advance | Missing minutes in `polls` |
| Database locked or write error | Snapshot skipped, state reloaded from the database, retry after 10 s | Missing minute |
| Collector stopped (Ctrl+C, window closed) | `runs.ended_at` and `end_reason` written | Gap until the next run |
| Sleep, hibernation, power cut, network loss | Cannot be logged | Gap; `runs.ended_at` NULL, `last_heartbeat` = last sign of life |

**Missed minutes cannot be recovered.** The feed has no history endpoint.

**Detecting gaps.** Two consecutive `polls.last_updated` more than **150 s** apart mark a gap. The analysis code starts a new segment after each gap and never counts a bike change across one. Hourly coverage is published in `data/derived/coverage_hourly.csv` and drawn in `docs/figures/coverage.png`.

**Collection so far** (until 30 Nov 2026):
- **Pilot:** 15–19 Oct 2026, with several short runs.
- **Continuous:** 5 Nov 2026 20:49 → 14 Nov 02:51, then 26 Nov 12:22 onward.
- **Missing:** 19 Oct → 5 Nov and 14 → 26 Nov (collector not running).
- **Shorter gaps:** up to 2.3 h, for example 11 Nov 06:21–08:41.

The profiles use every hour with snapshots, the October test runs included. `data/derived/manifest.json` lists the days used.

## Stations: new, removed, out of service

- **New station:** it appears in `station_information` and gets a `stations` row. Since 30 Nov 2026 `first_seen` records when that happened. Its first `status` row comes with the next snapshot.
- **Removed station:** its `stations` row is kept with the last known metadata. `last_seen` stops advancing (since 30 Nov 2026). No new `status` rows are written, so in the reconstructed grid it holds its last state. Analyses should end it at `last_seen`.
- **Metadata changes** (name, position, capacity) overwrite the previous values. The history of capacity changes is not kept. Capacity is not used in the occupancy ratio, which is `bikes / (bikes + docks)`.
- **Out of service:** the station stays in the feed with flags other than 7 (not installed, not renting or not returning). Profiles and stress shares use only snapshots in which the station was fully open.
- **Non-network stations:** event stations, the workshop (555) and stations outside the Lyon area are classed `extra` (`data/derived/stations.csv`) and left out of the profiles.

## Feed version changes

The GBFS version of each file is recorded in `meta` (`station_status_version` and a `_version_log`). A change prints a warning in the collector console. The parser reads GBFS 2.3 fields; a GBFS 3.0 feed changes field names and would need a parser update.

The publisher already lists a GBFS 3.0 endpoint in `gbfs_versions.json` (`https://api.cyclocity.fr/contracts/lyon/gbfs/v3/gbfs.json`). The 2.3 endpoint is the one documented on the open-data portal.

## Schema changes

Columns are only ever added. Old readers keep working, and rows written before a column existed hold NULL. Recorded changes:

| Date | Change |
|---|---|
| 2026-11-30 | `status.docks_disabled`, `status.last_reported`, `stations.first_seen`, `stations.last_seen`, feed version keys in `meta` |
