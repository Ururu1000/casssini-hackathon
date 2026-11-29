"""Scan an area for vegetation loss that farming and the season do not explain.

The main problem: harvest, mowing, ploughing and crop rotation drop NDVI by
0.3-0.5 on thousands of fields every season, while a dump, if visible at all,
is ~0.1 on a patch. Two ideas keep that noise out:

1. Pixel vs its own field on the same date. Mowing, harvest and ploughing
   happen to a whole BRP parcel at once; a dump is a patch inside it or at its
   edge. Outside BRP parcels (forest, verges, nature) the reference is the
   mean of non-parcel pixels within --radius metres.
       r(p, t) = NDVI(p, t) - reference(p, t)
   Each pixel's seasonal median of r in the analysis year is compared with the
   same window in the baseline years. Field edges that are always lower than
   the field centre have a low baseline too and do not fire.
2. Whole field vs fields with the same crop in the same year (BRP crop code).
   This catches waste spread over a whole field, which (1) cannot see.

A plot that is still low one season later is marked as not recovered.
Output: GeoJSON "plots to check" (WGS84) ranked by score, and a preview PNG.

    .venv/bin/python -m detector.scan --bbox 4.890,51.415,4.930,51.440 \\
        --year 2024 --name baarle-2024
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.features import geometry_mask, rasterize, shapes
from rasterio.warp import reproject
from scipy import ndimage
from shapely import segmentize
from shapely.geometry import box, mapping, shape
from shapely.ops import transform as shp_transform, unary_union

from detector import brp, s2

OUT_DIR = Path("data/scan")
MAD_TO_SIGMA = 1.4826
MIN_FIELD_FRACTION = 0.60


def in_window(day, window):
    return window[0] <= day[5:] <= window[1]


def parcel_rasters(bbox_ll, years, grid):
    """year -> (label raster, list of parcel dicts); nearest BRP year if missing."""
    to_utm = Transformer.from_crs("EPSG:4326", grid.crs, always_xy=True).transform
    out = {}
    for year in years:
        parts = brp.parcels(bbox_ll, max(year, brp.FIRST_GPKG_YEAR))
        shapes_ = [(mapping(shp_transform(to_utm, p["geometry"])), i + 1) for i, p in enumerate(parts)]
        labels = rasterize(shapes_, out_shape=(grid.height, grid.width), transform=grid.transform,
                           fill=0, dtype="int32") if shapes_ else np.zeros((grid.height, grid.width), "int32")
        # Drop a 1-pixel rim so that mixed edge pixels do not pull the field median.
        neighbours_match = (ndimage.minimum_filter(labels, size=3)
                            == ndimage.maximum_filter(labels, size=3))
        rim = (labels > 0) & ~neighbours_match
        out[year] = (np.where(rim, -1, labels), parts)
    return out


def static_masks(bbox_ll, grid, log=print):
    """Roads/buildings (OSM 2019) and forest (CLMS LC100) from ndvi_masks, on our grid.

    Returns None when the masks are unavailable (e.g. outside the Noord-Brabant
    OSM extract); the scan then runs on BRP alone.
    """
    try:
        from ndvi_masks import masks_for_bbox
        transform, layers = masks_for_bbox(tuple(bbox_ll))
    except Exception as error:  # noqa: BLE001 - masks are optional context
        log(f"  masks unavailable ({type(error).__name__}: {error}); continuing with BRP only")
        return None
    out = {}
    for key in ("roads", "buildings", "forest"):
        dst = np.zeros((grid.height, grid.width), dtype="uint8")
        reproject(layers[key].astype("uint8"), dst, src_transform=transform, src_crs="EPSG:32631",
                  dst_transform=grid.transform, dst_crs=grid.crs, resampling=Resampling.nearest)
        out[key] = dst.astype(bool)
    out["excluded"] = out["roads"] | out["buildings"]
    log(f"  masks: {int(out['excluded'].sum())} road/building px excluded, "
        f"{int(out['forest'].sum())} forest px")
    return out


def residuals(ndvi, labels, radius_px, forest=None, min_parcel_px=5):
    """NDVI minus field median (inside parcels) or local non-parcel mean (outside).

    Outside parcels, forest pixels are compared with forest and the rest with
    the rest when a forest mask is given.
    """
    ref = np.full(ndvi.shape, np.nan, dtype="float32")
    valid = np.isfinite(ndvi)
    inside = (labels > 0) & valid
    if inside.any():
        ids = np.unique(labels[inside])
        med = ndimage.median(ndvi[inside], labels[inside], index=ids)
        cnt = ndimage.sum(np.ones(inside.sum()), labels[inside], index=ids)
        table = np.full(labels.max() + 1, np.nan, dtype="float32")
        table[ids] = np.where(cnt >= min_parcel_px, med, np.nan)
        ref = np.where(labels > 0, table[np.maximum(labels, 0)], np.nan)
    size = 2 * radius_px + 1
    groups = [np.ones(labels.shape, bool)] if forest is None else [forest, ~forest]
    for group in groups:
        outside = (labels == 0) & valid & group
        total = ndimage.uniform_filter(np.where(outside, ndvi, 0).astype("float64"), size, mode="constant")
        count = ndimage.uniform_filter(outside.astype("float64"), size, mode="constant")
        local = np.where(count * size * size >= 30, total / np.maximum(count, 1e-9), np.nan)
        ref = np.where((labels == 0) & group, local, ref)
    return ndvi - ref


def seasonal(values, min_scenes=2):
    supported = np.isfinite(values).sum(axis=0) >= min_scenes
    med = np.full(values.shape[1:], np.nan, dtype=values.dtype)
    med[supported] = np.nanmedian(values[:, supported], axis=0)
    return med


def same_reference(left, right):
    """Whether pixels use comparable field or non-field references in two years."""
    return ((left == 0) & (right == 0)) | ((left > 0) & (right > 0))


def scan(bbox_ll, year, window, baseline_years, radius, z_thr, drop_thr, min_pixels,
         sigma_floor, name, use_masks=True, log=print):
    west, south, east, north = bbox_ll
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("bbox is west,south,east,north in WGS84")
    footprint = segmentize(box(*bbox_ll), max(east - west, north - south) / 32)

    def project_footprint(crs):
        to_utm = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform
        return shp_transform(to_utm, footprint)

    first = year - baseline_years
    items = s2.search(bbox_ll, f"{first}-01-01", f"{year + 1}-12-31")
    items = [it for it in items if in_window(it["properties"]["datetime"][:10], window)]
    tile, items, grid = s2.pick_tile(items, lambda crs: project_footprint(crs).bounds)
    log(f"{name}: tile {tile}, {len(items)} scenes {first}-{year + 1}, window {window}")
    stack = s2.load_stack(items, grid, f"scan-{name}", log=log)
    aoi = project_footprint(grid.crs)
    in_aoi = geometry_mask([mapping(aoi)], (grid.height, grid.width), grid.transform, invert=True)
    years = sorted({int(d[:4]) for d in stack.dates})
    fields = parcel_rasters(bbox_ll, years, grid)
    radius_px = int(round(radius / 10))
    masks = static_masks(bbox_ll, grid, log) if use_masks else None
    forest = masks["forest"] if masks else None
    if masks:
        # Roads and buildings neither raise alerts nor enter any reference.
        stack.ndvi[:, masks["excluded"]] = np.nan

    by_year_r, by_year_ndvi = {}, {}
    for y in years:
        idx = [i for i, d in enumerate(stack.dates) if int(d[:4]) == y]
        labels = fields[y][0]
        r = np.stack([residuals(stack.ndvi[i], labels, radius_px, forest) for i in idx])
        by_year_r[y] = seasonal(r)
        by_year_ndvi[y] = seasonal(stack.ndvi[idx])
        log(f"  {y}: {len(idx)} scenes")
    base_years = [y for y in range(first, year) if y in by_year_r]
    if len(base_years) < 2 or year not in by_year_r:
        raise SystemExit("need the analysis year and at least two baseline years")
    labels_now, parts_now = fields[year]
    past = np.stack([np.where(same_reference(fields[y][0], labels_now), by_year_r[y], np.nan)
                     for y in base_years])
    base_r = seasonal(past)
    sigma = MAD_TO_SIGMA * seasonal(np.abs(past - base_r))
    past_ndvi = np.stack([by_year_ndvi[y] for y in base_years])
    base_ndvi = seasonal(np.where(np.isfinite(past), past_ndvi, np.nan))
    drop = by_year_r[year] - base_r
    ndvi_drop = base_ndvi - by_year_ndvi[year]
    z = drop / np.maximum(sigma, sigma_floor)
    drop_next = None
    if year + 1 in by_year_r:
        compatible = same_reference(labels_now, fields[year + 1][0])
        drop_next = np.where(compatible, by_year_r[year + 1] - base_r, np.nan)

    to_ll = Transformer.from_crs(grid.crs, "EPSG:4326", always_xy=True).transform
    features = []

    # (1) patches inside fields or in non-field land
    hit = in_aoi & (z <= z_thr) & (drop <= drop_thr) & (base_ndvi >= 0.4) & (ndvi_drop > 0)
    lab, n = ndimage.label(hit, structure=np.ones((3, 3)))
    for k in range(1, n + 1):
        region = lab == k
        px = int(region.sum())
        if px < min_pixels:
            continue
        poly = unary_union([shape(g) for g, v in shapes(region.astype("uint8"), mask=region,
                                                         transform=grid.transform) if v == 1])
        poly = poly.intersection(aoi)
        in_parcel = labels_now[region]
        pid = np.bincount(in_parcel[in_parcel > 0]).argmax() if (in_parcel > 0).any() else 0
        props = {
            "kind": "patch",
            "score": round(float(-np.nanmedian(z[region])), 2),
            "ndvi_drop": round(float(np.median(ndvi_drop[region])), 3),
            "residual_drop": round(float(-np.median(drop[region])), 3),
            "ndvi_now": round(float(np.nanmedian(by_year_ndvi[year][region])), 3),
            "ndvi_baseline": round(float(np.nanmedian(base_ndvi[region])), 3),
            "area_m2": round(poly.area),
            "land": (f"BRP: {parts_now[pid - 1]['crop']}" if pid else
                     ("forest (CLMS), outside BRP fields" if forest is not None and forest[region].mean() > 0.5
                      else "outside BRP fields")),
        }
        if drop_next is not None:
            observed = drop_next[region]
            if np.count_nonzero(np.isfinite(observed)) * 2 >= px:
                props["recovered_next_year"] = bool(np.nanmedian(observed) > drop_thr / 2)
        features.append((shp_transform(to_ll, poly), props))

    # (2) whole fields vs fields with the same crop this year
    crop_of = {i + 1: p["code"] for i, p in enumerate(parts_now)}
    field_ndvi, field_areas = {}, {}
    to_utm = Transformer.from_crs("EPSG:4326", grid.crs, always_xy=True).transform
    pixel_area = abs(grid.transform.determinant)
    for pid in np.unique(labels_now[in_aoi & (labels_now > 0)]):
        area = shp_transform(to_utm, parts_now[pid - 1]["geometry"]).area
        vals = by_year_ndvi[year][in_aoi & (labels_now == pid)]
        required = max(20, MIN_FIELD_FRACTION * area / pixel_area)
        if np.isfinite(vals).sum() >= required:
            field_ndvi[pid] = float(np.nanmedian(vals))
            field_areas[pid] = area
    groups = defaultdict(list)
    for pid, v in field_ndvi.items():
        groups[crop_of[pid]].append(v)
    for pid, v in field_ndvi.items():
        peers = groups[crop_of[pid]]
        if len(peers) < 5:
            continue
        centre = float(np.median(peers))
        spread = max(MAD_TO_SIGMA * float(np.median(np.abs(np.array(peers) - centre))), sigma_floor)
        fz = (v - centre) / spread
        if fz <= z_thr and v - centre <= drop_thr:
            part = parts_now[pid - 1]
            features.append((part["geometry"], {
                "kind": "field", "score": round(-fz, 2), "ndvi_drop": round(centre - v, 3),
                "ndvi_now": round(v, 3), "ndvi_baseline": round(centre, 3),
                "area_m2": round(field_areas[pid]),
                "land": f"BRP: {part['crop']} (compared with {len(peers)} fields of the same crop)",
            }))

    features.sort(key=lambda f: -f[1]["score"])
    out = []
    for rank, (geom, props) in enumerate(features, 1):
        c = geom.centroid
        props.update(rank=rank, lon=round(c.x, 6), lat=round(c.y, 6), year=year,
                     window=f"{window[0]}/{window[1]}",
                     baseline_years=f"{base_years[0]}-{base_years[-1]}")
        out.append({"type": "Feature", "geometry": mapping(geom), "properties": props})

    folder = OUT_DIR / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "alerts.geojson").write_text(json.dumps(
        {"type": "FeatureCollection", "features": out}, ensure_ascii=False, indent=1))
    preview(folder / "preview.png", name, base_ndvi, by_year_ndvi[year], z, hit, labels_now, z_thr)
    log(f"  {sum(f['properties']['kind'] == 'patch' for f in out)} patches, "
        f"{sum(f['properties']['kind'] == 'field' for f in out)} fields -> {folder / 'alerts.geojson'}")
    return out


def preview(path, name, base, now, z, hit, labels, z_thr):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    edges = ndimage.morphological_gradient(np.maximum(labels, 0), size=2) > 0
    fig, axes = plt.subplots(1, 3, figsize=(16, 5.6))
    panels = ((base, "NDVI, baseline years (seasonal median)", dict(vmin=0, vmax=0.9, cmap="YlGn")),
              (now, "NDVI, analysis year", dict(vmin=0, vmax=0.9, cmap="YlGn")),
              (z, f"residual z (≤ {z_thr} = candidate); outlines = patches", dict(vmin=-8, vmax=8, cmap="RdBu")))
    for ax, (data, title, kw) in zip(axes, panels):
        im = ax.imshow(data, **kw)
        ax.contour(edges, levels=[0.5], colors="0.3", linewidths=0.3)
        ax.set_title(title, fontsize=10); ax.set_xticks([]); ax.set_yticks([])
        fig.colorbar(im, ax=ax, shrink=0.8)
    axes[2].contour(hit, levels=[0.5], colors="k", linewidths=1)
    fig.suptitle(f"{name} — grey lines: BRP field boundaries")
    fig.tight_layout()
    fig.savefig(path, dpi=100)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bbox", required=True, help="west,south,east,north in lon/lat")
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--window", nargs=2, default=["04-01", "09-30"], metavar=("MM-DD", "MM-DD"))
    parser.add_argument("--baseline-years", type=int, default=3)
    parser.add_argument("--radius", type=float, default=250, help="m, reference outside BRP parcels")
    parser.add_argument("--z", type=float, default=-4.0)
    parser.add_argument("--drop", type=float, default=-0.15, help="min NDVI drop of the residual")
    parser.add_argument("--min-pixels", type=int, default=4, help="min patch size, 10x10 m pixels")
    parser.add_argument("--sigma-floor", type=float, default=0.03)
    parser.add_argument("--name", required=True)
    parser.add_argument("--no-masks", action="store_true",
                        help="skip OSM roads/buildings and CLMS forest from ndvi_masks")
    args = parser.parse_args()
    bbox = tuple(float(v) for v in args.bbox.split(","))
    scan(bbox, args.year, tuple(args.window), args.baseline_years, args.radius, args.z, args.drop,
         args.min_pixels, args.sigma_floor, args.name, use_masks=not args.no_masks)


if __name__ == "__main__":
    main()
