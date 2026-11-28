"""Verified Dutch pilot areas and fixed masks shared by all Sentinel-2 dates."""

import csv
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import osmium
import rasterio
import requests
from pyproj import Transformer
from rasterio.enums import MaskFlags, Resampling
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from shapely import from_wkb
from shapely.geometry import Point, Polygon, box, mapping, shape
from shapely.ops import transform, unary_union
from shapely.strtree import STRtree

from halsteren_ndvi import AREAS_RD

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "data" / "ndvi"
CLMS_URL = ("https://zenodo.org/records/3518038/files/"
            "PROBAV_LC100_global_v3.0.1_2018-conso_Discrete-Classification-map_EPSG-4326.tif")
OSM_URL = ("https://download.geofabrik.de/europe/netherlands/noord-brabant/"
           "noord-brabant-190101.osm.pbf")
OSM_SHA256 = "f05c46becd6b031857501dd7fe22748bb61c56c98d56012c7a68b31c06918d9b"
CLMS_NODATA = 255
FOREST = (111, 112, 113, 114, 115, 116, 121, 122, 123, 124, 125, 126)
LAND_CLASSES = {"forest": FOREST, "cropland": (40,)}
CRS = "EPSG:32631"  # Native 10 m grid for the Noord-Brabant pilot.
REMOTE_GDAL = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY="2",
                   GDAL_HTTP_RETRY_DELAY="1", GDAL_HTTP_TIMEOUT="30")


def project(geom, src, dst):
    return transform(Transformer.from_crs(src, dst, always_xy=True).transform, geom)


@dataclass
class Site:
    case_id: str
    geometry: object  # WGS84
    cover: str
    first_year: int
    reference_end: int
    last_year: int


def load_sites(custom=None):
    if custom:
        sites = []
        for f in json.loads(Path(custom).read_text(encoding="utf-8"))["features"]:
            p, geom = f["properties"], shape(f["geometry"])
            if isinstance(geom, Point):
                radius = float(p["radius_m"])
                if not math.isfinite(radius) or radius < 10:
                    raise ValueError("A point needs a finite radius_m of at least 10 m")
                geom = project(project(geom, "EPSG:4326", CRS).buffer(radius), CRS, "EPSG:4326")
            if geom.is_empty or not geom.is_valid or geom.geom_type not in ("Polygon", "MultiPolygon"):
                raise ValueError("Supply a valid site polygon or point with radius_m")
            if p["cover"] not in LAND_CLASSES or not p["first_year"] <= p["reference_end"] < p["last_year"]:
                raise ValueError("Invalid cover or reference years for " + p["case_id"])
            sites.append(Site(p["case_id"], geom, p["cover"], int(p["first_year"]),
                              int(p["reference_end"]), int(p["last_year"])))
        if not sites or len({s.case_id for s in sites}) != len(sites):
            raise ValueError("Site IDs must be unique and the collection cannot be empty")
        return sites
    parcels = json.loads((ROOT / "docs/dumping_parcels.geojson").read_text(encoding="utf-8"))
    groups = {}
    for f in parcels["features"]:
        groups.setdefault(f["properties"]["case_id"], []).append(shape(f["geometry"]))
    areas = [Site("nl-halsteren-2021", project(box(*AREAS_RD["site"]), "EPSG:28992", "EPSG:4326"),
                  "forest", 2018, 2020, 2024)]
    with (ROOT / "docs/dumping_cases.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            cid = row["case_id"]
            if cid not in groups:
                continue
            year = int(row["date_from"][:4])
            forest = cid == "nl-rijsbergen-2020"
            areas.append(Site(cid, unary_union(groups[cid]), "forest" if forest else "cropland",
                              year - 3, year - 1, year + int(forest)))
    return areas


@dataclass
class Grid:
    site: Site
    footprint: object
    bounds: tuple
    transform: object
    height: int
    width: int
    masks: dict
    counts: dict


def make_grid(site):
    target = project(site.geometry, "EPSG:4326", CRS)
    if target.is_empty:
        raise ValueError("Empty study area")
    west, south, east, north = target.buffer(360).bounds
    west, south = math.floor(west / 10) * 10, math.floor(south / 10) * 10
    east, north = math.ceil(east / 10) * 10, math.ceil(north / 10) * 10
    return Grid(site, target, (west, south, east, north), from_origin(west, north, 10, 10),
                (north - south) // 10, (east - west) // 10, {}, {})


def archived_roads():
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / OSM_URL.rsplit("/", 1)[-1]
    if path.is_file():
        with path.open("rb") as fp:
            if hashlib.file_digest(fp, "sha256").hexdigest() == OSM_SHA256:
                return path
    digest = hashlib.sha256()
    with NamedTemporaryFile(dir=CACHE, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        with requests.get(OSM_URL, stream=True, timeout=(15, 90)) as response, temp.open("wb") as out:
            response.raise_for_status()
            for block in response.iter_content(1024 * 1024):
                digest.update(block)
                out.write(block)
        if digest.hexdigest() != OSM_SHA256:
            raise ValueError("OSM extract checksum mismatch")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def osm_features(grids, pbf):
    bounds = [project(box(*g.bounds).buffer(25), CRS, "EPSG:4326").envelope for g in grids]
    with osmium.io.Reader(str(pbf)) as reader:
        extent = reader.header().box()
        if extent.valid():
            coverage = box(extent.bottom_left.lon, extent.bottom_left.lat,
                           extent.top_right.lon, extent.top_right.lat)
            if any(not coverage.covers(b) for b in bounds):
                raise ValueError("OSM extract does not span the requested study windows")
    tree = STRtree(bounds)
    factory = osmium.geom.WKBFactory()
    roads = [[] for _ in grids]
    buildings = [[] for _ in grids]
    ways = (osmium.FileProcessor(str(pbf)).with_locations()
            .with_filter(osmium.filter.EntityFilter(osmium.osm.WAY))
            .with_filter(osmium.filter.KeyFilter("highway", "building")))
    for way in ways:
        kind = way.tags.get("highway")
        if len(way.nodes) < 2:
            continue
        line = from_wkb(factory.create_linestring(way))
        if way.tags.get("building") not in (None, "no") and line.is_ring:
            outline = Polygon(line.coords)
            if outline.is_valid:
                for i in tree.query(outline, predicate="intersects"):
                    buildings[i].append(project(outline, "EPSG:4326", CRS))
        if not kind or way.tags.get("area") == "yes" or kind in ("construction", "proposed", "abandoned"):
            continue
        width = 15 if kind in ("motorway", "trunk", "motorway_link", "trunk_link") else 7
        if kind in ("track", "footway", "path", "cycleway", "bridleway", "steps"):
            width = 4
        for i in tree.query(line, predicate="intersects"):
            roads[i].append(project(line.intersection(bounds[i]), "EPSG:4326", CRS).buffer(width))
    return roads, buildings


def on_grid(src, grid, masked=False):
    # An explicit band mask takes precedence over alpha. Apply the source
    # nodata sentinel after the warp so GDAL preserves the explicit mask.
    explicit_mask = set(src.mask_flag_enums[0]) <= {MaskFlags.per_dataset}
    with WarpedVRT(src, crs=CRS, transform=grid.transform, width=grid.width,
                   height=grid.height, resampling=Resampling.nearest,
                   src_nodata=None, src_alpha=-1 if explicit_mask else 0,
                   dtype="float64", nodata=np.nan) as vrt:
        values = vrt.read(1)
    invalid = np.isnan(values)
    nodata = src.nodatavals[0]
    if nodata is not None:
        invalid |= values == nodata
    values = np.where(invalid, 0, values).astype(src.dtypes[0])
    return np.ma.array(values, mask=invalid) if masked else values


def static_layers(grids, pbf=None, clms=CLMS_URL):
    roads, buildings = osm_features(grids, pbf or archived_roads())
    with rasterio.Env(**REMOTE_GDAL, CPL_VSIL_CURL_USE_HEAD="NO"), rasterio.open(clms) as land:
        for g, corridors, outlines in zip(grids, roads, buildings):
            dims = (g.height, g.width)
            def touched(shapes):
                if not shapes:
                    return np.zeros(dims, bool)
                return geometry_mask(shapes, dims, g.transform, invert=True, all_touched=True)
            classes = on_grid(land, g, masked=True)
            class_dtype = np.result_type(classes.dtype, np.uint8)
            classes = classes.astype(class_dtype, copy=False).filled(CLMS_NODATA)
            yield classes, touched(corridors), touched(outlines), len(corridors)


def prepare_grids(sites, pbf=None, clms=CLMS_URL):
    grids = [make_grid(s) for s in sites]
    for g, (classes, road, built, ways) in zip(grids, static_layers(grids, pbf, clms)):
        dims = (g.height, g.width)
        inside = geometry_mask([mapping(g.footprint)], dims, g.transform, invert=True)
        ring_geom = g.footprint.buffer(350).difference(g.footprint.buffer(80))
        ring = geometry_mask([mapping(ring_geom)], dims, g.transform, invert=True)
        cover = np.isin(classes, LAND_CLASSES[g.site.cover])
        usable = cover & ~road & ~built
        y, x = np.indices(dims)
        cx, cy = g.footprint.centroid.coords[0]
        east = (g.bounds[0] + (x + .5) * 10 - cx >=
                abs(g.bounds[3] - (y + .5) * 10 - cy))
        # Separate neighbouring pixels for the baseline and the held-out spatial check.
        g.masks = {"site": inside & usable, "control": ring & usable & ~east,
                   "placebo": ring & usable & east}
        g.counts = {"footprint_pixels": int(inside.sum()), "cover_pixels": int((inside & cover).sum()),
                    "road_pixels": int((inside & cover & road).sum()),
                    "building_pixels": int((inside & cover & ~road & built).sum()), "road_ways": ways}
    return grids
