"""Export CLMS and historical OSM masks on a 10 m grid for a WGS84 bounding box."""

import argparse
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

from ndvi_sites import CLMS_URL, CRS, FOREST, Grid, project, static_layers


def masks_for_bbox(bbox, *, pbf=None, clms=CLMS_URL):
    """Return an EPSG:32631 Affine transform and aligned landcover/forest/cropland/roads/buildings."""
    w, s, e, n = bbox
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError("bbox is west south east north in WGS84")
    area = project(box(w, s, e, n), "EPSG:4326", CRS)
    w, s, e, n = area.bounds
    w, s, e, n = (10 * math.floor(w / 10), 10 * math.floor(s / 10),
                  10 * math.ceil(e / 10), 10 * math.ceil(n / 10))
    transform = from_origin(w, n, 10, 10)
    grid = Grid(None, area, (w, s, e, n), transform, (n - s) // 10, (e - w) // 10, {}, {})
    (classes, roads, buildings, _), = static_layers([grid], pbf, clms)
    return transform, {"landcover": classes, "forest": np.isin(classes, FOREST),
                       "cropland": classes == 40, "roads": roads, "buildings": buildings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bbox", type=float, nargs=4, required=True, metavar=("W", "S", "E", "N"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--roads", type=Path)
    parser.add_argument("--landcover", default=CLMS_URL)
    args = parser.parse_args()
    aff, masks = masks_for_bbox(args.bbox, pbf=args.roads, clms=args.landcover)
    height, width = masks["landcover"].shape
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as tmp:
        path = Path(tmp) / "mask.tif"
        with rasterio.open(path, "w", driver="GTiff", width=width, height=height, count=3,
                           crs=CRS, transform=aff, dtype="uint8", nodata=255, compress="deflate") as dst:
            for i, key in enumerate(("landcover", "roads", "buildings"), 1):
                values = masks[key]
                if key == "landcover":
                    values = np.where(values == 0, 255, values)
                dst.write(values.astype("uint8"), i)
                dst.set_band_description(i, key)
            dst.update_tags(landcover_source=args.landcover,
                            osm_source=str(args.roads or "Geofabrik Noord-Brabant 2019-01-01"),
                            attribution="Copernicus Global Land Service; © OpenStreetMap contributors")
        path.replace(args.output)
    print(f"{args.output}: {width} x {height}, {CRS}")


if __name__ == "__main__":
    main()
