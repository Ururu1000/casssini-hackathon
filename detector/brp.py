"""BRP crop parcels (Basisregistratie Gewaspercelen, RVO via PDOK) for a bbox.

Field boundaries and the declared crop for each year (reference date 15 May).
Read straight from the yearly GeoPackages on PDOK through the R-tree index,
so only the pages for the bbox are downloaded (~1-2 min per year for a few km²).
Results are cached in data/cache/brp/.

Source: https://service.pdok.nl/rvo/gewaspercelen/atom/basisregistratie_gewaspercelen_brp.xml
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pyogrio
import shapely
from pyproj import Transformer
from shapely.geometry import box, mapping, shape
from shapely.ops import transform as shp_transform

CACHE = Path("data/cache/brp")
GPKG = "/vsicurl/https://service.pdok.nl/rvo/gewaspercelen/atom/downloads/brpgewaspercelen_definitief_{year}.gpkg"
FIRST_GPKG_YEAR = 2020  # earlier years are published as zip archives only
GDAL_OPTIONS = {"CPL_VSIL_CURL_CHUNK_SIZE": 262144, "VSI_CACHE": True,
                "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
                "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".gpkg"}


def parcels(bbox_ll, year):
    """List of {geometry (WGS84 shapely), category, crop, code} intersecting bbox."""
    if year < FIRST_GPKG_YEAR:
        return None
    key = hashlib.sha1(json.dumps([round(v, 5) for v in bbox_ll]).encode()).hexdigest()[:12]
    path = CACHE / f"{year}-{key}.geojson"
    if not path.exists():
        pyogrio.set_gdal_config_options(GDAL_OPTIONS)
        to_rd = Transformer.from_crs("EPSG:4326", "EPSG:28992", always_xy=True).transform
        x0, y0, x1, y1 = shp_transform(to_rd, box(*bbox_ll)).bounds
        sql = ("SELECT * FROM brp_gewas WHERE rowid IN (SELECT id FROM rtree_brp_gewas_geom "
               f"WHERE minx<{x1} AND maxx>{x0} AND miny<{y1} AND maxy>{y0})")
        meta, _, geoms, fields = pyogrio.raw.read(GPKG.format(year=year), sql=sql,
                                                  sql_dialect="SQLITE")
        names = list(meta["fields"])
        to_ll = Transformer.from_crs(meta["crs"], "EPSG:4326", always_xy=True).transform
        features = []
        for i, wkb in enumerate(geoms):
            props = {name: fields[j][i] for j, name in enumerate(names)}
            features.append({"type": "Feature",
                             "geometry": mapping(shp_transform(to_ll, shapely.from_wkb(wkb))),
                             "properties": {"category": props["category"], "crop": props["gewas"].strip(),
                                            "code": int(props["gewascode"]), "year": int(props["jaar"])}})
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"type": "FeatureCollection", "features": features},
                                   ensure_ascii=False))
    return [{"geometry": shape(f["geometry"]), **f["properties"]}
            for f in json.loads(path.read_text())["features"]]
