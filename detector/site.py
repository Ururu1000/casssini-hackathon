"""Site-vs-neighbours NDVI anomaly detector for ground-truth sites.

For every clear Sentinel-2 scene (all seasons) the median NDVI of the site is
compared with that of "similar neighbours": pixels in a ring around the site
whose NDVI tracked the site most closely during the baseline period. The
difference is scored against a seasonal baseline (see score.py).

    .venv/bin/python -m detector.site                    # all sites with polygons
    .venv/bin/python -m detector.site --case nl-halsteren-2021
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
from pyproj import Transformer
from rasterio.features import geometry_mask
from shapely.geometry import box, mapping, shape
from shapely.ops import transform as shp_transform, unary_union

from detector import s2
from detector.score import score

CASES_CSV = Path("docs/dumping_cases.csv")
PARCELS = Path("docs/dumping_parcels.geojson")
OUT_DIR = Path("data/detector")
SUMMARY = Path("docs/detector_sites.csv")

# Halsteren pilot (docs/halsteren.md): excavation rectangle in RD New.
HALSTEREN = {"case_id": "nl-halsteren-2021", "date_from": "2021-03-23",
             "crs": "EPSG:28992", "geometry": box(80164, 392901, 80229, 392965)}


def load_sites():
    """case_id -> {date_from, geometry (WGS84)} for every case with a polygon."""
    dates = {row["case_id"]: row["date_from"] for row in csv.DictReader(CASES_CSV.open())}
    parts = {}
    for feature in json.loads(PARCELS.read_text())["features"]:
        parts.setdefault(feature["properties"]["case_id"], []).append(shape(feature["geometry"]))
    sites = {case: {"case_id": case, "date_from": dates[case], "geometry": unary_union(geoms)}
             for case, geoms in parts.items()}
    to_ll = Transformer.from_crs(HALSTEREN["crs"], "EPSG:4326", always_xy=True).transform
    sites[HALSTEREN["case_id"]] = {**HALSTEREN, "geometry": shp_transform(to_ll, HALSTEREN["geometry"])}
    return sites


def iso(value):
    """'2020-02' or '2020' -> first day as ISO date."""
    parts = (value.split("-") + ["01", "01"])[:3]
    return date(*map(int, parts))


def masks_for(site, others, grid, gap, outer):
    to_utm = Transformer.from_crs("EPSG:4326", grid.crs, always_xy=True).transform
    target = shp_transform(to_utm, site["geometry"])
    exclude = unary_union([target.buffer(gap)] + [shp_transform(to_utm, g).buffer(gap) for g in others])
    ring = target.buffer(outer).difference(exclude)
    shape_ = (grid.height, grid.width)
    as_mask = lambda geom: geometry_mask([mapping(geom)], shape_, grid.transform, invert=True)
    return as_mask(target), as_mask(ring)


def neighbour_series(stack, target, ring, in_baseline, share=0.25, min_pixels=30):
    """Site median, plain ring median and similar-neighbour median per scene."""
    flat = stack.ndvi.reshape(len(stack.dates), -1)
    site = np.nanmedian(np.where(target.ravel(), flat, np.nan), axis=1)
    ring_px = flat[:, ring.ravel()]
    ring_med = np.nanmedian(ring_px, axis=1)
    base = in_baseline & np.isfinite(site)
    diff = np.abs(ring_px[base] - site[base, None])
    count = np.isfinite(diff).sum(axis=0)
    misfit = np.where(count >= max(10, 0.5 * base.sum()), np.nanmedian(diff, axis=0), np.inf)
    usable = np.isfinite(misfit)
    k = min(int(usable.sum()), max(min_pixels, int(share * usable.sum())))
    chosen = np.argsort(misfit)[:k]
    return site, ring_med, np.nanmedian(ring_px[:, chosen], axis=1), k


def run_site(site, others, start, end, gap, outer, baseline_gap_days, log=print):
    case = site["case_id"]
    event = iso(site["date_from"])
    baseline_end = (event - timedelta(days=baseline_gap_days)).isoformat()
    to_ll = lambda crs: Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    bbox_ll = site["geometry"].buffer(0.01).bounds
    items = s2.search(bbox_ll, start, end)
    tile, items = s2.pick_tile(items)
    log(f"{case}: tile {tile}, {len(items)} scenes {start}..{end}")

    def bounds_utm(crs):
        to_utm = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform
        return shp_transform(to_utm, site["geometry"]).buffer(outer + 20).bounds

    grid = s2.grid_for(items[0], bounds_utm)
    target, ring = masks_for(site, others, grid, gap, outer)
    stack = s2.load_stack(items, grid, case, log=log)

    clear = np.isfinite(stack.ndvi)
    ok = ((clear & target).sum(axis=(1, 2)) >= 0.7 * target.sum()) & \
         ((clear & ring).sum(axis=(1, 2)) >= 0.5 * ring.sum())
    dates = [d for d, keep in zip(stack.dates, ok) if keep]
    ids = [s for s, keep in zip(stack.scene_ids, ok) if keep]
    stack.ndvi = stack.ndvi[ok]
    stack.dates = dates
    in_baseline = np.array([d < baseline_end for d in dates])
    site_ndvi, ring_ndvi, ref_ndvi, k = neighbour_series(stack, target, ring, in_baseline)
    delta = site_ndvi - ref_ndvi
    result = score(dates, delta, baseline_end)

    folder = OUT_DIR / case
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "series.csv").open("w", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["date", "scene_id", "site_ndvi", "ring_ndvi", "neighbour_ndvi",
                         "delta", "expected", "z", "rolling_z", "alert"])
        for i, d in enumerate(dates):
            writer.writerow([d, ids[i], f"{site_ndvi[i]:.4f}", f"{ring_ndvi[i]:.4f}",
                             f"{ref_ndvi[i]:.4f}", f"{delta[i]:.4f}", f"{result['expected'][i]:.4f}",
                             f"{result['z'][i]:.2f}", f"{result['rolling_z'][i]:.2f}",
                             int(result["alert"][i])])
    plot(folder / "series.png", case, dates, site_ndvi, ref_ndvi, delta, result,
         event.isoformat(), baseline_end)

    d = np.array(dates)
    after = d >= baseline_end
    near = (d >= baseline_end) & (d <= (event + timedelta(days=365)).isoformat())
    alert_dates = d[result["alert"] & after]
    false_alarms = d[result["alert"] & ~after]
    return {
        "case_id": case, "event_date": event.isoformat(), "baseline_end": baseline_end,
        "tile": tile, "scenes_used": len(dates), "baseline_scenes": result["baseline_scenes"],
        "site_pixels": int(target.sum()), "neighbour_pixels": k,
        "baseline_level": round(result["level"], 3), "baseline_sigma": round(result["sigma"], 3),
        "first_alert": alert_dates[0] if len(alert_dates) else "",
        "alerts_near_event": int((result["alert"] & near).sum()),
        "min_rolling_z_near_event": round(float(np.nanmin(np.where(near, result["rolling_z"], np.nan))), 2)
        if near.any() else "",
        "baseline_alerts": len(false_alarms),
    }


def plot(path, case, dates, site_ndvi, ref_ndvi, delta, result, event, baseline_end):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.dates import datestr2num, AutoDateLocator, ConciseDateFormatter

    t = [datestr2num(d) for d in dates]
    fig, (top, mid, bottom) = plt.subplots(3, 1, figsize=(11, 8), sharex=True)
    top.plot(t, site_ndvi, ".", ms=3, label="участок")
    top.plot(t, ref_ndvi, ".", ms=3, label="похожие соседи")
    top.set_ylabel("NDVI"); top.legend(loc="lower left")
    mid.plot(t, delta, ".", ms=3, color="k", label="участок − соседи")
    mid.plot(t, result["expected"], "-", lw=1, color="tab:green", label="ожидаемое (базовый период)")
    mid.set_ylabel("ΔNDVI"); mid.legend(loc="lower left")
    bottom.plot(t, result["z"], ".", ms=2, color="0.6", label="z сцены")
    bottom.plot(t, result["rolling_z"], "-", lw=1, color="tab:red", label="медиана z по 3 сценам")
    bottom.axhline(-3, color="tab:red", ls=":")
    bottom.set_ylim(-12, 6); bottom.set_ylabel("z"); bottom.legend(loc="lower left")
    for ax in (top, mid, bottom):
        ax.axvline(datestr2num(event), color="tab:red", lw=1)
        ax.axvline(datestr2num(baseline_end), color="0.4", lw=1, ls="--")
    locator = AutoDateLocator()
    bottom.xaxis.set_major_locator(locator)
    bottom.xaxis.set_major_formatter(ConciseDateFormatter(locator))
    top.set_title(f"{case}: красная линия — дата из ground truth, пунктир — конец базового периода")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--case", action="append", help="case_id (repeatable); default: all with polygons")
    parser.add_argument("--start", default="2017-01-01")
    parser.add_argument("--end", default="2026-10-31")
    parser.add_argument("--gap", type=float, default=20, help="m between site and neighbour ring")
    parser.add_argument("--outer", type=float, default=300, help="outer radius of neighbour ring, m")
    parser.add_argument("--baseline-gap-days", type=int, default=180,
                        help="baseline ends this many days before the ground-truth date")
    args = parser.parse_args()
    sites = load_sites()
    cases = args.case or list(sites)
    rows = []
    for case in cases:
        others = [s["geometry"] for c, s in sites.items() if c != case]
        rows.append(run_site(sites[case], others, args.start, args.end, args.gap, args.outer,
                             args.baseline_gap_days))
        print(rows[-1], flush=True)
    if not args.case:
        with SUMMARY.open("w", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
