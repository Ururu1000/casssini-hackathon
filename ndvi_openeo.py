"""Validate or execute the CDSE/openEO equivalent of the local NDVI measurements."""

import argparse
import json
import math
from datetime import date
from pathlib import Path

import openeo
import requests
from rasterio.features import shapes
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from ndvi_sites import CACHE, CLMS_URL, CRS, load_sites, prepare_grids, project
from ndvi_timeseries import MIN_FRACTION, MIN_PIXELS, SERIES_FIELDS, atomic_write, write_csv

BACKEND = "https://openeo.dataspace.copernicus.eu/openeo/1.2"


def regions(grid):
    features, names = [], []
    for role, mask in grid.masks.items():
        if not mask.any():
            continue
        pieces = (shape(g) for g, _ in shapes(mask.astype("uint8"), mask=mask, transform=grid.transform))
        area = project(unary_union(list(pieces)), CRS, "EPSG:4326")
        features.append({"type": "Feature", "geometry": mapping(area), "properties": {"role": role}})
        names.append(role)
    return {"type": "FeatureCollection", "features": features}, names


def graphs(connection, grid, start, end):
    west, south, east, north = grid.bounds
    bbox = dict(west=west, south=south, east=east, north=north, crs=32631)
    collection = connection.describe_collection("SENTINEL2_L2A")
    bands = {b["name"]: b for b in collection["summaries"]["raster:bands"]}
    if not (bands["B04"]["scale"] == bands["B08"]["scale"] and
            bands["B04"]["offset"] == bands["B08"]["offset"] == 0):
        raise ValueError("Changed CDSE band calibration; review before computing normalized differences")
    cube = connection.load_collection("SENTINEL2_L2A", spatial_extent=bbox, temporal_extent=[start, end],
                                      bands=["B04", "B08", "SCL"]).resample_spatial(10, 32631, method="near")
    red, nir, scl = (cube.band(b) for b in ("B04", "B08", "SCL"))
    invalid = ((scl != 4) & (scl != 5)) | (red < 0) | (nir < 0) | ((red + nir) <= 0)
    ndvi = cube.ndvi(nir="B08", red="B04").mask(invalid)
    areas, roles = regions(grid)
    return {stat: ndvi.aggregate_spatial(areas, stat).save_result(format="JSON").flat_graph()
            for stat in ("median", "count")}, roles


def rows_from_backend(medians, counts, roles, grid):
    if set(medians) != set(counts):
        raise ValueError("openEO median and count timestamps differ")
    rows = []
    for timestamp in sorted(medians):
        med, cnt = medians[timestamp], counts[timestamp]
        if len(med) != len(roles) or len(cnt) != len(roles):
            raise ValueError("openEO feature count differs from the requested geometries")
        row = {"case_id": grid.site.case_id, "cover": grid.site.cover,
               "reference_end": grid.site.reference_end, "date": timestamp[:10],
               "scene_id": "CDSE:SENTINEL2_L2A:" + timestamp, "scene_cloud_pct": ""}
        for role in grid.masks:
            total = int(grid.masks[role].sum())
            count, value = 0, None
            if role in roles:
                i = roles.index(role)
                # CDSE aggregated JSON uses [feature][band] for each observation timestamp.
                count = int((cnt[i][0] if isinstance(cnt[i], list) else cnt[i]) or 0)
                value = med[i][0] if isinstance(med[i], list) else med[i]
            row[role + "_total"], row[role + "_valid"] = total, count
            row[role + "_ndvi"] = (round(float(value), 5) if value is not None and math.isfinite(value)
                                   and count >= max(MIN_PIXELS[role], math.ceil(MIN_FRACTION * total)) else "")
        if row["site_ndvi"] != "" and row["control_ndvi"] != "":
            row["site_minus_control"] = round(row["site_ndvi"] - row["control_ndvi"], 5)
            rows.append(row)
    # The backend may return multiple observations on a UTC date. Keep the best coverage.
    daily = {}
    for row in sorted(rows, key=lambda r: (-r["site_valid"], -r["control_valid"], r["scene_id"])):
        daily.setdefault(row["date"], row)
    return [daily[d] for d in sorted(daily)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat, help="Exclusive")
    parser.add_argument("--sites", type=Path)
    parser.add_argument("--roads", type=Path, help="Local historical OSM PBF covering the site")
    parser.add_argument("--landcover", default=CLMS_URL, help="CLMS LC100 discrete classes, 2018")
    parser.add_argument("--out-dir", type=Path, default=CACHE / "openeo")
    parser.add_argument("--execute", action="store_true", help="Run using a saved CDSE/OIDC login")
    args = parser.parse_args()
    sites = [s for s in load_sites(args.sites) if s.case_id == args.case]
    if len(sites) != 1 or args.start >= args.end:
        parser.error("Select one existing site and a non-empty date interval")
    (grid,) = prepare_grids(sites, args.roads, args.landcover)
    connection = openeo.connect(BACKEND)
    jobs, roles = graphs(connection, grid, args.start.isoformat(), args.end.isoformat())
    if args.execute:
        connection.authenticate_oidc_refresh_token()
    results = {}
    for key, graph in jobs.items():
        atomic_write(args.out_dir / (key + ".graph.json"), lambda f: json.dump({"process_graph": graph}, f))
        response = requests.post(BACKEND + "/validation", json={"process_graph": graph}, timeout=90)
        response.raise_for_status()
        errors = response.json()["errors"]
        if errors:
            raise ValueError(f"CDSE rejected {key}: {errors}")
        print(f"CDSE validated {key}", flush=True)
        if args.execute:
            results[key] = connection.execute(graph, timeout=300, validate=False)
    if args.execute:
        rows = rows_from_backend(results["median"], results["count"], roles, grid)
        write_csv(args.out_dir / "ndvi_series.csv", rows, SERIES_FIELDS)
        print(f"{len(rows)} valid observation dates")


if __name__ == "__main__":
    main()
