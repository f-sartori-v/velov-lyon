"""
Vélo'v collector: stores changes of the GBFS station_status feed in SQLite.

Database: --db, else the VELOV_DB environment variable, else data/velov.sqlite.

Usage
    # continuous collection: runs until stopped (Ctrl+C or closing the window)
    python src/collector.py --contact you@example.org

    # fetch station metadata once
    python src/collector.py --stations-only

    # stop by itself after N hours (tests)
    python src/collector.py --hours 0.01

Every run writes to the same database. Stopping and starting again keeps everything already
stored; the minutes in between have no snapshots and appear as gaps. Each run is logged in
the `runs` table. One collector per database at a time (a second one exits unless
--allow-parallel is given).

Polling is paced by the feed: it publishes a new last_updated every 60 s, so the collector
waits until about 4 s after the expected next update (about 1 request per minute). A station
row is written only when one of its tracked fields changed (see docs/collection_protocol.md).
"""
import argparse
import json
import os
import platform
import sqlite3
import time
import urllib.request
import signal
from datetime import datetime

from velov_db import DEFAULT_DB, INFO_URL, STATUS_URL, connect, get_tz, pid_alive

TZ = get_tz()


def fetch_json(url, user_agent, tries=5):
    delay = 5
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": user_agent})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except Exception as exc:  # network error, HTTP 429/5xx, bad JSON
            print(f"  fetch error ({exc}); retry in {delay}s")
            time.sleep(delay)
            delay = min(delay * 2, 120)
    raise RuntimeError(f"giving up on {url} after {tries} attempts")


def record_version(conn, feed, payload):
    """Keep the GBFS version of each feed in `meta`; a change is printed and kept in
    meta '<feed>_version_log' (comma-separated 'version@last_updated'), since the schema
    of the feed, and so of this collector, depends on it."""
    version = str(payload.get("version", "unknown"))
    key = f"{feed}_version"
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if row and row[0] == version:
        return
    if row:
        print(f"  WARNING: {feed} GBFS version changed {row[0]} -> {version}; check the parser")
    log = conn.execute("SELECT value FROM meta WHERE key=?", (key + "_log",)).fetchone()
    entry = f"{version}@{payload.get('last_updated')}"
    conn.executemany(
        "INSERT INTO meta (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        [(key, version), (key + "_log", f"{log[0]},{entry}" if log else entry)])


def update_stations(conn, user_agent):
    payload = fetch_json(INFO_URL, user_agent)
    lu = payload["last_updated"]
    rows = [
        (s["station_id"], s.get("name"), s.get("address"), s.get("lat"),
         s.get("lon"), s.get("capacity"), lu, lu, lu)
        for s in payload["data"]["stations"]
    ]
    # stations missing from a later station_information are kept, with their last_seen
    conn.executemany(
        "INSERT INTO stations (station_id,name,address,lat,lon,capacity,info_updated,"
        "first_seen,last_seen) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(station_id) DO UPDATE SET "
        "name=excluded.name, address=excluded.address, lat=excluded.lat, "
        "lon=excluded.lon, capacity=excluded.capacity, info_updated=excluded.info_updated, "
        "last_seen=excluded.last_seen",
        rows,
    )
    conn.execute(
        "INSERT INTO meta (key,value) VALUES ('info_last_updated',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(lu),),
    )
    record_version(conn, "station_information", payload)
    conn.commit()
    print(f"station_information: {len(rows)} stations stored (feed last_updated={lu})")


# Tracked fields: a new status row is written when any of them changes. last_reported is
# stored with the row but does not trigger one (it moves whenever a station reports).
TRACKED = ("bikes", "mech", "elec", "docks", "disabled", "flags", "docks_disabled")
STATUS_COLS = ("last_updated", "station_id") + TRACKED + ("last_reported",)


def row_from_station(s):
    """Tracked fields of one station_status entry, in TRACKED order."""
    mech = elec = 0
    for vt in s.get("vehicle_types_available", []) or []:
        if vt.get("vehicle_type_id") == "mechanical":
            mech = vt.get("count", 0)
        elif vt.get("vehicle_type_id") == "electrical":
            elec = vt.get("count", 0)
    flags = (
        (1 if s.get("is_installed") else 0)
        | ((1 if s.get("is_renting") else 0) << 1)
        | ((1 if s.get("is_returning") else 0) << 2)
    )
    return (
        s["num_bikes_available"], mech, elec,
        s.get("num_docks_available", 0), s.get("num_bikes_disabled", 0), flags,
        s.get("num_docks_disabled"),
    )


def load_last_state(conn):
    """Latest stored tracked fields per station, to detect changes after a restart. Rows from
    before the docks_disabled column hold NULL there, so the first snapshot of the first run
    after the migration writes every station once."""
    cols = ", ".join(f"s.{c}" for c in TRACKED)
    cur = conn.execute(
        f"SELECT s.station_id, {cols} "
        "FROM status s JOIN (SELECT station_id, MAX(last_updated) m FROM status "
        "GROUP BY station_id) t ON s.station_id=t.station_id AND s.last_updated=t.m"
    )
    return {r[0]: tuple(r[1:]) for r in cur}


def store_snapshot(conn, payload, last_state):
    lu = payload["last_updated"]
    stations = payload["data"]["stations"]
    new_rows = []
    for s in stations:
        row = row_from_station(s)
        if last_state.get(s["station_id"]) != row:
            new_rows.append((lu, s["station_id"], *row, s.get("last_reported")))
            last_state[s["station_id"]] = row
    conn.execute(
        "INSERT OR IGNORE INTO polls (last_updated, polled_at, n_stations) VALUES (?,?,?)",
        (lu, int(time.time()), len(stations)),
    )
    conn.executemany(
        f"INSERT OR IGNORE INTO status ({','.join(STATUS_COLS)}) "
        f"VALUES ({','.join('?' * len(STATUS_COLS))})", new_rows
    )
    record_version(conn, "station_status", payload)
    conn.commit()
    return len(new_rows)


HEARTBEAT_STALE = 300  # seconds without heartbeat after which a run counts as dead


def active_run(conn, now):
    """Another collector that wrote a heartbeat recently, or None. On this computer the
    process itself is checked: a run whose process is gone (window closed, end not logged)
    is closed in the run log at once, without waiting for the heartbeat to go stale."""
    row = conn.execute(
        "SELECT run_id, pid, host, mode, started_at, last_heartbeat FROM runs "
        "WHERE ended_at IS NULL AND last_heartbeat >= ? ORDER BY run_id DESC LIMIT 1",
        (now - HEARTBEAT_STALE,)).fetchone()
    if row and row[2] == platform.node() and not pid_alive(row[1]):
        log_run(conn, "UPDATE runs SET ended_at=?, end_reason=? WHERE run_id=?",
                (row[5], "process gone (end not logged)", row[0]))
        return None
    return row


def log_run(conn, sql, params):
    """Run-log writes never stop the collection."""
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid
    except sqlite3.Error as exc:
        print(f"  (run log not updated: {exc})")
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DEFAULT_DB,
                    help="SQLite path (default: %(default)s). Keep it outside Google Drive sync.")
    ap.add_argument("--hours", type=float,
                    help="stop by itself after this many hours (default: run until stopped)")
    ap.add_argument("--contact", default="unset",
                    help="contact string appended to the User-Agent")
    ap.add_argument("--stations-only", action="store_true",
                    help="fetch station_information once and exit")
    ap.add_argument("--lag", type=float, default=4,
                    help="seconds to wait after the expected next last_updated (default 4)")
    ap.add_argument("--allow-parallel", action="store_true",
                    help="skip the one-collector-per-database check")
    args = ap.parse_args()

    ua = f"velov-collector/0.1 (research; contact: {args.contact})"
    conn = connect(args.db)
    if not args.stations_only and not args.allow_parallel:
        other = active_run(conn, time.time())
        if other:
            since = datetime.fromtimestamp(other[4], TZ).strftime("%Y-%m-%d %H:%M")
            raise SystemExit(
                f"Another collector is already writing to {args.db} (run {other[0]}, "
                f"started {since}, pid {other[1]} on {other[2]}). Close that window first, "
                "or wait about 5 minutes if it was closed a moment ago.")
    stations_ok = True
    try:
        update_stations(conn, ua)
    except RuntimeError as exc:
        if args.stations_only:
            raise SystemExit(str(exc))
        print(f"warning: {exc}; station metadata will be retried later")
        stations_ok = False
    if args.stations_only:
        return

    start_ts = time.time()
    end_ts = float("inf") if args.hours is None else start_ts + args.hours * 3600
    mode = "continuous" if args.hours is None else f"{args.hours:g}h"
    run_id = log_run(
        conn,
        "INSERT INTO runs (started_at, planned_start, planned_end, mode, pid, host, contact, "
        "last_heartbeat) VALUES (?,?,?,?,?,?,?,?)",
        (int(time.time()), int(start_ts), None if args.hours is None else int(end_ts),
         mode, os.getpid(), platform.node(), args.contact, int(time.time())))

    def heartbeat():
        if run_id is not None:
            log_run(conn, "UPDATE runs SET last_heartbeat=? WHERE run_id=?",
                    (int(time.time()), run_id))

    # closing the console window sends CTRL_CLOSE_EVENT (SIGBREAK in Python): end like Ctrl+C,
    # so the run log gets ended_at. Sleep, hibernation or a power cut cannot be logged.
    if hasattr(signal, "SIGBREAK"):
        def _closed(signum, frame):
            raise KeyboardInterrupt
        signal.signal(signal.SIGBREAK, _closed)

    end_reason = "finished"
    try:
        if args.hours is None:
            print("collecting until you stop it (Ctrl+C, or close this window)")
        else:
            print(f"collecting until {datetime.fromtimestamp(end_ts, TZ):%Y-%m-%d %H:%M %Z}")

        last_state = load_last_state(conn)
        row = conn.execute("SELECT MAX(last_updated) FROM polls").fetchone()
        last_lu = row[0] or 0
        if last_lu:
            print("last stored snapshot before this run: "
                  f"{datetime.fromtimestamp(last_lu, TZ):%Y-%m-%d %H:%M:%S}; "
                  "the time in between is a gap")
        next_info = time.time() + (24 * 3600 if stations_ok else 300)
        stale = 0

        while time.time() < end_ts:
            heartbeat()
            try:
                payload = fetch_json(STATUS_URL, ua)
            except RuntimeError as exc:
                # network or server outage: keep trying until the end time
                print(f"  {exc}; waiting 60 s before trying again")
                heartbeat()
                time.sleep(60)
                continue
            lu = payload["last_updated"]
            if lu != last_lu:
                try:
                    changed = store_snapshot(conn, payload, last_state)
                except sqlite3.Error as exc:
                    # keep the in-memory state consistent with what is really stored
                    print(f"  database error ({exc}); snapshot {lu} not stored, retrying")
                    conn.rollback()
                    last_state = load_last_state(conn)
                    time.sleep(10)
                    continue
                stamp = datetime.fromtimestamp(lu, TZ).strftime("%Y-%m-%d %H:%M:%S")
                print(f"{stamp}  stations_changed={changed}")
                last_lu = lu
                stale = 0
                sleep_until = lu + 60 + args.lag
                sleep_for = min(75, max(5, sleep_until - time.time()))
            else:
                stale += 1
                sleep_for = min(5 * (1 + stale), 30)
            if time.time() > next_info:
                try:
                    update_stations(conn, ua)
                    next_info = time.time() + 24 * 3600
                except RuntimeError as exc:
                    print(f"  station metadata not updated ({exc}); will retry in 5 min")
                    next_info = time.time() + 300
            time.sleep(sleep_for)
    except KeyboardInterrupt:
        end_reason = "stopped by user"
        print("stopped by user")
    except BaseException as exc:  # unexpected error: leave a trace in the run log
        end_reason = f"error: {exc}"[:200]
        raise
    finally:
        if run_id is not None:
            log_run(conn, "UPDATE runs SET ended_at=?, end_reason=? WHERE run_id=?",
                    (int(time.time()), end_reason, run_id))
    n = conn.execute("SELECT COUNT(*) FROM polls").fetchone()[0]
    print(f"done: {n} snapshots stored in {args.db}")


if __name__ == "__main__":
    main()
