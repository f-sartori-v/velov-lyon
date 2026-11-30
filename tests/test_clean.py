"""
Checks velov_clean.py on a hand-built database where every expected value is written out.

    python tests/test_clean.py
"""
import os
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import velov_clean as vc  # noqa: E402
from velov_db import connect  # noqa: E402

T0 = 1_793_966_400            # 2026-11-06 12:00 Lyon time (midday: no night rule)


def make_db(path):
    c = connect(path)
    c.executemany("INSERT INTO stations (station_id,name,address,lat,lon,capacity,info_updated) VALUES (?,?,?,?,?,?,?)", [
        ("100", "A", "", 45.76, 4.84, 20, 0),
        ("200", "B", "", 45.75, 4.85, 20, 0),
        ("202", "FAR", "", 48.80, 1.95, 10, 0),          # outside Lyon -> extra
        ("300", "C", "", 45.77, 4.83, 30, 0),
    ])
    polls = [T0 + 60 * i for i in range(12)] + [T0 + 60 * 20]   # gap before the last one
    c.executemany("INSERT INTO polls VALUES (?,?,?)", [(t, t + 4, 3) for t in polls])
    # rows: (minute, station, bikes, mech, elec, docks, disabled, flags)
    rows = [
        (0, "100", 10, 6, 4, 10, 0, 7), (0, "200", 10, 5, 5, 10, 0, 7), (0, "202", 5, 5, 0, 5, 0, 7),
        (1, "100", 11, 7, 4, 9, 0, 7),                    # move +1
        (2, "100", 1, -3, 4, 0, 0, 7),                    # dropout (b+d=1) ...
        (3, "100", 1, -3, 4, 0, 0, 7),                    # ... same row repeated is not stored,
        (4, "100", 11, 7, 4, 9, 0, 7),                    # back after 2 snapshots -> glitch
        (2, "200", 16, 11, 5, 4, 0, 7),                   # +6 A-B-A with same mix -> glitch
        (3, "200", 10, 5, 5, 10, 0, 7),
        (5, "200", 15, 8, 7, 5, 0, 7),                    # +5 burst (midday)
        (6, "200", 4, 2, 2, 16, 0, 7),                    # -11 operator
        (7, "200", 4, -1, 5, 16, 0, 7),                   # split invalid, bikes unchanged
        (8, "200", 4, 2, 2, 16, 0, 5),                    # closed (not renting)
        (12, "200", 9, 6, 3, 11, 0, 7),                   # after the gap: no delta counted
        (0, "300", 20, 20, 0, 10, 0, 7),
        (5, "300", 12, 12, 0, 10, 0, 7),                  # total 30 -> 22 ...
        (6, "300", 19, 19, 0, 11, 0, 7),                  # ... back to 30, bikes back (+-3): total-drop glitch
        (8, "300", 14, 14, 0, 11, 0, 7),                  # 5 bikes leave, docks reported late (total 25) ...
        (9, "300", 14, 14, 0, 16, 0, 7),                  # ... docks catch up, bikes do not return: real
    ]
    c.executemany("INSERT INTO status (last_updated,station_id,bikes,mech,elec,docks,disabled,flags) VALUES (?,?,?,?,?,?,?,?)",
                  [(polls[m] if m < 12 else polls[-1], s, *r) for m, s, *r in rows
                   if not (m == 3 and s == "100")])
    c.commit()
    return c, polls


def main():
    tmp = tempfile.mkdtemp(prefix="velov_clean_")
    conn, polls = make_db(os.path.join(tmp, "t.sqlite"))
    st = vc.station_table(conn)
    assert st.loc["202", "cls"] == "extra" and st.loc["100", "cls"] == "main"
    g = vc.load_grid(conn, polls[0], polls[-1])
    a, b = g.stations.index("100"), g.stations.index("200")
    assert list(g.bikes[:, a][:5]) == [10, 11, 11, 11, 11], g.bikes[:, a]
    assert g.glitch[2, a] and g.glitch[3, a] and not g.glitch[4, a]
    assert g.bikes[2, b] == 10 and g.glitch[2, b]
    assert np.isnan(g.mech[7, b]) and g.bikes[7, b] == 4 and g.split_invalid[7, b]
    d = g.deltas()
    assert d[1, a] == 1 and np.nansum(np.abs(d[2:5, a])) == 0
    assert d[5, b] == 5 and d[6, b] == -11
    assert np.isnan(d[8, b]), "closed side -> no delta"
    assert np.isnan(d[12, b]), "change across the gap -> no delta"
    cls = g.classes(d)
    assert cls[1, a] == vc.MOVE and cls[5, b] == vc.BURST and cls[6, b] == vc.OPERATOR
    c = g.stations.index("300")
    assert g.glitch[5, c] and g.bikes[5, c] == 20 and d[6, c] == -1, (g.bikes[:, c], d[:, c])
    assert not g.glitch[8, c] and d[8, c] == -5, "real departures with late docks are kept"
    assert g.qa["segments"] == 2 and g.qa["glitch_cells"] == 4 and g.qa["glitch_total_drop_cells"] == 1, g.qa
    print("velov_clean: extra stations, glitch (A-B-A, dropout, total drop), split invalid, closed, gaps, classes: ok")


if __name__ == "__main__":
    main()
