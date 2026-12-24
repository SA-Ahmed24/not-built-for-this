"""Fetch the raw City of Toronto files. Files already on disk are not fetched again."""

import json
import shutil
import ssl
import urllib.request
from datetime import date

import certifi

from notbuilt.config import RAW, REPORTS

CKAN = "https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action/package_show?id="

# local file name -> (CKAN package, resource name). Looked up by name so that
# a new upload by the City does not leave us with a dead link.
FILES = {
    "centreline.csv": ("toronto-centreline-tcl", "Centreline - Version 2 - 4326.csv"),
    "midblock_counts.csv": (
        "traffic-volumes-midblock-vehicle-speed-volume-and-classification-counts",
        "svc_most_recent_summary_data.csv",
    ),
    # Every past street count, not only the latest: shows how well two city counts agree.
    "midblock_history.csv": (
        "traffic-volumes-midblock-vehicle-speed-volume-and-classification-counts",
        "svc_summary_data.csv",
    ),
    # Cars turning at each intersection in 15-minute steps, about 150 MB together.
    "intersections_2010s.csv": (
        "traffic-volumes-at-intersections-for-all-modes",
        "tmc_raw_data_2010_2019.csv",
    ),
    "intersections_2020s.csv": (
        "traffic-volumes-at-intersections-for-all-modes",
        "tmc_raw_data_2020_2029.csv",
    ),
    "neighbourhoods.geojson": ("neighbourhoods", "Neighbourhoods - 4326.geojson"),
    # The 140 areas used before 2022. Needed to move the jobs figures to the 158 areas.
    "neighbourhoods_140.geojson": (
        "neighbourhoods",
        "Neighbourhoods - historical 140 - 4326.geojson",
    ),
    "census_profiles.xlsx": ("neighbourhood-profiles", "neighbourhood-profiles-2021-158-model"),
    "jobs_2011.xlsx": ("wellbeing-toronto-economics", "wellbeing-toronto-economics"),
    # Real Uber and Lyft trips between the 25 wards: the check on where our drivers go.
    "rides_2025.zip": ("private-transportation-companies-summary-and-trip-data", "trips_2025.zip"),
    "wards.geojson": ("city-wards", "City Wards Data - 4326.geojson"),
}


def fetch(url, timeout):
    """Open a web address, checking the certificate against certifi's list.

    Python from python.org on a Mac ships without root certificates, so the default fails.
    """
    context = ssl.create_default_context(cafile=certifi.where())
    return urllib.request.urlopen(url, timeout=timeout, context=context)


def resource_url(package, resource_name):
    """Ask the open data portal where the named file lives today."""
    with fetch(CKAN + package, 60) as reply:
        resources = json.load(reply)["result"]["resources"]
    for resource in resources:
        if resource["name"] == resource_name:
            return resource["url"]
    raise LookupError(f"{package} has no resource called {resource_name!r}")


def download(url, target):
    """Write to a temporary name first, so a dropped connection leaves no half file."""
    part = target.with_name(target.name + ".part")
    with fetch(url, 300) as reply, open(part, "wb") as out:
        shutil.copyfileobj(reply, out)
    part.replace(target)


def record_dates():
    """Save the day each file was fetched: the City changes the counts almost daily."""
    days = {name: date.fromtimestamp((RAW / name).stat().st_mtime).isoformat() for name in FILES}
    report = {"counts_downloaded": days["midblock_counts.csv"], "files": days}
    (REPORTS / "data.json").write_text(json.dumps(report, indent=1))


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    for file_name, (package, resource_name) in FILES.items():
        target = RAW / file_name
        if target.exists():
            print(f"have    {file_name}")
            continue
        download(resource_url(package, resource_name), target)
        print(f"fetched {file_name} ({target.stat().st_size / 1e6:.1f} MB)")
    record_dates()


if __name__ == "__main__":
    main()
