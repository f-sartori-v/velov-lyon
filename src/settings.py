"""Parameters shared by the derived datasets and the maps. Change them here, not in the scripts."""

# Stress classes, on occupancy = bikes / (bikes + free docks), for an open station
EMPTY_OCC = 0.10      # empty: 0 bikes, or occupancy below this
FULL_OCC = 0.90       # full: 0 free docks, or occupancy above this

# Profile window start: the first collection day. The October 2026 days come from short pilot
# runs; their hours with snapshots are used like any other (each value carries its day count).
PROFILE_START = "2026-10-15 00:00"

# Start of the first continuous run (run 4); earlier days are labelled "pilot" in the coverage
CONTINUOUS_START = "2026-11-05 20:49"

SLOT_MINUTES = 5                     # profile resolution: 12 points per hour
MIN_SNAPSHOTS_PER_SLOT = 3           # a day counts for a slot with at least this many snapshots

# Expected interval between snapshots of the feed (it publishes a new last_updated every 60 s)
FEED_PERIOD_S = 60

# Map 2: a station is "emptying" (or "filling") at hour h when its share of time empty (full)
# rises by at least this much from hour h to hour h + 1 in the weekday profile
TREND_DELTA = 0.20
# Map 2: values resting on fewer days than this are drawn faded
MIN_DAYS_SOLID = 2

# Map 3: the local database snapshot is used when younger than this, else the live feed
NOW_MAX_AGE_MIN = 10
