"""Every path and setting used by more than one step lives here."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
REPORTS = ROOT / "reports"
DOCS_DATA = ROOT / "docs" / "data"

# A fixed seed means the same input files always give the same numbers. The City updates its
# counts almost daily, so a later download gives slightly different ones (see reports/data.json).
SEED = 42

# Metres-based map projection for southern Ontario. Latitude/longitude is in
# degrees, so lengths must be measured in this projection instead.
CRS_METRES = 26917
CRS_LATLON = 4326

# Road types that cars can drive on, from most to least important.
ROAD_CLASSES = [
    "Expressway",
    "Ramp",
    "Major Arterial",
    "Minor Arterial",
    "Collector",
    "Local",
]

# The city's guideline in vehicles a day, from its Road Classification System (see CONTRACT.md).
LIMITS = {"Local": 2500, "Collector": 8000}
# Counts before this are shown as old: the street may have changed since.
RECENT_YEAR = 2015
