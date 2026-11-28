"""Score a measured footprint against its neighbours and earlier seasonal observations."""

import argparse
import calendar
import csv
import json
from collections import defaultdict
from datetime import date
from pathlib import Path
from statistics import median

from shapely.geometry import mapping

from ndvi_sites import ROOT, load_sites
from ndvi_timeseries import atomic_write, write_csv

SEASON_DAYS = 32
MIN_REFERENCE_YEARS = 2
MIN_REFERENCE_DATES = 5
MIN_DROP = 0.10
MIN_SPATIAL_GAP = 0.05
MAX_REPEAT_DAYS = 45
THRESHOLD_TOLERANCE = 1e-12
SCORE_FIELDS = ["case_id", "cover", "role", "date", "scene_id", "status", "reference_dates",
                "reference_years", "ndvi", "control_ndvi", "gap", "baseline_ndvi", "baseline_gap",
                "gap_drop", "site_drop", "gap_threshold", "raw_candidate", "episode_start"]


def seasonal_distance(a, b):
    # Compare in the reference year's calendar, using February 28 when it has no February 29.
    last_day = calendar.monthrange(a.year, b.month)[1]
    target = b.replace(year=a.year, day=min(b.day, last_day))
    distance = abs((a - target).days)
    return min(distance, 365 + calendar.isleap(a.year) - distance)


def benchmark(refs, day):
    by_year = defaultdict(list)
    for when, value, gap in refs:
        if when.year < day.year and seasonal_distance(when, day) <= SEASON_DAYS:
            by_year[when.year].append((value, gap))
    by_year = {y: pairs for y, pairs in by_year.items() if len(pairs) >= 2}
    count = sum(map(len, by_year.values()))
    result = {"reference_dates": count, "reference_years": len(by_year)}
    if len(by_year) < MIN_REFERENCE_YEARS or count < MIN_REFERENCE_DATES:
        return result
    # Each year gets one vote even if one summer had many more clear acquisitions.
    site = median(median(v for v, _ in pairs) for pairs in by_year.values())
    gap = median(median(g for _, g in pairs) for pairs in by_year.values())
    mad = median(median(abs(g - gap) for _, g in pairs) for pairs in by_year.values())
    return dict(result, baseline_ndvi=site, baseline_gap=gap, gap_threshold=max(MIN_DROP, 3 * 1.4826 * mad))


def score_site(observations, role):
    rows = sorted(observations, key=lambda r: r["date"])
    if len({r["date"] for r in rows}) != len(rows):
        raise ValueError("Duplicate observation dates for " + rows[0]["case_id"])
    if len({(r["reference_end"], r["cover"]) for r in rows}) != 1:
        raise ValueError("Mixed reference periods or cover in one series")
    cutoff = int(rows[0]["reference_end"])
    refs, scored = [], []
    first = previous = None
    for raw in rows:
        day = date.fromisoformat(raw["date"])
        item = {k: raw[k] for k in ("case_id", "cover", "date", "scene_id")}
        item.update(role=role, reference_dates=0, reference_years=0,
                    raw_candidate="", status="insufficient_pixels")
        value = raw[role + "_ndvi"]
        candidate = False
        if value != "" and raw["control_ndvi"] != "":
            value, control = float(value), float(raw["control_ndvi"])
            if not (-1 <= value <= 1 and -1 <= control <= 1):
                raise ValueError("NDVI outside [-1, 1]: " + raw["scene_id"])
            gap = value - control
            item.update(ndvi=value, control_ndvi=control, gap=gap)
            if day.year <= cutoff:
                refs.append((day, value, gap))
                item["status"] = "reference"
            else:
                ref = benchmark(refs, day)
                item.update(ref)
                item["status"] = "insufficient_history"
                if "baseline_gap" in ref:
                    gap_drop, site_drop = ref["baseline_gap"] - gap, ref["baseline_ndvi"] - value
                    candidate = (gap <= -MIN_SPATIAL_GAP + THRESHOLD_TOLERANCE
                                 and gap_drop >= ref["gap_threshold"] - THRESHOLD_TOLERANCE
                                 and site_drop >= MIN_DROP - THRESHOLD_TOLERANCE)
                    item.update(gap_drop=gap_drop, site_drop=site_drop, raw_candidate=int(candidate))
                    item["status"] = "within_thresholds"
                    if raw["cover"] == "cropland":
                        item["status"] = "cropland_diagnostic"
                        candidate = False
        if candidate:
            if previous is None or (day - previous).days > MAX_REPEAT_DAYS:
                first = day
            item["episode_start"] = first.isoformat()
            item["status"] = "alert" if (day - first).days >= 5 else "watch"
            previous = day
        elif item["status"] == "within_thresholds":
            first = previous = None
        scored.append({k: round(v, 5) if isinstance(v, float) else v for k, v in item.items()})
    return scored


def evaluate(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["case_id"]].append(r)
    return [s for cid in sorted(groups) for role in ("site", "placebo")
            for s in score_site(groups[cid], role)]


def alert_areas(scores, sites):
    groups = defaultdict(list)
    for row in scores:
        if row["role"] == "site" and row["status"] in ("watch", "alert"):
            groups[(row["case_id"], row["episode_start"])].append(row)
    outlines = {s.case_id: s.geometry for s in sites}
    features = []
    for (cid, first), rows in sorted(groups.items()):
        confirmed = next((row for row in rows if row["status"] == "alert"), None)
        if confirmed is None:
            continue
        if cid not in outlines:
            raise ValueError("No study geometry for " + cid)
        features.append({"type": "Feature", "geometry": mapping(outlines[cid]),
                         "properties": {"case_id": cid, "kind": "vegetation_change_for_inspection",
                                        "first_candidate": first, "confirmed_on": confirmed["date"],
                                        "last_observed": rows[-1]["date"],
                                        "confirmation_scene": confirmed["scene_id"],
                                        "max_gap_drop": max(r["gap_drop"] for r in rows)}})
    return {"type": "FeatureCollection", "features": features}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--series", type=Path, default=ROOT / "docs/ndvi_series.csv")
    p.add_argument("--sites", type=Path, help="Same site definitions as the acquisition run")
    p.add_argument("--out-dir", type=Path, default=ROOT / "data/ndvi/results")
    args = p.parse_args()
    with args.series.open(encoding="utf-8-sig", newline="") as fp:
        scores = evaluate(csv.DictReader(fp))
    geo = alert_areas(scores, load_sites(args.sites))
    write_csv(args.out_dir / "ndvi_scores.csv", scores, SCORE_FIELDS)
    atomic_write(args.out_dir / "ndvi_alerts.geojson",
                 lambda f: json.dump(geo, f, ensure_ascii=False, indent=2))
    print(f"{len(scores)} site/control scores; {len(geo['features'])} inspection episodes")


if __name__ == "__main__":
    main()
