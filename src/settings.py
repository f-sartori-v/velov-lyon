"""Parameters shared by the derived datasets and the maps. Change them here, not in the scripts."""

# Stress classes, on occupancy = bikes / (bikes + free docks), for an open station
EMPTY_OCC = 0.10      # empty: 0 bikes, or occupancy below this
FULL_OCC = 0.90       # full: 0 free docks, or occupancy above this

# Profile window: the validated continuous collection starts with run 4 (2026-11-05 20:49).
# The October 2026 days were a pilot (several restarts, 168 h runs) and stay out by default.
PROFILE_START = "2026-11-05 21:00"

SLOT_MINUTES = 5                     # profile resolution: 12 points per hour
MIN_SNAPSHOTS_PER_SLOT = 3           # a day counts for a slot with at least this many snapshots

# Expected interval between snapshots of the feed (it publishes a new last_updated every 60 s)
FEED_PERIOD_S = 60
