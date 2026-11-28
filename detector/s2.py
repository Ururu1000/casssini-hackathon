"""Sentinel-2 L2A chips from the public Earth Search catalogue (no login).

A chip is a small window of one scene on the 10 m tile grid: NDVI plus the
scene classification (SCL) resampled to 10 m. Chips are cached in
data/cache/<aoi>/ so repeated runs only read new scenes.
"""

from __future__ import annotations

import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window, from_bounds

from ndvi_cache import CATALOG_PUBLISH_LAG_DAYS, CATALOG_TTL_SECONDS, atomic_write

SEARCH_URL = "https://earth-search.aws.element84.com/v1/search"
CACHE_DIR = Path("data/cache")
NODATA = -32768
CHIP_FORMAT = 2
# SCL classes kept as "clear": 4 vegetation, 5 bare soil. Bare soil stays in so
# that vegetation loss is not masked away.
CLEAR_SCL = (4, 5)
GDAL_ENV = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY="4",
                GDAL_HTTP_RETRY_DELAY="1", GDAL_HTTP_TIMEOUT="30",
                CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif")


@dataclass
class Grid:
    """10 m pixel grid of a chip in the tile's UTM CRS."""
    crs: str
    transform: rasterio.Affine
    width: int
    height: int


@dataclass
class Stack:
    dates: list[str]
    scene_ids: list[str]
    ndvi: np.ndarray        # (n, h, w) float32, NaN where not clear
    grid: Grid


def _tile(item):
    return item["id"].split("_")[1]


def search(bbox_ll, start, end, max_cloud=90):
    """All L2A items over bbox (lon/lat), newest processing per tile and date."""
    params = {"collections": "sentinel-2-l2a", "bbox": ",".join(map(str, bbox_ll)),
              "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z", "limit": 100}
    key = hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()[:16]
    cached = CACHE_DIR / "search" / f"{key}.json"
    complete_after = datetime.fromisoformat(end).replace(tzinfo=UTC) + timedelta(days=1 + CATALOG_PUBLISH_LAG_DAYS)
    items = None
    try:
        cached_at = cached.stat().st_mtime
        if cached_at >= complete_after.timestamp() or time.time() - cached_at < CATALOG_TTL_SECONDS:
            items = json.loads(cached.read_text())
    except FileNotFoundError:
        pass
    if items is None:
        items = []
        session = requests.Session()
        # One query per year keeps pagination short; the API answers 502 on long scrolls.
        for year in range(int(start[:4]), int(end[:4]) + 1):
            lo, hi = max(start, f"{year}-01-01"), min(end, f"{year}-12-31")
            url = SEARCH_URL
            query = {**params, "datetime": f"{lo}T00:00:00Z/{hi}T23:59:59Z"}
            while url:
                for attempt in range(6):
                    try:
                        response = session.get(url, params=query, timeout=60)
                        response.raise_for_status()
                        break
                    except requests.RequestException:
                        if attempt == 5:
                            raise
                        time.sleep(2 ** attempt)
                page = response.json()
                items.extend(page["features"])
                url = next((link["href"] for link in page["links"] if link["rel"] == "next"), None)
                query = None
        atomic_write(cached, lambda out: json.dump(items, out))
    # Earth Search keeps the original processing (_0_) next to the reprocessed
    # baseline 05.00 (_1_). Keep the highest sequence for each tile and date.
    best = {}
    for item in items:
        _, tile, day, seq, _ = item["id"].split("_")
        key = (tile, day)
        if key not in best or int(seq) > int(best[key]["id"].split("_")[3]):
            best[key] = item
    usable = (item for item in best.values()
              if item["properties"].get("eo:cloud_cover", 100) <= max_cloud)
    return sorted(usable, key=lambda item: item["properties"]["datetime"])


def pick_tile(items, bounds_utm_fn):
    """Return the busiest tile that covers the whole area, its items and its grid."""
    by_tile = {}
    for item in items:
        by_tile.setdefault(_tile(item), []).append(item)
    if not by_tile:
        raise ValueError("No Sentinel-2 scenes for the requested area and dates")
    for tile, scenes in sorted(by_tile.items(), key=lambda entry: -len(entry[1])):
        grid = grid_for(scenes[0], bounds_utm_fn)
        if grid is not None:
            return tile, scenes, grid
    raise ValueError("No single Sentinel-2 tile covers the full area. Split it into smaller bounding boxes.")


def grid_for(item, bounds_utm_fn):
    """Return a native grid for the AOI, or None if the tile cannot cover it."""
    with rasterio.Env(**GDAL_ENV), rasterio.open(item["assets"]["red"]["href"]) as src:
        crs = src.crs.to_string()
        west, south, east, north = bounds_utm_fn(crs)
        if (west < src.bounds.left or south < src.bounds.bottom
                or east > src.bounds.right or north > src.bounds.top):
            return None
        window = from_bounds(west, south, east, north, transform=src.transform)
        col, row = int(np.floor(window.col_off)), int(np.floor(window.row_off))
        width = min(int(np.ceil(window.width)) + 1, src.width - col)
        height = min(int(np.ceil(window.height)) + 1, src.height - row)
        window = Window(col, row, width, height)
        return Grid(crs, src.window_transform(window), width, height)


def _reflectance(asset, values, offset_applied):
    band = asset["raster:bands"][0]
    # When the offset is already in the pixels the metadata may still list it
    # (Earth Search issue #71).
    offset = 0.0 if offset_applied else band.get("offset", 0.0)
    return values.astype("float64") * band.get("scale", 1e-4) + offset


def read_chip(item, grid):
    """NDVI (float32, NaN outside clear pixels) and SCL for one scene."""
    assets = item["assets"]
    offset_applied = item["properties"].get("earthsearch:boa_offset_applied", False)
    with rasterio.Env(**GDAL_ENV):
        bands = {}
        for name in ("red", "nir"):
            with rasterio.open(assets[name]["href"]) as src:
                window = from_bounds(*rasterio.transform.array_bounds(
                    grid.height, grid.width, grid.transform), transform=src.transform)
                window = Window(round(window.col_off), round(window.row_off),
                                grid.width, grid.height)
                bands[name] = src.read(1, window=window, boundless=True, masked=True)
        with rasterio.open(assets["scl"]["href"]) as src, WarpedVRT(
                src, crs=grid.crs, transform=grid.transform, width=grid.width,
                height=grid.height, resampling=Resampling.nearest) as vrt:
            scl = vrt.read(1, masked=True).filled(0)
    red = _reflectance(assets["red"], bands["red"].data, offset_applied)
    nir = _reflectance(assets["nir"], bands["nir"].data, offset_applied)
    total = red + nir
    ok = (np.isin(scl, CLEAR_SCL) & ~np.ma.getmaskarray(bands["red"])
          & ~np.ma.getmaskarray(bands["nir"]) & (red >= 0) & (nir >= 0) & (total > 0))
    ndvi = np.full(red.shape, np.nan, dtype="float32")
    np.divide(nir - red, total, out=ndvi, where=ok)
    return ndvi, scl


def _cache_key(grid):
    raw = json.dumps([grid.crs, list(grid.transform)[:6], grid.width, grid.height])
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def load_stack(items, grid, name, workers=8, log=print):
    """Read (or load from cache) NDVI chips for all items on one grid."""
    folder = CACHE_DIR / f"{name}-{_cache_key(grid)}"
    folder.mkdir(parents=True, exist_ok=True)

    def one(item):
        assets = {name: item["assets"][name] for name in ("red", "nir", "scl")}
        offset = item["properties"].get("earthsearch:boa_offset_applied", False)
        key = hashlib.sha256(json.dumps([CHIP_FORMAT, assets, offset], sort_keys=True).encode()).hexdigest()[:16]
        path = folder / f"{item['id']}-{key}.npz"
        if path.exists():
            with np.load(path) as data:
                packed = data["ndvi"]
            return np.where(packed == NODATA, np.nan, packed / 10000).astype("float32")
        # Network errors (DNS, resets, truncated reads) are retried; they are
        # not a property of the scene and must not silently thin the series.
        for attempt in range(5):
            try:
                ndvi, scl = read_chip(item, grid)
                break
            except rasterio.errors.RasterioIOError as error:
                if attempt == 4:
                    log(f"  skip {item['id']}: {error}")
                    return None
                time.sleep(2 ** attempt)
        packed = np.where(np.isnan(ndvi), NODATA, np.round(ndvi * 10000)).astype("int16")
        atomic_write(path, lambda out: np.savez_compressed(out, ndvi=packed, scl=scl), binary=True)
        return np.where(packed == NODATA, np.nan, packed / 10000).astype("float32")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        chips = list(pool.map(one, items))
    keep = [(item, chip) for item, chip in zip(items, chips) if chip is not None]
    missing = len(items) - len(keep)
    if not keep or missing > max(5, 0.02 * len(items)):
        raise RuntimeError(f"{name}: {missing} of {len(items)} scenes could not be read; "
                           "rerun to fill the cache (read chips are kept)")
    return Stack(dates=[item["properties"]["datetime"][:10] for item, _ in keep],
                 scene_ids=[item["id"] for item, _ in keep],
                 ndvi=np.stack([chip for _, chip in keep]).astype("float32"),
                 grid=grid)
