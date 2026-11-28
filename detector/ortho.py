"""Orthophoto panels for detector candidates: PDOK aerial photos 2023/2024/2025
around each candidate with its outline in red, for a quick human check.

    .venv/bin/python -m detector.ortho data/scan/<name>/alerts.geojson data/ortho/<name> [limit]

Aerial photos: Samenwerkingsverband Beeldmateriaal via PDOK Luchtfoto RGB, CC BY 4.0.
"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path

import requests
from PIL import Image, ImageDraw
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform as shp_transform

WMS = "https://service.pdok.nl/hwh/luchtfotorgb/wms/v1_0"
YEARS = ["2023_ortho25", "2024_ortho25", "2025_ortho25"]
PX = 400
MIN_HALF = 120  # m, half-width of the smallest frame


def frame(geom):
    """Square frame (RD New) centred on the bounds, with the same margin as before."""
    west, south, east, north = geom.bounds
    half = max(MIN_HALF, 0.75 * max(east - west, north - south))
    cx, cy = (west + east) / 2, (south + north) / 2
    return cx - half, cy - half, cx + half, cy + half


def outline(draw, geom, bounds):
    """Draw every ring (exterior and holes) of a (multi)polygon."""
    x0, y0, x1, y1 = bounds

    def to_px(coords):
        return [((x - x0) / (x1 - x0) * PX, (y1 - y) / (y1 - y0) * PX) for x, y in coords]

    for poly in getattr(geom, "geoms", [geom]):
        for ring in [poly.exterior, *poly.interiors]:
            draw.line(to_px(ring.coords), fill=(255, 0, 0), width=2)


def panel(feature, out_dir, to_rd):
    p = feature["properties"]
    geom = shp_transform(to_rd, shape(feature["geometry"]))
    bounds = frame(geom)
    images = []
    for layer in YEARS:
        response = requests.get(WMS, params={
            "SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": layer, "STYLES": "",
            "CRS": "EPSG:28992", "BBOX": ",".join(f"{v:.2f}" for v in bounds),
            "WIDTH": PX, "HEIGHT": PX, "FORMAT": "image/jpeg"}, timeout=60)
        response.raise_for_status()
        img = Image.open(io.BytesIO(response.content)).convert("RGB")
        draw = ImageDraw.Draw(img)
        outline(draw, geom, bounds)
        draw.rectangle([0, 0, 120, 18], fill=(0, 0, 0))
        draw.text((4, 3), layer, fill=(255, 255, 255))
        images.append(img)
    sheet = Image.new("RGB", (PX * 3, PX + 22), "white")
    for i, img in enumerate(images):
        sheet.paste(img, (i * PX, 22))
    ImageDraw.Draw(sheet).text(
        (4, 4), f"#{p['rank']} {p['kind']} score {p['score']}, {p['area_m2']} m2, "
                f"{p['lat']} N {p['lon']} E   aerial photos: Beeldmateriaal Nederland / PDOK, CC BY 4.0",
        fill=(0, 0, 0))
    path = out_dir / f"{p['rank']:02d}.jpg"
    sheet.save(path, quality=85)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("alerts", type=Path, help="alerts GeoJSON from detector.scan")
    parser.add_argument("out_dir", type=Path, help="folder for the JPEG panels")
    parser.add_argument("limit", type=int, nargs="?", default=20, help="first N candidates (default 20)")
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    to_rd = Transformer.from_crs("EPSG:4326", "EPSG:28992", always_xy=True).transform
    for feature in json.loads(args.alerts.read_text())["features"][:args.limit]:
        print(panel(feature, args.out_dir, to_rd), flush=True)


if __name__ == "__main__":
    main()
