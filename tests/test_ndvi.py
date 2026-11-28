"""Regression checks for scientific decisions that change the meaning of an alert."""

import unittest
from datetime import date
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

import numpy as np
from shapely.geometry import box

from ndvi_anomaly import alert_areas, evaluate, seasonal_distance
from ndvi_openeo import rows_from_backend
from ndvi_timeseries import measure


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

    def test_no_duplicate_dates_count_as_independent(self):
        rows = observations([])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            site(rows + [rows[0]])


class PixelTests(unittest.TestCase):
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
        def read(_scene, name, _grid):
            if name == "scl":
                a = np.full((10, 10), 4)
                a[0, :6] = 9
                a[1] = 5
                return a
            a = np.ma.array(np.full((10, 10), 1000 if name == "red" else 3000),
                            mask=np.zeros((10, 10), bool))
            a.mask[0, 7] = True
            return a
        with TemporaryDirectory() as temp, patch("ndvi_timeseries.CACHE", Path(temp)), patch("ndvi_timeseries.band", read):
            row = measure(grid, scene)
            self.assertEqual((row["site_valid"], row["site_total"], row["site_ndvi"]), (13, 20, .5))
            grid.masks["site"] = np.zeros_like(site_mask)
            self.assertIsNone(measure(grid, scene))


if __name__ == "__main__":
    unittest.main()
