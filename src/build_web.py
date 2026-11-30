"""
Pre-computes the JSON files read by the map page (web/). The browser only displays them.

    python src/build_web.py            # reads data/derived/ (run build_derived.py first)

Outputs in web/data/:
    meta.json        stations (main network), thresholds, hourly coverage, build manifest
    wd_<Day>.json    one file per weekday: for each hour 0-23, per-station values aligned with
                     meta.stations, and the potential-network links (estimate)

Per station and hour (arrays aligned with meta.stations; null where no data):
    b, d        mean bikes, mean free docks
    o           mean occupancy, bikes / (bikes + docks)
    a, p        arrivals, departures per hour (user moves, lower bounds)
    e, f        share of open time empty, full (thresholds in settings.py)
    te, tf      change of e and f from this hour to the next (null when the next hour has no data)
    n           days behind the value (max over the hour's 5-minute slots)
Links: [i, j, flow] with i, j indexes into meta.stations, flow = estimated trips per hour.
"""
import json
import os

import numpy as np
import pandas as pd

import settings as S
from velov_db import DERIVED_DIR, REPO_ROOT

WEB_DATA = os.path.join(REPO_ROOT, "web", "data")
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def hourly(profile):
    p = profile.copy()
    p["hour"] = p.time_local.str[:2].astype(int)
    p["weekday"] = p.weekday.astype(str)
    w = p.n_snapshots.astype(float)
    p["e_w"], p["f_w"] = p.share_empty * w, p.share_full * w
    g = p.groupby(["weekday", "hour", "station_id"])
    h = pd.DataFrame({
        "b": g.bikes_mean.mean(), "d": g.docks_mean.mean(), "o": g.occupancy_mean.mean(),
        # slot rates (per 5 min) averaged, times 12: per hour, not lowered by missing slots
        "a": g.arrivals_per_5min.mean() * 60 / S.SLOT_MINUTES,
        "p": g.departures_per_5min.mean() * 60 / S.SLOT_MINUTES,
        "e": g.e_w.sum() / g.n_snapshots.sum(), "f": g.f_w.sum() / g.n_snapshots.sum(),
        "n": g.n_days.max(),
    }).reset_index()
    # trend: same station, next hour (Sunday 23 h -> Monday 0 h)
    nxt = h[["weekday", "hour", "station_id", "e", "f"]].copy()
    wi = nxt.weekday.map({w: i for i, w in enumerate(WEEKDAYS)})
    prev_h = (wi * 24 + nxt.hour - 1) % (7 * 24)
    nxt["weekday"], nxt["hour"] = [WEEKDAYS[x // 24] for x in prev_h], prev_h % 24
    h = h.merge(nxt.rename(columns={"e": "e1", "f": "f1"}), how="left",
                on=["weekday", "hour", "station_id"])
    h["te"], h["tf"] = h.e1 - h.e, h.f1 - h.f
    return h.drop(columns=["e1", "f1"])


def travel_minutes(st):
    lat, lon = np.radians(st.lat.values), np.radians(st.lon.values)
    dlat, dlon = lat[:, None] - lat[None, :], lon[:, None] - lon[None, :]
    a = np.sin(dlat / 2) ** 2 + np.cos(lat[:, None]) * np.cos(lat[None, :]) * np.sin(dlon / 2) ** 2
    km = 2 * 6371.0 * np.arcsin(np.sqrt(a))
    return km * S.DETOUR / S.BIKE_KMH * 60


def links(dep, arr, tmin):
    """Origin-constrained gravity: dep_i spread over j within LINK_MAX_MIN, in proportion to
    arr_j * exp(-t_ij / tau). Returns the LINKS_PER_HOUR largest [i, j, flow]."""
    dep, arr = np.nan_to_num(dep), np.nan_to_num(arr)
    g = arr[None, :] * np.exp(-tmin / S.LINK_TAU_MIN)
    g[(tmin > S.LINK_MAX_MIN) | (tmin <= 0)] = 0
    tot = g.sum(1, keepdims=True)
    flow = np.where(tot > 0, dep[:, None] * g / np.where(tot > 0, tot, 1), 0)
    k = min(S.LINKS_PER_HOUR, int((flow > 0).sum()))
    if k == 0:
        return []
    idx = np.argpartition(flow.ravel(), -k)[-k:]
    i, j = np.unravel_index(idx, flow.shape)
    out = sorted(zip(i.tolist(), j.tolist(), flow[i, j].round(2).tolist()), key=lambda r: -r[2])
    return [list(r) for r in out]


def col(x, nd):
    return [None if pd.isna(v) else round(float(v), nd) for v in x]


def main():
    os.makedirs(WEB_DATA, exist_ok=True)
    st = pd.read_csv(os.path.join(DERIVED_DIR, "stations.csv"), dtype={"station_id": str})
    st = st[st.station_class == "main"].reset_index(drop=True)
    prof = pd.read_parquet(os.path.join(DERIVED_DIR, "profile_5min.parquet"))
    cov = pd.read_csv(os.path.join(DERIVED_DIR, "coverage_hourly.csv"))
    with open(os.path.join(DERIVED_DIR, "manifest.json"), encoding="utf-8") as f:
        manifest = json.load(f)

    h = hourly(prof)
    ids = st.station_id.tolist()
    tmin = travel_minutes(st)

    meta = dict(
        manifest=manifest,
        thresholds=dict(empty=S.EMPTY_OCC, full=S.FULL_OCC, trend=S.TREND_DELTA,
                        min_days_solid=S.MIN_DAYS_SOLID, now_max_age_min=S.NOW_MAX_AGE_MIN),
        links=dict(detour=S.DETOUR, bike_kmh=S.BIKE_KMH, max_min=S.LINK_MAX_MIN,
                   tau_min=S.LINK_TAU_MIN, per_hour=S.LINKS_PER_HOUR),
        stations=dict(id=ids, name=st.name.tolist(), lat=st.lat.round(6).tolist(),
                      lon=st.lon.round(6).tolist(), cap=st.capacity.astype(int).tolist()),
        coverage=dict(date=cov.date.tolist(), hour=cov.hour.tolist(),
                      snapshots=cov.snapshots.tolist(), status_rows=cov.status_rows.tolist(),
                      period=cov.period.tolist()),
    )
    with open(os.path.join(WEB_DATA, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, separators=(",", ":"))

    for wd in WEEKDAYS:
        hours = []
        for hr in range(24):
            x = h[(h.weekday == wd) & (h.hour == hr)].set_index("station_id").reindex(ids)
            if x.n.notna().sum() == 0:
                hours.append(None)
                continue
            hours.append(dict(
                b=col(x.b, 1), d=col(x.d, 1), o=col(x.o, 3), a=col(x.a, 2), p=col(x.p, 2),
                e=col(x.e, 3), f=col(x.f, 3), te=col(x.te, 3), tf=col(x.tf, 3),
                n=[None if pd.isna(v) else int(v) for v in x.n],
                links=links(x.p.values, x.a.values, tmin)))
        out = dict(weekday=wd, days=manifest["days_per_weekday"].get(wd, 0), hours=hours)
        path = os.path.join(WEB_DATA, f"wd_{wd}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, separators=(",", ":"))
        print(f"{wd}: {sum(1 for x in hours if x)} hours with data, "
              f"{os.path.getsize(path) / 1e3:.0f} kB")


if __name__ == "__main__":
    main()
