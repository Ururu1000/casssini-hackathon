"""Orthophoto panels for detector candidates: PDOK aerial photos 2023/2024/2025
around each candidate with its outline in red, for a quick human check.

    .venv/bin/python -m detector.ortho data/scan/<name>/alerts.geojson data/ortho/<name> [limit]

Source: PDOK Luchtfoto RGB (Beeldmateriaal Nederland), CC BY 4.0.
"""
import io
import json
import sys
from pathlib import Path

import requests
from PIL import Image, ImageDraw
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform as shp_transform

WMS = "https://service.pdok.nl/hwh/luchtfotorgb/wms/v1_0"
YEARS = ["2023_ortho25", "2024_ortho25", "2025_ortho25"]
PX = 400
to_rd = Transformer.from_crs("EPSG:4326", "EPSG:28992", always_xy=True).transform

geojson, out_dir = Path(sys.argv[1]), Path(sys.argv[2])
limit = int(sys.argv[3]) if len(sys.argv) > 3 else 20
out_dir.mkdir(parents=True, exist_ok=True)
for feat in json.loads(geojson.read_text())["features"][:limit]:
    p = feat["properties"]
    geom = shp_transform(to_rd, shape(feat["geometry"]))
    c = geom.centroid
    half = max(120, 0.75 * max(geom.bounds[2] - geom.bounds[0], geom.bounds[3] - geom.bounds[1]))
    x0, y0, x1, y1 = c.x - half, c.y - half, c.x + half, c.y + half
    panels = []
    for layer in YEARS:
        r = requests.get(WMS, params={"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap",
                                      "LAYERS": layer, "STYLES": "", "CRS": "EPSG:28992",
                                      "BBOX": f"{x0},{y0},{x1},{y1}", "WIDTH": PX, "HEIGHT": PX,
                                      "FORMAT": "image/jpeg"}, timeout=60)
        r.raise_for_status()
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
        draw = ImageDraw.Draw(img)
        polys = getattr(geom, "geoms", [geom])
        for poly in polys:
            pts = [((x - x0) / (x1 - x0) * PX, (y1 - y) / (y1 - y0) * PX) for x, y in poly.exterior.coords]
            draw.line(pts, fill=(255, 0, 0), width=2)
        draw.rectangle([0, 0, 120, 18], fill=(0, 0, 0))
        draw.text((4, 3), layer, fill=(255, 255, 255))
        panels.append(img)
    sheet = Image.new("RGB", (PX * 3, PX + 22), "white")
    for i, img in enumerate(panels):
        sheet.paste(img, (i * PX, 22))
    ImageDraw.Draw(sheet).text((4, 4), f"#{p['rank']} {p['kind']} score {p['score']}, {p['area_m2']} m2, {p['lat']} N {p['lon']} E", fill=(0, 0, 0))
    sheet.save(out_dir / f"{p['rank']:02d}.jpg", quality=85)
    print(out_dir / f"{p['rank']:02d}.jpg", flush=True)
