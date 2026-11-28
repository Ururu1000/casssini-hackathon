"""Build measured Sentinel-2 NDVI time series for event and control footprints."""

import argparse
import calendar
import csv
import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode

import numpy as np
import rasterio
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from halsteren_ndvi import SEARCH_URL, reflectance
from ndvi_sites import CACHE, CLMS_URL, REMOTE_GDAL, ROOT, load_sites, on_grid, prepare_grids

THREAD = threading.local()
MONTHS = range(2, 10)
MIN_FRACTION = 0.6
CATALOG_TTL_SECONDS = 3600
CATALOG_PUBLISH_LAG_DAYS = 7
MIN_PIXELS = {"site": 5, "control": 20, "placebo": 20}
SERIES_FIELDS = ["case_id", "cover", "reference_end", "date", "scene_id", "scene_cloud_pct",
                 "site_ndvi", "control_ndvi", "placebo_ndvi", "site_minus_control",
                 "site_valid", "site_total", "control_valid", "control_total",
                 "placebo_valid", "placebo_total"]
COVERAGE_FIELDS = ["case_id", "year", "month", "catalog_dates", "scenes_checked", "usable_dates",
                   "footprint_pixels", "cover_pixels", "road_pixels", "building_pixels", "road_ways",
                   "site_eligible", "control_eligible", "placebo_eligible"]


def atomic_write(path, write, binary=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    options = {"mode": "wb"} if binary else {"mode": "w", "encoding": "utf-8", "newline": ""}
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False, **options) as f:
            temp = Path(f.name)
            write(f)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def write_csv(path, rows, fields):
    def write(f):
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    atomic_write(path, write)


def session():
    if not hasattr(THREAD, "http"):
        THREAD.http = requests.Session()
        retry = Retry(total=3, backoff_factor=.6, status_forcelist=(429, 500, 502, 503, 504))
        THREAD.http.mount("https://", HTTPAdapter(max_retries=retry))
    return THREAD.http


def signature(value):
    return hashlib.sha256(value.encode()).hexdigest()[:18]


def catalog(grid, year, month):
    west, south, east, north = grid.site.geometry.bounds
    bbox = ",".join(f"{v:.6f}" for v in (west, south, east, north))
    key = signature(SEARCH_URL + bbox)
    path = CACHE / "catalog" / key / f"{year}-{month:02}.json"
    last = calendar.monthrange(year, month)[1]
    # Refresh snapshots collected before the end of the month plus catalog publication lag.
    complete_after = datetime(year, month, last, tzinfo=UTC) + timedelta(days=1 + CATALOG_PUBLISH_LAG_DAYS)
    try:
        cached_at = path.stat().st_mtime
        if cached_at >= complete_after.timestamp() or time.time() - cached_at < CATALOG_TTL_SECONDS:
            return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        pass
    start, end = f"{year}-{month:02}-01T00:00:00Z", f"{year}-{month:02}-{last}T23:59:59Z"
    url = SEARCH_URL + "?" + urlencode({"collections": "sentinel-2-l2a", "bbox": bbox,
                                          "datetime": start + "/" + end, "limit": 100})
    items = {}
    while url:
        resp = session().get(url, timeout=(12, 45))
        resp.raise_for_status()
        page = resp.json()
        for f in page["features"]:
            props = f["properties"]
            items[f["id"]] = {"id": f["id"], "date": props["datetime"][:10],
                              "cloud": props.get("eo:cloud_cover", 100),
                              "offset_applied": props.get("earthsearch:boa_offset_applied", False),
                              "assets": {k: {field: f["assets"][k][field] for field in ("href", "raster:bands")}
                                         for k in ("red", "nir", "scl")}}
        url = next((link["href"] for link in page["links"] if link["rel"] == "next"), None)
    scenes = sorted(items.values(), key=lambda s: (s["cloud"], s["id"]))
    atomic_write(path, lambda f: json.dump(scenes, f))
    return scenes


def band(scene, name, grid):
    with rasterio.open(scene["assets"][name]["href"]) as src:
        return on_grid(src, grid, masked=name != "scl")


def measure(grid, scene):
    key = signature(str(grid.bounds))
    directory = CACHE / "chips" / key / signature(scene["id"])
    scl_key = signature(json.dumps(scene["assets"]["scl"], sort_keys=True))
    ndvi_key = signature(json.dumps([scene["assets"], scene["offset_applied"]], sort_keys=True))
    scl_path = directory / f"{scl_key}.scl.npy"
    ndvi_path = directory / f"{ndvi_key}.ndvi.npy"
    if scl_path.is_file():
        scl = np.load(scl_path, allow_pickle=False)
    else:
        scl = band(scene, "scl", grid)
        atomic_write(scl_path, lambda f: np.save(f, scl, allow_pickle=False), binary=True)
    clear = np.isin(scl, (4, 5))
    totals = {name: int(mask.sum()) for name, mask in grid.masks.items()}
    minimum = {name: max(MIN_PIXELS[name], int(np.ceil(total * MIN_FRACTION)))
               for name, total in totals.items()}
    if any(np.count_nonzero(clear & grid.masks[k]) < minimum[k] for k in ("site", "control")):
        return None
    if ndvi_path.is_file():
        values = np.load(ndvi_path, allow_pickle=False)
    else:
        red, nir = (band(scene, name, grid) for name in ("red", "nir"))
        r, n = (reflectance(scene["assets"][name], arr.data, scene["offset_applied"])
                for name, arr in (("red", red), ("nir", nir)))
        valid = (clear & ~np.ma.getmaskarray(red) & ~np.ma.getmaskarray(nir)
                 & (n >= 0) & (r >= 0) & (n + r > 0))
        values = np.divide(n - r, n + r, out=np.full(n.shape, np.nan), where=valid).astype("float32")
        atomic_write(ndvi_path, lambda f: np.save(f, values, allow_pickle=False), binary=True)
    row = {"case_id": grid.site.case_id, "cover": grid.site.cover, "reference_end": grid.site.reference_end,
           "date": scene["date"], "scene_id": scene["id"], "scene_cloud_pct": round(scene["cloud"], 2)}
    for name, mask in grid.masks.items():
        pixels = values[mask & np.isfinite(values)]
        row[name + "_total"], row[name + "_valid"] = totals[name], len(pixels)
        if len(pixels) < minimum[name]:
            if name != "placebo":
                return None
            row[name + "_ndvi"] = ""
        else:
            row[name + "_ndvi"] = round(float(np.median(pixels)), 5)
    row["site_minus_control"] = round(row["site_ndvi"] - row["control_ndvi"], 5)
    return row


def sample(grid, year, month, dates_per_month):
    scenes = catalog(grid, year, month)
    accepted, dates, checked = [], [], 0
    with rasterio.Env(**REMOTE_GDAL):
        for scene in scenes:
            day = date.fromisoformat(scene["date"])
            if any(abs((day - prev).days) < 5 for prev in dates):
                continue
            checked += 1
            row = measure(grid, scene)
            if row is not None:
                accepted.append(row)
                dates.append(day)
                if len(dates) >= dates_per_month:
                    break
    coverage = {"case_id": grid.site.case_id, "year": year, "month": month,
                "catalog_dates": len({s["date"] for s in scenes}), "scenes_checked": checked,
                "usable_dates": len(dates), **grid.counts,
                **{k + "_eligible": int(m.sum()) for k, m in grid.masks.items()}}
    return accepted, coverage


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sites", type=Path, help="Custom WGS84 site FeatureCollection; see docs/ndvi.md")
    p.add_argument("--case", action="append", help="Restrict to one or more case IDs")
    p.add_argument("--year", action="append", type=int, help="Restrict dates to selected years")
    p.add_argument("--month", action="append", type=int, choices=range(1, 13))
    p.add_argument("--per-month", type=int, default=2)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--roads", type=Path, help="Local historical OSM PBF covering all sites")
    p.add_argument("--landcover", default=CLMS_URL, help="CLMS LC100 discrete classes, 2018")
    p.add_argument("--out-dir", type=Path, default=ROOT / "data/ndvi/results")
    args = p.parse_args()
    if args.per_month < 1 or args.workers < 1:
        p.error("Counts must be positive")
    sites = load_sites(args.sites)
    if args.case:
        unknown = set(args.case) - {s.case_id for s in sites}
        if unknown:
            p.error("Unknown case IDs: " + ", ".join(sorted(unknown)))
        sites = [s for s in sites if s.case_id in args.case]
    grids = prepare_grids(sites, args.roads, args.landcover)
    jobs = [(g, y, m) for g in grids for y in range(g.site.first_year, g.site.last_year + 1)
            if args.year is None or y in args.year for m in sorted(set(args.month or MONTHS))]
    if not jobs:
        p.error("No requested periods fall in these sites' years")
    rows, coverage = [], []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(sample, *job, args.per_month): job for job in jobs}
        for i, future in enumerate(as_completed(futures), 1):
            g, y, m = futures[future]
            try:
                measured, quality = future.result()
            except Exception as e:
                for pending in futures:
                    pending.cancel()
                raise RuntimeError(f"Failed to read {g.site.case_id}, {y}-{m:02}") from e
            rows.extend(measured)
            coverage.append(quality)
            if i % 10 == 0 or i == len(jobs):
                print(f"{i}/{len(jobs)} site-months, {len(rows)} usable observations", flush=True)
    rows.sort(key=lambda r: (r["case_id"], r["date"]))
    coverage.sort(key=lambda r: (r["case_id"], r["year"], r["month"]))
    write_csv(args.out_dir / "ndvi_series.csv", rows, SERIES_FIELDS)
    write_csv(args.out_dir / "ndvi_coverage.csv", coverage, COVERAGE_FIELDS)


if __name__ == "__main__":
    main()
