"""Anomaly score for a site-minus-neighbours NDVI series.

The difference between the site and its neighbours is modelled on the
baseline period as a level plus an annual harmonic, so that a site that is
always a bit browner than its neighbours, or browner only in winter, is not
an anomaly. A scene is anomalous when its residual is far below what the
baseline allows; an alert needs several anomalous scenes in a row.
"""

from __future__ import annotations

from datetime import date

import numpy as np

MAD_TO_SIGMA = 1.4826


def day_of_year(dates):
    return np.array([date.fromisoformat(d).timetuple().tm_yday for d in dates], float)


def _design(doy):
    angle = 2 * np.pi * doy / 365.25
    return np.column_stack([np.ones_like(angle), np.cos(angle), np.sin(angle)])


def fit_baseline(dates, delta, in_baseline):
    """Robust harmonic fit of delta on baseline scenes. Returns coefficients and sigma."""
    x = _design(day_of_year(dates))
    use = in_baseline & np.isfinite(delta)
    if use.sum() < 12:
        raise ValueError(f"only {int(use.sum())} baseline scenes, need 12")
    for _ in range(3):  # drop gross outliers (missed clouds) and refit
        coef, *_ = np.linalg.lstsq(x[use], delta[use], rcond=None)
        resid = delta - x @ coef
        centred = np.abs(resid - np.median(resid[use]))
        sigma = MAD_TO_SIGMA * np.median(centred[use])
        inliers = use & (centred <= 4 * max(sigma, 0.01))
        if inliers.sum() < 12 or np.array_equal(use, inliers):
            break
        use = inliers
    sigma = max(sigma, 0.01)  # NDVI noise floor; avoid huge z on very stable sites
    return coef, sigma


def score(dates, delta, baseline_end, z_alert=-3.0, run=3):
    """Per-scene expected delta, z-score and alert flag.

    baseline_end: ISO date; scenes before it form the baseline.
    run: number of consecutive valid scenes whose median z must be <= z_alert.
    """
    in_baseline = np.array([d < baseline_end for d in dates])
    coef, sigma = fit_baseline(dates, delta, in_baseline)
    expected = _design(day_of_year(dates)) @ coef
    z = (delta - expected) / sigma
    rolling = np.full(len(z), np.nan)
    valid = np.flatnonzero(np.isfinite(z))
    for k in range(run - 1, len(valid)):
        rolling[valid[k]] = np.median(z[valid[k - run + 1:k + 1]])
    alert = np.isfinite(rolling) & (rolling <= z_alert)
    return {"expected": expected, "z": z, "rolling_z": rolling, "alert": alert,
            "level": float(coef[0]), "amplitude": float(np.hypot(coef[1], coef[2])),
            "sigma": float(sigma), "baseline_scenes": int(in_baseline.sum())}
