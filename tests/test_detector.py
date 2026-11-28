"""Regression tests for area coverage, Sentinel-2 samples and detector decisions."""

import os
import subprocess
import sys
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin
from shapely.geometry import box, shape
from shapely.ops import transform

from detector import s2, scan, site
from detector.score import score


CRS = "EPSG:32631"
ORIGIN = from_origin(500000, 5700000, 10, 10)
TO_WGS84 = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)


def write_band(path, data, mask=None):
    height, width = data.shape
    with rasterio.open(path, "w", driver="GTiff", width=width, height=height, count=1,
                       dtype=data.dtype, crs=CRS, transform=ORIGIN, nodata=0) as dst:
        dst.write(data, 1)
        if mask is not None:
            dst.write_mask(mask.astype("uint8") * 255)


def item(tile, day, *, sequence=0, cloud=0, red=None):
    return {"id": f"S2A_{tile}_{day.replace('-', '')}_{sequence}_L2A",
            "properties": {"datetime": day + "T10:00:00Z", "eo:cloud_cover": cloud},
            "assets": {"red": {"href": str(red)}}}


def parcel(west, south, east, north):
    return {"geometry": transform(TO_WGS84.transform, box(west, south, east, north)),
            "crop": "grass", "code": 1}


class SceneTests(unittest.TestCase):
    def test_selects_full_coverage_and_rejects_partial_only(self):
        with TemporaryDirectory() as temp:
            small, large = (Path(temp) / name for name in ("small.tif", "large.tif"))
            write_band(small, np.full((10, 5), 1000, dtype="uint16"))
            write_band(large, np.full((10, 10), 1000, dtype="uint16"))
            partial = [item("31UET", day, red=small) for day in ("2024-04-10", "2024-04-20")]
            full = item("31UFT", "2024-04-10", red=large)

            def bounds(_):
                return (500010, 5699910, 500080, 5699990)

            tile, items, grid = s2.pick_tile(partial + [full], bounds)
            self.assertEqual((tile, items), ("31UFT", [full]))
            self.assertGreaterEqual(grid.width, 7)
            with self.assertRaisesRegex(ValueError, "Split it"):
                s2.pick_tile(partial, bounds)

    def test_refreshes_early_catalog_and_filters_the_newest_processing(self):
        bbox = (4.3, 51.51, 4.32, 51.53)
        older = item("31UET", "2024-03-12", cloud=70)
        newest = item("31UET", "2024-03-12", sequence=1, cloud=95)
        later = item("31UET", "2024-09-20")
        captured_at = datetime(2024, 6, 1, tzinfo=UTC).timestamp()
        with TemporaryDirectory() as temp, patch.object(s2, "CACHE_DIR", Path(temp)):
            with patch.object(s2.requests, "Session") as session, patch.object(s2.time, "time") as now:
                get = session.return_value.get
                get.return_value.json.side_effect = [
                    {"features": [older, newest], "links": []},
                    {"features": [older, newest, later], "links": []},
                ]
                self.assertEqual(s2.search(bbox, "2024-01-01", "2024-12-31"), [])
                (snapshot,) = Path(temp).rglob("*.json")
                os.utime(snapshot, (captured_at, captured_at))
                now.return_value = captured_at + s2.CATALOG_TTL_SECONDS - 1
                self.assertEqual(s2.search(bbox, "2024-01-01", "2024-12-31"), [])
                now.return_value += 2
                self.assertEqual(s2.search(bbox, "2024-01-01", "2024-12-31"), [later])
        self.assertEqual(get.call_count, 2)

    def test_cli_imports_without_osmium(self):
        script = """
import sys
sys.modules["osmium"] = None
from detector import scan, site
assert callable(scan.main) and callable(site.main)
assert "ndvi_sites" not in sys.modules
"""
        subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1], check=True)

    def test_preserves_zero_reflectance_and_excludes_band_mask(self):
        grid = s2.Grid(CRS, ORIGIN, 3, 1)
        with TemporaryDirectory() as temp:
            red, nir, scl = (Path(temp) / name for name in ("red.tif", "nir.tif", "scl.tif"))
            write_band(red, np.array([[1000, 1500, 1500]], dtype="uint16"), np.array([[1, 0, 1]]))
            write_band(nir, np.full((1, 3), 3000, dtype="uint16"))
            write_band(scl, np.full((1, 3), 4, dtype="uint8"))
            scene = item("31UET", "2024-04-10")
            scene["assets"] = {
                name: {"href": str(path), "raster:bands": [{"scale": .0001, "offset": -.1}]}
                for name, path in (("red", red), ("nir", nir), ("scl", scl))
            }
            ndvi, _ = s2.read_chip(scene, grid)
        np.testing.assert_allclose(ndvi, [[1.0, np.nan, .6]])


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.grid = s2.Grid(CRS, ORIGIN, 30, 20)
        self.bbox = TO_WGS84.transform_bounds(500000, 5699800, 500300, 5700000)
        self.non_field = np.zeros((20, 30), dtype="int32")
        self.green = np.full(self.non_field.shape, .8, dtype="float32")
        self.patch = np.s_[8:11, 8:11]

    def run_scan(self, values, *, fields=None, bbox=None):
        dates = [f"{year}-06-{day:02}" for year in values for day in (10, 20)]
        observations = np.stack([arr for arr in values.values() for _ in range(2)])
        stack = s2.Stack(dates, dates[:], observations, self.grid)
        if fields is None:
            fields = {year: (self.non_field, []) for year in values}
        with TemporaryDirectory() as temp, patch.object(scan, "OUT_DIR", Path(temp)), \
                patch.object(s2, "search", return_value=[]), \
                patch.object(s2, "pick_tile", return_value=("31UET", [], self.grid)), \
                patch.object(s2, "load_stack", return_value=stack), \
                patch.object(scan, "parcel_rasters", return_value=fields), \
                patch.object(scan, "preview"):
            return scan.scan(bbox or self.bbox, 2024, ("04-01", "09-30"), 3, 50, -4, -.15,
                             4, .03, "fixture", use_masks=False, log=lambda *_: None)

    def test_patch_requires_two_baselines_and_real_ndvi_loss(self):
        missing = self.green.copy()
        missing[self.patch] = np.nan
        loss = self.green.copy()
        loss[self.patch] = .3
        values = {2021: self.green, 2022: missing, 2023: missing, 2024: loss}
        self.assertEqual(self.run_scan(values), [])

        baseline = np.full_like(self.green, .5)
        greener = np.full_like(self.green, .95)
        greener[self.patch] = .55
        values = {2021: baseline, 2022: baseline, 2023: baseline, 2024: greener}
        self.assertEqual(self.run_scan(values), [])

    def test_ndvi_baseline_uses_the_years_with_comparable_residuals(self):
        values = {2021: np.full_like(self.green, .50), 2022: np.full_like(self.green, .60),
                  2023: np.full_like(self.green, .90), 2024: np.full_like(self.green, .95)}
        values[2024][self.patch] = .57
        was_field = self.non_field.copy()
        was_field[self.patch] = 1
        fields = {year: (self.non_field, []) for year in values}
        fields[2023] = (was_field, [parcel(500080, 5699890, 500110, 5699920)])
        self.assertEqual(self.run_scan(values, fields=fields), [])

    def test_recovery_requires_observed_comparable_pixels(self):
        loss = self.green.copy()
        loss[self.patch] = .3
        missing = self.green.copy()
        missing[self.patch] = np.nan
        values = {2021: self.green, 2022: self.green, 2023: self.green, 2024: loss, 2025: missing}
        (feature,) = self.run_scan(values)
        self.assertNotIn("recovered_next_year", feature["properties"])
        self.assertEqual(feature["properties"]["ndvi_drop"], .5)
        self.assertLess(feature["properties"]["residual_drop"], .5)

        field = np.ones_like(self.non_field)
        fields = {year: (self.non_field, []) for year in values}
        fields[2025] = (field, [parcel(500000, 5699800, 500300, 5700000)])
        values[2025] = self.green
        (feature,) = self.run_scan(values, fields=fields)
        self.assertNotIn("recovered_next_year", feature["properties"])
        (feature,) = self.run_scan(values)
        self.assertTrue(feature["properties"]["recovered_next_year"])

    def test_patch_polygons_are_clipped_to_the_aoi(self):
        loss = self.green.copy()
        loss[self.patch] = .3
        bbox = TO_WGS84.transform_bounds(500092, 5699800, 500300, 5700000)
        (feature,) = self.run_scan({2021: self.green, 2022: self.green, 2024: loss}, bbox=bbox)
        self.assertTrue(box(*bbox).buffer(1e-8).covers(shape(feature["geometry"])))
        self.assertLess(feature["properties"]["area_m2"], 600)

    def test_whole_field_requires_coverage_for_the_candidate_and_peers(self):
        labels = self.non_field.copy()
        parts = []
        for i in range(5):
            start = i * 6
            labels[5:10, start:start + 5] = i + 1
            left = 500000 + 10 * start
            parts.append(parcel(left, 5699900, left + 50, 5699950))
        current = self.green.copy()
        current[labels == 1] = .2
        values = {2021: self.green, 2022: self.green, 2024: current}
        fields = {year: (labels, parts) for year in values}
        (feature,) = self.run_scan(values, fields=fields)
        self.assertEqual(feature["properties"]["kind"], "field")
        for i in (0, 1):
            with self.subTest(field=i):
                clipped = parts[:]
                left = 500000 + i * 60
                clipped[i] = parcel(left, 5699600, left + 50, 5699950)
                fields[2024] = (labels, clipped)
                self.assertEqual(self.run_scan(values, fields=fields), [])

    def test_shared_rim_removes_both_labels(self):
        parts = [parcel(500000, 5699800, 500040, 5700000),
                 parcel(500040, 5699800, 500080, 5700000)]
        with patch.object(scan.brp, "parcels", return_value=parts):
            labels, _ = scan.parcel_rasters(self.bbox, [2024], self.grid)[2024]
        self.assertEqual(labels[5, :6].tolist(), [1, 1, 1, -1, -1, 2])


class SiteTests(unittest.TestCase):
    def test_outlier_clipping_keeps_a_valid_seasonal_model(self):
        dates = [(date(2020, 1, 1) + timedelta(days=17 * i)).isoformat() for i in range(21)]
        deltas = np.zeros(21)
        deltas[[0, 7, 14]] = .9
        model = score(dates, deltas, "2021-01-01")
        self.assertTrue(np.isfinite(model["z"]).all())
        self.assertAlmostEqual(model["level"], 0)
        self.assertEqual(model["sigma"], .01)

    def test_site_summary_counts_only_events_at_or_after_the_event(self):
        dates = ["2023-09-20", "2023-10-15", "2024-03-20", "2025-03-22"]
        grid = s2.Grid(CRS, ORIGIN, 1, 1)
        stack = s2.Stack(dates, dates[:], np.ones((4, 1, 1), dtype="float32"), grid)
        flags = np.array([False, True, True, True])
        model = {"expected": np.zeros(4), "z": np.where(flags, -5., 0.),
                 "rolling_z": np.where(flags, -5., 0.), "alert": flags,
                 "baseline_scenes": 1, "level": 0., "sigma": .03}
        site_info = {"case_id": "fixture", "date_from": "2024-03-20",
                     "geometry": box(4, 51, 4.01, 51.01)}
        mask = np.ones((1, 1), dtype=bool)
        with TemporaryDirectory() as temp, patch.object(site, "OUT_DIR", Path(temp)), \
                patch.object(s2, "search", return_value=[]), \
                patch.object(s2, "pick_tile", return_value=("31UET", [], grid)), \
                patch.object(s2, "load_stack", return_value=stack), \
                patch.object(site, "masks_for", return_value=(mask, mask)), \
                patch.object(site, "neighbour_series", return_value=(np.ones(4), np.ones(4), np.ones(4), 1)), \
                patch.object(site, "score", return_value=model), patch.object(site, "plot"):
            result = site.run_site(site_info, [], "2023-01-01", "2026-01-01", 20, 300, 180,
                                   log=lambda *_: None)
        self.assertEqual(result["first_alert"], "2023-10-15")
        self.assertEqual(result["alerts_near_event"], 1)


if __name__ == "__main__":
    unittest.main()
