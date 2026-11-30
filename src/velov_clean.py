"""
Cleaning layer between the raw database and every analysis or map. Read-only: the database
keeps the feed exactly as received; the rules below are applied when the data is loaded.

    from velov_clean import load_grid, station_table
    g = load_grid(conn, t0, t1)        # dense poll x station matrices, cleaned, with QA masks

Rules (each one counted in g.qa)
    extra stations   kept in the data, left out of the main analysis (station_table):
                     no name or capacity 0, outside the Lyon area, event stations,
                     the Vélo'v workshop (555)
    glitch           the feed's one-minute dropout: a station's state jumps and one snapshot
                     later comes back to exactly the previous bikes, docks, mechanical and
                     electrical counts, with a jump of 4 bikes or more, or docks falling to 0
                     (from 3 or more) for that one snapshot. A real move rarely restores the
                     same mechanical/electrical mix. Longer form: a run of up to 15
                     snapshots in a "dropout" state (bikes + free docks <= 3) entered
                     by a sudden fall and left close (+-2) to the value before it. Seen every
                     night at about 03:15-03:19 (12-22 stations per night), and the cause of
                     most negative mechanical counts. Third form: the station total
                     (bikes + free docks + disabled) falls by 4 or more for up to 15 snapshots
                     and comes back within +-2, bikes within +-3 (seen in daytime too, e.g.
                     Part-Dieu 6 Nov 16:47, 31 -> 2 -> 28 bikes). The snapshots take the state before the
                     glitch and no movement is counted inside it.
    split invalid    mech < 0, elec < 0 or elec > bikes. The feed derives mechanical as
                     total minus electrical, so the electrical count is wrong in those rows.
                     bikes stays valid; mech and elec are set to NaN for that row.
    closed           flags != 7 (not installed, not renting or not returning)
Movement classes for a change d between consecutive snapshots of one station
    move             |d| <= 3
    burst            4 <= |d| <= 9 between 06:00 and 23:59: a group taking or returning
                     bikes together is the usual reading (follows the demand profile)
    operator         |d| >= 10, or |d| >= 4 between 00:00 and 05:59, or the workshop
                     station: van rebalancing or maintenance is the likely reading
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

FLAGS_OK = 7
TZ = "Europe/Paris"
LYON_BBOX = (45.55, 46.00, 4.60, 5.20)   # lat_min, lat_max, lon_min, lon_max
WORKSHOP = {"555"}
GLITCH_MIN_JUMP = 4
GLITCH_MIN_DOCKS = 3
DROPOUT_TOTAL = 3          # "dropout" state: bikes + free docks at most this (a working station shows ~its capacity)
DROPOUT_MAX = 15           # longest dropout run replaced, in snapshots
TOTAL_DROP = 4             # fall of bikes + docks + disabled that marks a transient total drop
MAX_GAP_S = 150            # longer interval between snapshots = collection gap
BURST_MIN, OPERATOR_MIN = 4, 10
NIGHT_HOURS = range(0, 6)
MOVE, BURST, OPERATOR = 0, 1, 2
CLASS_NAMES = {MOVE: "move", BURST: "burst", OPERATOR: "operator"}


def station_table(conn):
    """All stations with class 'main' or 'extra' and the reason for 'extra'."""
    s = pd.read_sql("SELECT station_id, name, address, lat, lon, capacity FROM stations", conn)
    lat0, lat1, lon0, lon1 = LYON_BBOX
    reasons = []
    for r in s.itertuples():
        why = []
        if not (r.name or "").strip() or not r.capacity:
            why.append("no name or capacity 0")
        if not (lat0 <= (r.lat or 0) <= lat1 and lon0 <= (r.lon or 0) <= lon1):
            why.append("outside the Lyon area")
        if "nementielle" in (r.address or "").lower() or "stower" in (r.name or "").lower():
            why.append("event station")
        if r.station_id in WORKSHOP:
            why.append("workshop")
        reasons.append("; ".join(why))
    s["extra_reason"] = reasons
    s["cls"] = np.where(s.extra_reason == "", "main", "extra")
    return s.set_index("station_id")


@dataclass
class Grid:
    polls: np.ndarray          # epoch seconds of each snapshot in the window
    seg: np.ndarray            # segment id per snapshot (a new id after each collection gap)
    stations: list
    bikes: np.ndarray          # (polls, stations) float, NaN before a station's first record
    docks: np.ndarray
    disabled: np.ndarray
    mech: np.ndarray           # NaN where the split is invalid
    elec: np.ndarray
    flags: np.ndarray
    glitch: np.ndarray         # bool, snapshot replaced by the previous state
    split_invalid: np.ndarray  # bool
    qa: dict = field(default_factory=dict)

    @property
    def local(self):
        return pd.to_datetime(self.polls, unit="s", utc=True).tz_convert(TZ)

    def deltas(self):
        """Bike change per snapshot and station; NaN across gaps or where a side is closed."""
        d = np.full(self.bikes.shape, np.nan)
        same = (self.seg[1:] == self.seg[:-1])[:, None]
        ok = (self.flags[1:] == FLAGS_OK) & (self.flags[:-1] == FLAGS_OK) & same
        d[1:] = np.where(ok, self.bikes[1:] - self.bikes[:-1], np.nan)
        return d

    def classes(self, d=None):
        """MOVE / BURST / OPERATOR per non-zero change (-1 elsewhere)."""
        d = self.deltas() if d is None else d
        a = np.abs(d)
        hour = self.local.hour.values[:, None]
        night = np.isin(hour, list(NIGHT_HOURS))
        c = np.full(d.shape, -1, dtype=np.int8)
        nz = np.nan_to_num(a) > 0
        c[nz] = MOVE
        c[nz & (a >= BURST_MIN)] = BURST
        op = nz & ((a >= OPERATOR_MIN) | ((a >= BURST_MIN) & night))
        ws = np.array([s in WORKSHOP for s in self.stations])[None, :]
        op |= nz & ws
        c[op] = OPERATOR
        return c


def _seed(conn, t0):
    return pd.read_sql(
        "SELECT s.* FROM status s JOIN (SELECT station_id, MAX(last_updated) m FROM status "
        "WHERE last_updated < ? GROUP BY station_id) t "
        "ON s.station_id = t.station_id AND s.last_updated = t.m", conn, params=(int(t0),))


def load_grid(conn, t0, t1, stations=None):
    """Snapshots with t0 <= last_updated <= t1, state forward-filled per station, cleaned."""
    polls = np.array([r[0] for r in conn.execute(
        "SELECT last_updated FROM polls WHERE last_updated BETWEEN ? AND ? ORDER BY 1",
        (int(t0), int(t1)))])
    if len(polls) == 0:
        raise ValueError("no snapshots in the window")
    seg = np.r_[0, np.cumsum(np.diff(polls) > MAX_GAP_S)]
    st = pd.read_sql("SELECT * FROM status WHERE last_updated BETWEEN ? AND ?", conn,
                     params=(int(t0), int(t1)))
    seed = _seed(conn, t0)
    if stations is None:
        stations = sorted(set(st.station_id) | set(seed.station_id))
    col = {s: i for i, s in enumerate(stations)}
    row = {t: i for i, t in enumerate(polls)}
    n, m = len(polls), len(stations)
    out = {}
    for k in ("bikes", "docks", "disabled", "mech", "elec", "flags"):
        a = np.full((n, m), np.nan)
        sd = seed[seed.station_id.isin(col)]
        a[0, [col[s] for s in sd.station_id]] = sd[k].values
        x = st[st.station_id.isin(col) & st.last_updated.isin(row)]
        a[[row[t] for t in x.last_updated], [col[s] for s in x.station_id]] = x[k].values
        out[k] = pd.DataFrame(a).ffill().to_numpy(copy=True)  # writable under pandas 3
    raw_rows = st[st.station_id.isin(col)]

    # glitch: A-B-A within consecutive snapshots of one segment
    b, dk = out["bikes"], out["docks"]
    glitch = np.zeros((n, m), bool)
    if n >= 3:
        cons = ((seg[1:-1] == seg[:-2]) & (seg[2:] == seg[1:-1]))[:, None]
        me, el = out["mech"], out["elec"]
        back = ((b[2:] == b[:-2]) & (dk[2:] == dk[:-2]) & (me[2:] == me[:-2])
                & (el[2:] == el[:-2]))
        jump = np.abs(b[1:-1] - b[:-2]) >= GLITCH_MIN_JUMP
        dock0 = (dk[1:-1] == 0) & (np.abs(dk[1:-1] - dk[:-2]) >= GLITCH_MIN_DOCKS)
        glitch[1:-1] = cons & back & (jump | dock0)
    for k in out:
        a = out[k]
        a[1:][glitch[1:]] = a[:-1][glitch[1:]]

    # glitch, longer form: a run of "dropout" snapshots (bikes + free docks <= 3, which a
    # working station of normal size cannot show) entered by a sudden fall and left within
    # DROPOUT_MAX snapshots close to the value before it. The run takes the state before it.
    b, dk = out["bikes"], out["docks"]
    total_cells = [0]
    drop = (b + dk) <= DROPOUT_TOTAL
    for j in np.flatnonzero(drop.any(0)):
        i = 1
        col_d = drop[:, j]
        while i < n:
            if not col_d[i] or col_d[i - 1]:
                i += 1
                continue
            e = i
            while e < n and col_d[e] and seg[e] == seg[i]:
                e += 1
            pre = i - 1
            ok = (seg[pre] == seg[i] and e < n and seg[e] == seg[i] and e - i <= DROPOUT_MAX
                  and (b[pre, j] - b[i, j] >= GLITCH_MIN_DOCKS or dk[pre, j] >= GLITCH_MIN_DOCKS)
                  and b[pre, j] + dk[pre, j] > 2 * DROPOUT_TOTAL and abs(b[e, j] - b[pre, j]) <= 2)
            if ok:
                glitch[i:e, j] = True
                for k in out:
                    out[k][i:e, j] = out[k][pre, j]
            i = e + 1

    # glitch, third form: the station total (bikes + free docks + disabled bikes, close to the
    # capacity in a working station) falls by TOTAL_DROP or more for at most DROPOUT_MAX snapshots
    # and comes back within +-2 of the value before, with the bikes back within +-3 too. Docks do
    # not vanish and reappear; the bikes condition keeps real departures whose free docks the
    # feed reports a few minutes late (bikes fall, docks follow: the total dips but bikes do not return).
    b, dk, ds = out["bikes"], out["docks"], out["disabled"]
    T = b + dk + ds
    low = np.zeros((n, m), bool)
    low[1:] = (T[:-1] - T[1:]) >= TOTAL_DROP
    for j in np.flatnonzero(low.any(0)):
        for i in np.flatnonzero(low[:, j]):
            if glitch[i, j]:
                continue
            pre = i - 1
            ref = T[pre, j]
            e = i
            while e < n and e - i < DROPOUT_MAX and ref - T[e, j] >= TOTAL_DROP and seg[e] == seg[pre]:
                e += 1
            if (e < n and seg[e] == seg[pre] and e > i and abs(T[e, j] - ref) <= 2
                    and abs(b[e, j] - b[pre, j]) <= 3):
                glitch[i:e, j] = True
                total_cells[0] += e - i
                for k in out:
                    out[k][i:e, j] = out[k][pre, j]

    bad =(out["mech"] < 0) | (out["elec"] < 0) | (out["elec"] > out["bikes"])
    out["mech"] = np.where(bad, np.nan, out["mech"])
    out["elec"] = np.where(bad, np.nan, out["elec"])

    qa = dict(
        snapshots=int(n), stations=int(m), segments=int(seg[-1] + 1),
        glitch_cells=int(glitch.sum()), glitch_total_drop_cells=int(total_cells[0]),
        glitch_hours=pd.Series(pd.to_datetime(polls[glitch.any(1)], unit="s", utc=True)
                               .tz_convert(TZ).hour).value_counts().sort_index().to_dict(),
        split_invalid_rows=int(((raw_rows.mech < 0) | (raw_rows.elec < 0)
                                | (raw_rows.elec > raw_rows.bikes)).sum()),
    )
    return Grid(polls, seg, list(stations), out["bikes"], out["docks"], out["disabled"],
                out["mech"], out["elec"], out["flags"], glitch, bad, qa)

