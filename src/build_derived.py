"""
Builds the derived datasets published in data/derived/ and the coverage figure.

    python src/build_derived.py [--db PATH] [--from "2026-11-05 21:00"] [--to 2026-11-30]

Reads the database in read-only mode (safe while the collector runs). Outputs:

    data/derived/stations.csv          one row per station: id, name, WGS84 position, capacity,
                                       class (main / extra) and why
    data/derived/coverage_hourly.csv   one row per local hour from the first snapshot to the
                                       end of the window: snapshots received, share of the hour
                                       covered
    data/derived/profile_5min.parquet  typical day per station: weekday x 5-minute slot means
                                       of bikes, docks, occupancy, arrivals, departures, share
                                       of time empty / full, and the number of days behind each
    data/derived/manifest.json         window, days used and excluded, thresholds, row counts
    docs/figures/coverage.png          coverage figure (weeks without data collapsed)

Definitions are in docs/data_dictionary.md; thresholds in src/settings.py.
"""
import argparse
import json
import os
import warnings
from datetime import date

import numpy as np
import pandas as pd

import settings as S
import velov_clean as vc
from calendar_fr import holidays, is_weekday_holiday
from velov_db import DEFAULT_DB, DERIVED_DIR, FIGURES_DIR, connect_ro

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def ts(s):
    return int(pd.Timestamp(s, tz=vc.TZ).timestamp())


def local(epoch):
    """Epoch seconds (scalar or array-like) -> Europe/Paris timestamp(s)."""
    if np.ndim(epoch) == 0:
        return pd.Timestamp(int(epoch), unit="s", tz="UTC").tz_convert(vc.TZ)
    return pd.DatetimeIndex(pd.to_datetime(np.asarray(epoch), unit="s", utc=True)).tz_convert(vc.TZ)


# ---------------------------------------------------------------- stations
def build_stations(conn):
    st = vc.station_table(conn).reset_index()
    cols = [c for c in ("first_seen", "last_seen") if c in
            {r[1] for r in conn.execute("PRAGMA table_info(stations)")}]
    if cols:
        extra = pd.read_sql(f"SELECT station_id, {', '.join(cols)} FROM stations", conn)
        st = st.merge(extra, on="station_id", how="left")
    st["capacity"] = st["capacity"].astype("Int64")
    st = st.rename(columns={"cls": "station_class"})
    keep = ["station_id", "name", "address", "lat", "lon", "capacity", "station_class",
            "extra_reason"] + cols
    return st[keep].sort_values("station_id", key=lambda s: s.astype(int))


# ---------------------------------------------------------------- coverage
def build_coverage(conn, t_end):
    polls = np.array([r[0] for r in conn.execute(
        "SELECT last_updated FROM polls WHERE last_updated < ? ORDER BY 1", (t_end,))])
    rows = pd.read_sql("SELECT last_updated, COUNT(*) n FROM status WHERE last_updated < ? "
                       "GROUP BY 1", conn, params=(t_end,))
    t = local(polls)
    first_hour = t[0].floor("h")
    hours = pd.date_range(first_hour, local(t_end - 1).floor("h"), freq="h")
    per_hour = pd.Series(1, index=t.floor("h")).groupby(level=0).sum()
    rows_h = rows.assign(h=local(rows.last_updated).floor("h")).groupby("h").n.sum()
    expected = 3600 / S.FEED_PERIOD_S
    cov = pd.DataFrame({"hour_start_local": hours})
    cov["snapshots"] = per_hour.reindex(hours).fillna(0).astype(int).values
    cov["status_rows"] = rows_h.reindex(hours).fillna(0).astype(int).values
    cov["coverage"] = np.minimum(cov.snapshots / expected, 1).round(3)
    cov["date"] = cov.hour_start_local.dt.strftime("%Y-%m-%d")
    cov["weekday"] = cov.hour_start_local.dt.day_of_week.map(dict(enumerate(WEEKDAYS)))
    cov["hour"] = cov.hour_start_local.dt.hour
    cov["period"] = np.where(cov.hour_start_local < pd.Timestamp(S.PROFILE_START, tz=vc.TZ),
                             "pilot", "continuous")
    cov["hour_start_local"] = cov.hour_start_local.dt.strftime("%Y-%m-%dT%H:%M%z")
    return cov[["hour_start_local", "date", "weekday", "hour", "snapshots", "status_rows",
                "coverage", "period"]]


def plot_coverage(cov, path, total_rows):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap, BoundaryNorm

    c = cov.copy()
    d = pd.to_datetime(c["date"])
    c["week"] = (d - pd.to_timedelta(d.dt.day_of_week, unit="D")).dt.strftime("%Y-%m-%d")
    c["wd"] = d.dt.day_of_week
    weeks = sorted(c.week.unique())
    active = [w for w in weeks if c.loc[c.week == w, "snapshots"].sum() > 0]

    # levels: 0 none, (0, 0.5) low, [0.5, 0.9) partial, [0.9, 1] full
    cmap = ListedColormap(["#ffffff", "#f4a259", "#9cc5e3", "#1f5f8b"])
    norm = BoundaryNorm([-0.5, 0.5, 1.5, 2.5, 3.5], cmap.N)

    def level(x):
        return np.select([x <= 0, x < 0.5, x < 0.9], [0, 1, 2], 3)

    fig, axes = plt.subplots(1, len(active), figsize=(1.25 * len(active) + 1.2, 4.2),
                             sharey=True, squeeze=False)
    axes = axes[0]
    for k, (ax, w) in enumerate(zip(axes, active)):
        grid = np.full((24, 7), np.nan)
        cw = c[c.week == w]
        grid[cw.hour.values, cw.wd.values] = level(cw.coverage.values)
        ax.imshow(np.nan_to_num(grid, nan=-1), cmap=ListedColormap(["#e9e9e9"] + list(cmap.colors)),
                  norm=BoundaryNorm([-1.5, -0.5, 0.5, 1.5, 2.5, 3.5], 5), aspect="auto",
                  interpolation="nearest")
        ax.set_xticks(range(7), [x[0] for x in WEEKDAYS], fontsize=7)
        ax.set_yticks([0, 6, 12, 18, 23], ["00", "06", "12", "18", "23"], fontsize=7)
        pilot = (cw.loc[cw.snapshots > 0, "period"] == "pilot").all()
        ax.set_title(f"week of\n{pd.Timestamp(w):%d %b}" + ("\n(pilot)" if pilot else ""),
                     fontsize=8)
        ax.tick_params(length=0)
        for s in ax.spines.values():
            s.set_visible(False)
        # mark collapsed weeks between this panel and the next
        if k + 1 < len(active):
            skipped = weeks.index(active[k + 1]) - weeks.index(w) - 1
            if skipped:
                ax.annotate(f"{skipped} wk\nno data", xy=(1.0, 0.5), xycoords="axes fraction",
                            xytext=(6, 0), textcoords="offset points", fontsize=6.5,
                            color="#b03a2e", ha="left", va="center", rotation=90)
    axes[0].set_ylabel("hour (Europe/Paris)", fontsize=8)
    from matplotlib.patches import Patch
    handles = [Patch(color="#ffffff", ec="#999", label="no data"),
               Patch(color="#f4a259", label="< 50 % of the hour"),
               Patch(color="#9cc5e3", label="50-90 %"),
               Patch(color="#1f5f8b", label="≥ 90 %"),
               Patch(color="#e9e9e9", label="outside collection span")]
    fig.legend(handles=handles, loc="lower center", ncol=5, fontsize=7, frameon=False)
    n_snap = int(cov.snapshots.sum())
    fig.suptitle(f"Vélo'v GBFS collection coverage: share of each hour with a snapshot "
                 f"({n_snap:,} snapshots, {total_rows:,} station rows)", fontsize=9)
    fig.tight_layout(rect=(0, 0.07, 1, 0.95))
    fig.savefig(path, dpi=160)
    plt.close(fig)


# ---------------------------------------------------------------- profile
def day_slots(g, main_idx):
    """Per 5-minute slot of one day: per-station sums needed for the weekday means."""
    t = g.local
    slot = ((t.hour * 60 + t.minute) // S.SLOT_MINUTES).values
    b, dk = g.bikes[:, main_idx], g.docks[:, main_idx]
    open_ = g.flags[:, main_idx] == vc.FLAGS_OK
    tot = b + dk
    with np.errstate(invalid="ignore", divide="ignore"):
        occ = np.where(tot > 0, b / tot, np.nan)
    empty = (b == 0) | (occ < S.EMPTY_OCC)
    full = (dk == 0) | (occ > S.FULL_OCC)
    d = g.deltas()[:, main_idx]
    cls = g.classes(g.deltas())[:, main_idx]
    user = (cls == vc.MOVE) | (cls == vc.BURST)
    arr = np.where(user & (d > 0), d, 0)
    dep = np.where(user & (d < 0), -d, 0)
    valid_d = ~np.isnan(d)
    rows = []
    for s in np.unique(slot):
        r = slot == s
        if r.sum() < S.MIN_SNAPSHOTS_PER_SLOT:
            continue
        o = open_[r]
        n_open = o.sum(0)
        nd = valid_d[r].sum(0)
        # stations closed during the whole slot give empty means (NaN), dropped later
        with np.errstate(invalid="ignore", divide="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            rows.append(dict(
                slot=s,
                n_snap=np.full(len(main_idx), r.sum()),
                n_open=n_open,
                bikes=np.nanmean(np.where(o, b[r], np.nan), 0),
                docks=np.nanmean(np.where(o, dk[r], np.nan), 0),
                occ=np.nanmean(np.where(o, occ[r], np.nan), 0),
                empty=np.where(n_open > 0, (empty[r] & o).sum(0) / n_open, np.nan),
                full=np.where(n_open > 0, (full[r] & o).sum(0) / n_open, np.nan),
                # flows as a rate per 5 minutes, so slots with a missing minute are not lowered
                arr=np.where(nd > 0, arr[r].sum(0) / nd * S.SLOT_MINUTES, np.nan),
                dep=np.where(nd > 0, dep[r].sum(0) / nd * S.SLOT_MINUTES, np.nan),
            ))
    return rows


def build_profile(conn, t0, t_end, stations):
    main = stations[stations.station_class == "main"].station_id.tolist()
    days = pd.date_range(local(t0).normalize(), local(t_end - 1).normalize(), freq="D")
    used, excluded, parts = [], [], []
    for day in days:
        dd = day.date()
        if is_weekday_holiday(dd):
            excluded.append(dict(date=str(dd), reason=f"public holiday ({holidays(dd.year)[dd]})"))
            continue
        a = max(t0, int(day.timestamp()))
        b = min(t_end, int((day + pd.Timedelta(days=1)).timestamp())) - 1
        try:
            g = vc.load_grid(conn, a, b, stations=main)
        except ValueError:
            excluded.append(dict(date=str(dd), reason="no snapshots"))
            continue
        used.append(str(dd))
        idx = np.arange(len(main))
        for r in day_slots(g, idx):
            parts.append(pd.DataFrame(dict(
                date=str(dd), weekday=dd.weekday(), slot=r["slot"], station_id=main,
                **{k: r[k] for k in ("n_snap", "n_open", "bikes", "docks", "occ", "empty",
                                     "full", "arr", "dep")})))
        print(f"  {dd} ({WEEKDAYS[dd.weekday()]}): {len(g.polls)} snapshots")
    per_day = pd.concat(parts, ignore_index=True)
    per_day = per_day[per_day.n_open > 0]
    agg = per_day.groupby(["weekday", "slot", "station_id"]).agg(
        n_days=("date", "nunique"), n_snapshots=("n_open", "sum"),
        bikes_mean=("bikes", "mean"), docks_mean=("docks", "mean"),
        occupancy_mean=("occ", "mean"),
        share_empty=("empty", "mean"), share_full=("full", "mean"),
        arrivals_per_5min=("arr", "mean"), departures_per_5min=("dep", "mean"),
    ).reset_index()
    agg["weekday"] = agg.weekday.map(dict(enumerate(WEEKDAYS)))
    agg.insert(1, "time_local", (agg.slot * S.SLOT_MINUTES).map(lambda m: f"{m // 60:02d}:{m % 60:02d}"))
    agg = agg.drop(columns="slot")
    for c in ("bikes_mean", "docks_mean", "arrivals_per_5min", "departures_per_5min"):
        agg[c] = agg[c].round(2).astype("float32")
    for c in ("occupancy_mean", "share_empty", "share_full"):
        agg[c] = agg[c].round(3).astype("float32")
    agg["n_days"] = agg.n_days.astype("int16")
    agg["n_snapshots"] = agg.n_snapshots.astype("int32")
    agg["weekday"] = pd.Categorical(agg.weekday, categories=WEEKDAYS, ordered=True)
    agg = agg.sort_values(["weekday", "time_local", "station_id"]).reset_index(drop=True)
    return agg, used, excluded


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--from", dest="start", default=S.PROFILE_START,
                    help="profile start, local time (default: %(default)s)")
    ap.add_argument("--to", help="profile end date, exclusive, local (default: today 00:00, "
                                 "so only complete days)")
    args = ap.parse_args()
    conn = connect_ro(args.db)
    os.makedirs(DERIVED_DIR, exist_ok=True)
    os.makedirs(FIGURES_DIR, exist_ok=True)

    last = conn.execute("SELECT MAX(last_updated) FROM polls").fetchone()[0]
    t_end = ts(args.to) if args.to else int(local(last).normalize().timestamp())
    t0 = ts(args.start)

    stations = build_stations(conn)
    stations.to_csv(os.path.join(DERIVED_DIR, "stations.csv"), index=False)

    cov = build_coverage(conn, t_end)
    cov.to_csv(os.path.join(DERIVED_DIR, "coverage_hourly.csv"), index=False)
    total_rows = conn.execute("SELECT COUNT(*) FROM status WHERE last_updated < ?",
                              (t_end,)).fetchone()[0]
    plot_coverage(cov, os.path.join(FIGURES_DIR, "coverage.png"), total_rows)

    print("profile:")
    prof, used, excluded = build_profile(conn, t0, t_end, stations)
    path = os.path.join(DERIVED_DIR, "profile_5min.parquet")
    prof.to_parquet(path, index=False, compression="zstd")

    days_per_wd = {w: sum(1 for d in used if WEEKDAYS[date.fromisoformat(d).weekday()] == w)
                   for w in WEEKDAYS}
    info_lu = conn.execute("SELECT value FROM meta WHERE key='info_last_updated'").fetchone()
    manifest = dict(
        source="Vélo'v GBFS 2.3, Métropole de Lyon / JCDecaux, Licence Ouverte 2.0",
        source_url="https://download.data.grandlyon.com/files/rdata/jcd_jcdecaux.jcdvelov/gbfs.json",
        built_at=pd.Timestamp.now(tz=vc.TZ).isoformat(timespec="seconds"),
        data_last_snapshot=local(conn.execute(
            "SELECT MAX(last_updated) FROM polls WHERE last_updated < ?", (t_end,)).fetchone()[0]
        ).isoformat(),
        station_information_last_updated=local(int(info_lu[0])).isoformat() if info_lu else None,
        profile_window=dict(start=str(local(t0)), end_exclusive=str(local(t_end))),
        days_used=used, days_per_weekday=days_per_wd, days_excluded=excluded,
        weekdays_without_data=[w for w, n in days_per_wd.items() if n == 0],
        thresholds=dict(empty_occupancy=S.EMPTY_OCC, full_occupancy=S.FULL_OCC,
                        slot_minutes=S.SLOT_MINUTES,
                        min_snapshots_per_slot=S.MIN_SNAPSHOTS_PER_SLOT),
        rows=dict(stations=len(stations), coverage_hourly=len(cov), profile_5min=len(prof)),
        coverage_snapshots=int(cov.snapshots.sum()), coverage_status_rows=int(total_rows),
    )
    with open(os.path.join(DERIVED_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(f"stations {len(stations)}, coverage hours {len(cov)}, profile rows {len(prof)} "
          f"({os.path.getsize(path) / 1e6:.1f} MB); days per weekday {days_per_wd}")


if __name__ == "__main__":
    main()
