"""Shared helpers: feed URLs, SQLite schema and migrations, connections, timezone.

Database location, in order of precedence: the --db flag of each script, the environment
variable VELOV_DB, then <repo>/data/velov.sqlite (ignored by git). Keep the database outside
any cloud-synced folder: sync clients lock or copy SQLite files mid-write.
"""
import os
import sqlite3
import sys

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SRC_DIR)
DATA_DIR = os.path.join(REPO_ROOT, "data")
DERIVED_DIR = os.path.join(DATA_DIR, "derived")
FIGURES_DIR = os.path.join(REPO_ROOT, "docs", "figures")
DEFAULT_DB = os.environ.get("VELOV_DB", os.path.join(DATA_DIR, "velov.sqlite"))

# GBFS 2.3 feed of the Métropole de Lyon open-data portal (Vélo'v, JCDecaux).
BASE_URL = "https://download.data.grandlyon.com/files/rdata/jcd_jcdecaux.jcdvelov/"
STATUS_URL = BASE_URL + "station_status.json"
INFO_URL = BASE_URL + "station_information.json"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS stations (
    station_id   TEXT PRIMARY KEY,
    name         TEXT,
    address      TEXT,
    lat          REAL,
    lon          REAL,
    capacity     INTEGER,
    info_updated INTEGER
);
-- one row per distinct feed snapshot (feed-level last_updated, epoch seconds UTC)
CREATE TABLE IF NOT EXISTS polls (
    last_updated INTEGER PRIMARY KEY,
    polled_at    INTEGER,
    n_stations   INTEGER
);
-- one row per station and snapshot in which any tracked field changed
CREATE TABLE IF NOT EXISTS status (
    last_updated INTEGER,
    station_id   TEXT,
    bikes        INTEGER,   -- num_bikes_available
    mech         INTEGER,   -- vehicle_types_available: mechanical
    elec         INTEGER,   -- vehicle_types_available: electrical
    docks        INTEGER,   -- num_docks_available
    disabled     INTEGER,   -- num_bikes_disabled
    flags        INTEGER,   -- bit0 is_installed, bit1 is_renting, bit2 is_returning
    PRIMARY KEY (last_updated, station_id)
);
CREATE INDEX IF NOT EXISTS status_station_idx ON status (station_id, last_updated);
-- one row per collector run
CREATE TABLE IF NOT EXISTS runs (
    run_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at     INTEGER,
    planned_start  INTEGER,
    planned_end    INTEGER,   -- NULL: runs until stopped
    mode           TEXT,
    pid            INTEGER,
    host           TEXT,
    contact        TEXT,
    last_heartbeat INTEGER,
    ended_at       INTEGER,
    end_reason     TEXT
);
"""

# Columns added after the first collection runs (2026-11-30). Rows written before a column
# existed hold NULL in it. Migrations only add columns, so older readers keep working.
MIGRATIONS = [
    ("status", "docks_disabled", "INTEGER"),   # num_docks_disabled
    ("status", "last_reported", "INTEGER"),    # station-level last_reported, epoch s UTC
    ("stations", "first_seen", "INTEGER"),     # first station_information listing the station
    ("stations", "last_seen", "INTEGER"),      # latest station_information listing it
]

FLAGS_OPERATIONAL = 0b111  # installed + renting + returning


def get_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Paris")
    except Exception:
        sys.exit("Timezone database not found. Run:  pip install tzdata")


def pid_alive(pid):
    """True if a Python process with this pid runs on this computer (Windows tasklist). On
    other systems, or if the check fails, True, so callers fall back to the heartbeat."""
    if not pid or os.name != "nt":
        return True
    import subprocess
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/NH", "/FO", "CSV"],
                             capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    return f'"{int(pid)}"' in out and "python" in out.lower()


def connect_ro(path):
    """Read-only connection (SQLite URI mode=ro). Never creates the file or changes the
    schema; safe while the collector is writing (WAL)."""
    import pathlib
    if not os.path.isfile(path):
        raise FileNotFoundError(f"database not found: {path}")
    uri = pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=60)


def migrate(conn):
    """Add the MIGRATIONS columns that are missing. Returns the list of columns added."""
    added = []
    for table, col, typ in MIGRATIONS:
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            added.append(f"{table}.{col}")
    conn.commit()
    return added


def connect(path):
    """Read-write connection used by the collector: creates the file and schema if needed,
    applies the column migrations, WAL journal so readers do not block the writer."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(path, timeout=60)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    migrate(conn)
    return conn
