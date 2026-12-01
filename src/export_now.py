"""
Writes web/data/now.json: the latest state of every station in the collection database, for
map 3. The page uses it when it is younger than NOW_MAX_AGE_MIN (src/settings.py) and reads
the live GBFS feed otherwise, so on a site without a running collector the page still works.

    python src/export_now.py [--db PATH] [--every 60]     # --every: repeat every N seconds
"""
import argparse
import json
import os
import time

from velov_db import DEFAULT_DB, REPO_ROOT, connect_ro

OUT = os.path.join(REPO_ROOT, "web", "data", "now.json")


def export(db):
    conn = connect_ro(db)
    try:
        lu = conn.execute("SELECT MAX(last_updated) FROM polls").fetchone()[0]
        rows = conn.execute(
            "SELECT s.station_id, s.bikes, s.docks, s.flags FROM status s JOIN "
            "(SELECT station_id, MAX(last_updated) m FROM status GROUP BY station_id) t "
            "ON s.station_id = t.station_id AND s.last_updated = t.m").fetchall()
    finally:
        conn.close()
    data = dict(last_updated=lu, stations={r[0]: [r[1], r[2], r[3]] for r in rows})
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    os.replace(tmp, OUT)
    return lu, len(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--every", type=float, help="repeat every N seconds until stopped")
    args = ap.parse_args()
    while True:
        lu, n = export(args.db)
        print(f"now.json: {n} stations, snapshot {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(lu))}")
        if not args.every:
            break
        time.sleep(args.every)


if __name__ == "__main__":
    main()
