"""
Checks the collector's storage rules offline (no network): schema migration of a database
created before 2026-11-30, change detection, last_reported stored without triggering rows,
station first_seen / last_seen, and the feed-version log.

    python tests/test_collector.py
"""
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
import collector as col  # noqa: E402
from velov_db import connect  # noqa: E402

OLD_STATUS = """CREATE TABLE status (last_updated INTEGER, station_id TEXT, bikes INTEGER,
    mech INTEGER, elec INTEGER, docks INTEGER, disabled INTEGER, flags INTEGER,
    PRIMARY KEY (last_updated, station_id))"""


def station(sid, bikes, docks, last_reported, elec=0, renting=True, docks_disabled=0):
    return {"station_id": sid, "num_bikes_available": bikes, "num_docks_available": docks,
            "num_bikes_disabled": 0, "num_docks_disabled": docks_disabled,
            "is_installed": True, "is_renting": renting, "is_returning": True,
            "last_reported": last_reported,
            "vehicle_types_available": [{"vehicle_type_id": "mechanical", "count": bikes - elec},
                                        {"vehicle_type_id": "electrical", "count": elec}]}


def payload(lu, stations, version="2.3"):
    return {"last_updated": lu, "version": version, "data": {"stations": stations}}


def main():
    path = os.path.join(tempfile.mkdtemp(prefix="velov_col_"), "t.sqlite")
    # a database in the schema used before 2026-11-30, with one stored row
    old = sqlite3.connect(path)
    old.execute(OLD_STATUS)
    old.execute("INSERT INTO status VALUES (100, 'A', 5, 5, 0, 5, 0, 7)")
    old.commit()
    old.close()

    conn = connect(path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(status)")}
    assert {"docks_disabled", "last_reported"} <= cols, cols
    assert conn.execute("SELECT docks_disabled FROM status").fetchone()[0] is None

    state = col.load_last_state(conn)
    # same counts as the old row, but docks_disabled was unknown (NULL): written once
    assert col.store_snapshot(conn, payload(160, [station("A", 5, 5, 150)]), state) == 1
    # only last_reported moves: no new row
    assert col.store_snapshot(conn, payload(220, [station("A", 5, 5, 210)]), state) == 0
    # a bike leaves: new row, carrying the station's last_reported
    assert col.store_snapshot(conn, payload(280, [station("A", 4, 6, 275)]), state) == 1
    assert conn.execute("SELECT bikes, docks, last_reported FROM status WHERE last_updated=280"
                        ).fetchone() == (4, 6, 275)
    # station closes for renting: flags change -> row; flags bits 101 = 5
    assert col.store_snapshot(conn, payload(340, [station("A", 4, 6, 330, renting=False)]), state) == 1
    assert conn.execute("SELECT flags FROM status WHERE last_updated=340").fetchone()[0] == 5
    assert conn.execute("SELECT COUNT(*) FROM polls").fetchone()[0] == 4

    # feed version change is logged
    col.store_snapshot(conn, payload(400, [station("A", 4, 6, 330, renting=False)], "3.0"), state)
    meta = dict(conn.execute("SELECT key, value FROM meta"))
    assert meta["station_status_version"] == "3.0"
    assert meta["station_status_version_log"] == "2.3@160,3.0@400", meta

    # restart: the state reloaded from the database matches what is in memory
    assert col.load_last_state(conn) == state

    # station_information: first_seen kept, last_seen moves, missing stations kept
    info = {"last_updated": 1000, "version": "2.3", "data": {"stations": [
        {"station_id": "A", "name": "A", "address": "", "lat": 45.7, "lon": 4.8, "capacity": 10},
        {"station_id": "B", "name": "B", "address": "", "lat": 45.7, "lon": 4.8, "capacity": 12}]}}
    col.fetch_json = lambda url, ua: info
    col.update_stations(conn, "test")
    info["last_updated"] = 2000
    info["data"]["stations"] = info["data"]["stations"][:1]
    col.update_stations(conn, "test")
    seen = {r[0]: r[1:] for r in conn.execute("SELECT station_id, first_seen, last_seen FROM stations")}
    assert seen == {"A": (1000, 2000), "B": (1000, 1000)}, seen
    print("collector: migration, change detection, last_reported, flags, versions, first/last seen: ok")


if __name__ == "__main__":
    main()
