"""Measure NDVI at the Halsteren excavation and two nearby forest controls."""

import argparse
import calendar
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.features import geometry_mask, geometry_window
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_geom


SEARCH_URL = "https://earth-search.aws.element84.com/v1/search"
AREAS_RD = {
    "site": (80164, 392901, 80229, 392965),
    "east_forest": (80236, 392921, 80275, 392965),
    "north_forest": (80161, 393057, 80193, 393100),
}
SCENES_PER_MONTH = 3
MIN_VALID_FRACTION = 0.70


def rectangle(bounds):
    west, south, east, north = bounds
    return {"type": "Polygon", "coordinates": [[
        (west, south), (east, south), (east, north), (west, north), (west, south),
    ]]}


def scene_candidates(year, month):
    last_day = calendar.monthrange(year, month)[1]
    start = f"{year}-{month:02}-01T00:00:00Z"
    end = f"{year}-{month:02}-{last_day:02}T23:59:59Z"
    params = {
        "collections": "sentinel-2-l2a",
        "bbox": "4.308,51.519,4.312,51.523",
        "datetime": f"{start}/{end}",
        "limit": 100,
    }
    url = SEARCH_URL
    scenes = []
    while url:
        response = requests.get(url, params=params, timeout=40)
        response.raise_for_status()
        result = response.json()
        scenes.extend(item for item in result["features"] if item["id"].split("_")[1] == "31UET")
        url = next((link["href"] for link in result["links"] if link["rel"] == "next"), None)
        params = None
    return sorted(scenes, key=lambda item: (
        item["properties"].get("eo:cloud_cover", 100), item["id"],
    ))


def reflectance(asset, values, offset_applied):
    band = asset["raster:bands"][0]
    # The Earth Search COGs can already include the offset (see Earth Search issue #71).
    offset = 0 if offset_applied else band["offset"]
    return values.astype("float64") * band["scale"] + offset


def measure(scene):
    assets = scene["assets"]
    with rasterio.open(assets["red"]["href"]) as red_src:
        areas = {
            name: transform_geom("EPSG:28992", red_src.crs, rectangle(bounds))
            for name, bounds in AREAS_RD.items()
        }
        window = geometry_window(red_src, areas.values())
        transform = red_src.window_transform(window)
        shape = (int(window.height), int(window.width))
        area_masks = {name: geometry_mask([area], shape, transform, invert=True)
                      for name, area in areas.items()}
        with rasterio.open(assets["scl"]["href"]) as scl_src:
            with WarpedVRT(scl_src, crs=red_src.crs, transform=transform,
                           width=shape[1], height=shape[0],
                           resampling=Resampling.nearest) as aligned:
                clear = np.isin(aligned.read(1), [4, 5])
        if any((inside & clear).sum() < MIN_VALID_FRACTION * inside.sum()
               for inside in area_masks.values()):
            return None
        red = red_src.read(1, window=window, masked=True)
        with rasterio.open(assets["nir"]["href"]) as nir_src:
            if (nir_src.crs, nir_src.transform) != (red_src.crs, red_src.transform):
                raise ValueError(f"B04 and B08 grids differ in {scene['id']}")
            nir = nir_src.read(1, window=window, masked=True)

    offset_applied = scene["properties"].get("earthsearch:boa_offset_applied", False)
    red_refl = reflectance(assets["red"], red.data, offset_applied)
    nir_refl = reflectance(assets["nir"], nir.data, offset_applied)
    total = nir_refl + red_refl
    valid = (clear & ~np.ma.getmaskarray(red) & ~np.ma.getmaskarray(nir)
             & (red_refl >= 0) & (nir_refl >= 0) & (total > 0))
    values = np.divide(nir_refl - red_refl, total,
                       out=np.full(red.shape, np.nan), where=valid)
    row = {"date": scene["properties"]["datetime"][:10], "scene_id": scene["id"]}
    for name, inside in area_masks.items():
        selected = inside & valid
        count = int(selected.sum())
        if count < MIN_VALID_FRACTION * inside.sum() or not count:
            return None
        row[f"{name}_ndvi"] = float(np.median(values[selected]))
        row[f"{name}_valid_pixels"] = count
        row[f"{name}_total_pixels"] = int(inside.sum())
    row["site_minus_control"] = row["site_ndvi"] - (
        row["east_forest_ndvi"] + row["north_forest_ndvi"]
    ) / 2
    return row


def sample_month(period):
    rows = []
    for scene in scene_candidates(*period):
        if any(row["date"] == scene["properties"]["datetime"][:10] for row in rows):
            continue
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY="3",
                          GDAL_HTTP_RETRY_DELAY="1", GDAL_HTTP_TIMEOUT="25"):
            row = measure(scene)
        if row is not None:
            rows.append(row)
            if len(rows) == SCENES_PER_MONTH:
                break
    print(f"{period[0]}-{period[1]:02}: {len(rows)} usable scenes", flush=True)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-year", type=int, default=2018)
    parser.add_argument("--end-year", type=int, default=2024)
    parser.add_argument("--output", type=Path, default=Path("docs/halsteren_ndvi.csv"))
    args = parser.parse_args()
    if args.start_year > args.end_year:
        parser.error("--start-year must be no later than --end-year")
    periods = [(year, month) for year in range(args.start_year, args.end_year + 1)
               for month in (6, 7, 8)]
    with ThreadPoolExecutor(max_workers=10) as pool:
        rows = [row for month in pool.map(sample_month, periods) for row in month]
    if not rows:
        raise SystemExit("No scenes passed the local pixel mask")
    rows.sort(key=lambda row: row["date"])
    with args.output.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: f"{value:.5f}" if isinstance(value, float) else value
                             for name, value in row.items()})


if __name__ == "__main__":
    main()
