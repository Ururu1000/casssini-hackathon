"""Regression checks for scientific decisions that change the meaning of an alert."""

import csv
import os
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import osmium
import rasterio
from rasterio.enums import ColorInterp
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from shapely.geometry import Point, box

from ndvi_anomaly import SCORE_FIELDS, alert_areas, evaluate, seasonal_distance
from ndvi_masks import masks_for_bbox
from ndvi_openeo import rows_from_backend
from ndvi_plot import plot
from ndvi_sites import CLMS_NODATA, CRS, on_grid, osm_features, project, static_layers
from ndvi_timeseries import CATALOG_TTL_SECONDS, SERIES_FIELDS, catalog, measure


def observations(days, cover="forest"):
    history = [(f"{year}-06-{day:02}", .79, .80) for year in (2018, 2019, 2020)
               for day in (1, 15)]
    return [{"date": day, "site_ndvi": target, "control_ndvi": control, "placebo_ndvi": .80,
             "case_id": "case", "reference_end": 2020, "cover": cover, "scene_id": day}
            for day, target, control in history + days]


def site(rows):
    return [r for r in evaluate(rows) if r["role"] == "site"]


class DecisionTests(unittest.TestCase):
    def test_persistence_no_backdating_or_future_leakage(self):
        rows = observations([("2021-06-01", .52, .80), ("2021-06-04", .50, .80),
                             ("2021-06-10", .48, .81)])
        out = site(rows)
        self.assertEqual([s["status"] for s in out[-3:]], ["watch", "watch", "alert"])
        self.assertEqual(out[-3:], site(list(reversed(rows)))[-3:])
        self.assertEqual(out[-2]["baseline_gap"], -.01)
        self.assertEqual(out[:-1], site(rows[:-1]))
        geo = alert_areas(out, [SimpleNamespace(case_id="case", geometry=box(4, 51, 4.01, 51.01))])
        self.assertEqual(geo["features"][0]["properties"]["confirmed_on"], "2021-06-10")

    def test_widespread_drought_and_cropland_do_not_alert(self):
        region = site(observations([("2021-06-01", .49, .50), ("2021-06-10", .49, .50)]))
        self.assertEqual(region[-1]["status"], "within_thresholds")
        fields = site(observations([("2021-06-01", .50, .80), ("2021-06-10", .49, .80)], "cropland"))
        self.assertEqual((fields[-1]["raw_candidate"], fields[-1]["status"]), (1, "cropland_diagnostic"))

    def test_sparse_history_missing_values_and_long_gap(self):
        obs = observations([("2021-05-14", .5, .8), ("2021-06-29", .5, .8)])
        self.assertEqual(site(obs)[-1]["status"], "watch")
        short = [r for r in obs if not r["date"].startswith(("2018", "2019"))]
        self.assertEqual(site(short)[-1]["status"], "insufficient_history")
        obs[-1]["site_ndvi"] = ""
        self.assertEqual(site(obs)[-1]["status"], "insufficient_pixels")
        self.assertEqual(seasonal_distance(date(2019, 12, 31), date(2024, 1, 1)), 1)

    def test_reference_calendar_and_february_29(self):
        self.assertEqual(seasonal_distance(date(2019, 2, 27), date(2021, 3, 31)), 32)
        self.assertEqual(seasonal_distance(date(2020, 2, 27), date(2021, 3, 31)), 33)
        self.assertEqual(seasonal_distance(date(2019, 2, 28), date(2024, 2, 29)), 0)

    def test_inclusive_threshold_and_preconfirmation_peak(self):
        rows = observations([("2021-06-01", .55, .80), ("2021-06-10", .60, .80)])
        for row in rows[:-2]:
            row["site_ndvi"] = .70
        scores = site(rows)
        self.assertEqual([row["status"] for row in scores[-2:]], ["watch", "alert"])
        geometry = SimpleNamespace(case_id="case", geometry=box(4, 51, 4.01, 51.01))
        episode = alert_areas(scores, [geometry])["features"][0]["properties"]
        self.assertEqual((episode["max_gap_drop"], episode["confirmed_on"]), (.15, "2021-06-10"))

    def test_missing_placebo_does_not_clear_signal(self):
        obs = observations([("2021-06-01", .5, .80), ("2021-06-04", .5, .80), ("2021-06-10", .5, .80)])
        for row, ndvi in zip(obs[-3:], (.5, "", .5)):
            row["placebo_ndvi"] = ndvi
        placebos = [row for row in evaluate(obs) if row["role"] == "placebo"]
        self.assertEqual([row["status"] for row in placebos[-3:]],
                         ["watch", "insufficient_pixels", "alert"])

    def test_no_duplicate_dates_count_as_independent(self):
        rows = observations([])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            site(rows + [rows[0]])


class PixelTests(unittest.TestCase):
    def test_warp_preserves_internal_mask_and_valid_zero(self):
        transform = from_origin(500000, 5700000, 10, 10)
        grid = SimpleNamespace(transform=transform, width=4, height=1)
        with MemoryFile() as mem:
            with mem.open(driver="GTiff", width=3, height=1, count=1, dtype="uint8",
                          crs=CRS, transform=transform, nodata=255) as src:
                src.write(np.array([[40, 0, 255]], dtype="uint8"), 1)
                src.write_mask(np.array([[0, 255, 255]], dtype="uint8"))
            with mem.open() as src:
                data = on_grid(src, grid, masked=True)
        self.assertEqual(data.filled(CLMS_NODATA).tolist(), [[255, 0, 255, 255]])

    def test_warp_uses_explicit_mask_when_source_also_has_alpha(self):
        source_transform = from_origin(500000, 5700000, 10, 10)
        grid = SimpleNamespace(transform=from_origin(499990, 5700000, 5, 10), width=10, height=1)
        with MemoryFile() as mem:
            with mem.open(driver="GTiff", width=3, height=1, count=2, dtype="uint8",
                          crs=CRS, transform=source_transform) as src:
                src.colorinterp = (ColorInterp.gray, ColorInterp.alpha)
                src.write(np.array([[40, 0, 41]], dtype="uint8"), 1)
                src.write(np.array([[255, 255, 0]], dtype="uint8"), 2)
                src.write_mask(np.array([[0, 255, 255]], dtype="uint8"))
            with mem.open() as src:
                data = on_grid(src, grid, masked=True)
        self.assertEqual(data.filled(CLMS_NODATA).tolist(),
                         [[255, 255, 255, 255, 0, 0, 41, 41, 255, 255]])

    def test_landcover_nodata_fits_signed_source(self):
        transform = from_origin(500000, 5700000, 10, 10)
        grid = SimpleNamespace(transform=transform, width=3, height=1)
        with TemporaryDirectory() as temp:
            landcover = Path(temp) / "landcover.tif"
            with rasterio.open(landcover, "w", driver="GTiff", width=3, height=1, count=1,
                               dtype="int8", crs=CRS, transform=transform, nodata=-128) as src:
                src.write(np.array([[40, 0, -128]], dtype="int8"), 1)
            with patch("ndvi_sites.osm_features", return_value=([[]], [[]])):
                (classes, _, _, _), = static_layers([grid], pbf="fixture.pbf", clms=landcover)
        self.assertEqual(classes.tolist(), [[40, 0, CLMS_NODATA]])

    def test_bbox_covers_southern_edge_near_central_meridian(self):
        def layers(grids, *args):
            (grid,) = grids
            empty = np.zeros((grid.height, grid.width), dtype="uint8")
            yield empty, empty, empty, 0

        with patch("ndvi_masks.static_layers", layers):
            transform, masks = masks_for_bbox((2.8, 51.2, 3.2, 51.21))
        south_y = project(Point(3.0, 51.2), "EPSG:4326", CRS).y
        self.assertLessEqual(transform.f + transform.e * masks["landcover"].shape[0], south_y)

    def test_osm_building_can_enclose_search_window(self):
        footprint = project(box(4.009, 51.009, 4.011, 51.011), "EPSG:4326", CRS)
        with TemporaryDirectory() as temp:
            pbf = Path(temp) / "building.osm.pbf"
            with osmium.SimpleWriter(str(pbf)) as writer:
                for index, coords in enumerate(box(4, 51, 4.02, 51.02).exterior.coords[:-1], 1):
                    writer.add_node(osmium.osm.mutable.Node(id=index, location=coords))
                writer.add_way(osmium.osm.mutable.Way(id=1, nodes=[1, 2, 3, 4, 1], tags={"building": "yes"}))
            roads, buildings = osm_features([SimpleNamespace(bounds=footprint.bounds)], pbf)
        self.assertEqual(roads, [[]])
        self.assertEqual(len(buildings[0]), 1)
        self.assertTrue(buildings[0][0].covers(footprint))

    def test_openeo_coverage_and_unique_utc_dates(self):
        masks = {role: np.ones((10, 10), bool) for role in ("site", "control", "placebo")}
        grid = SimpleNamespace(site=SimpleNamespace(case_id="test", cover="forest", reference_end=2020),
                               masks=masks)
        stamps = ["2021-06-01T09:00:00Z", "2021-06-01T10:00:00Z", "2021-06-10T10:00:00Z"]
        medians = {day: [[.5], [.8], [.7]] for day in stamps}
        counts = dict(zip(stamps, ([[70], [90], [70]], [[80], [90], [20]], [[45], [80], [80]])))
        rows = rows_from_backend(medians, counts, list(masks), grid)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["site_valid"], rows[0]["site_minus_control"],
                          rows[0]["placebo_ndvi"]), (80, -.3, ""))
        with self.assertRaisesRegex(ValueError, "timestamps differ"):
            rows_from_backend(medians, {}, list(masks), grid)

    def test_scl_bare_ground_nodata_and_fraction(self):
        site_mask = np.zeros((10, 10), bool)
        site_mask[:2] = True
        control = ~site_mask
        grid = SimpleNamespace(site=SimpleNamespace(case_id="test", cover="forest", reference_end=2019),
                               bounds=(0, 0, 100, 100),
                               masks={"site": site_mask, "control": control, "placebo": control})
        meta = {"href": "local", "raster:bands": [{"scale": .0001, "offset": -.1}]}
        scene = {"id": "first", "date": "2020-06-01", "cloud": 4, "offset_applied": True,
                 "assets": {"red": meta, "nir": meta, "scl": meta}}
        def read(current_scene, name, _grid):
            if name == "scl":
                a = np.full((10, 10), 4)
                a[0, :6] = 9
                a[1] = 5
                return a
            nir_values = {"local": 3000, "updated": 2000}
            dn = 1000 if name == "red" else nir_values[current_scene["assets"]["nir"]["href"]]
            a = np.ma.array(np.full((10, 10), dn), mask=np.zeros((10, 10), bool))
            a.mask[0, 7] = True
            return a
        with TemporaryDirectory() as temp, patch("ndvi_timeseries.CACHE", Path(temp)), patch("ndvi_timeseries.band", read):
            row = measure(grid, scene)
            self.assertEqual((row["site_valid"], row["site_total"], row["site_ndvi"]), (13, 20, .5))
            scene["assets"]["nir"] = {**meta, "href": "updated"}
            self.assertEqual(measure(grid, scene)["site_ndvi"], .33333)
            scene["offset_applied"] = False
            self.assertEqual(measure(grid, scene)["site_ndvi"], 1.0)
            grid.masks["site"] = np.zeros_like(site_mask)
            self.assertIsNone(measure(grid, scene))


class CatalogTests(unittest.TestCase):
    def test_catalog_refreshes_snapshot_from_before_month_end(self):
        grid = SimpleNamespace(site=SimpleNamespace(geometry=box(4, 51, 4.1, 51.1)))
        cached_at = datetime(2024, 6, 15, tzinfo=UTC).timestamp()
        with TemporaryDirectory() as temp, patch("ndvi_timeseries.CACHE", Path(temp)):
            with patch("ndvi_timeseries.session") as session, patch("ndvi_timeseries.time.time") as now:
                fetch = session.return_value.get
                fetch.return_value.json.return_value = {"features": [], "links": []}
                self.assertEqual(catalog(grid, 2024, 6), [])
                (snapshot,) = Path(temp).rglob("*.json")
                os.utime(snapshot, (cached_at, cached_at))
                now.return_value = cached_at + CATALOG_TTL_SECONDS - 1
                catalog(grid, 2024, 6)
                self.assertEqual(fetch.call_count, 1)
                now.return_value += 2
                catalog(grid, 2024, 6)
                self.assertEqual(fetch.call_count, 2)


class PlotTests(unittest.TestCase):
    def test_custom_observations_outside_pilot_limits_stay_visible(self):
        with TemporaryDirectory() as temp:
            series, scores, output = (Path(temp) / name for name in ("series.csv", "scores.csv", "plot.png"))
            with series.open("w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=SERIES_FIELDS)
                writer.writeheader()
                writer.writerow({"case_id": "custom", "date": "2024-06-01", "site_ndvi": .90,
                                 "control_ndvi": .25, "site_minus_control": .65})
                writer.writerow({"case_id": "custom", "date": "2024-06-02", "site_ndvi": -.25,
                                 "control_ndvi": .80, "site_minus_control": -1.05})
            with scores.open("w", newline="") as f:
                csv.DictWriter(f, fieldnames=SCORE_FIELDS).writeheader()
            with patch("matplotlib.figure.Figure.savefig", autospec=True) as save:
                plot(series, scores, output)
            left, right = save.call_args.args[0].axes
        self.assertLess(left.get_ylim()[0], -.25)
        self.assertLess(right.get_ylim()[0], -1.05)
        self.assertGreater(right.get_ylim()[1], .65)


if __name__ == "__main__":
    unittest.main()
