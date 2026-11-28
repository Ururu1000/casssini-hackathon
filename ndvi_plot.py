"""Plot measured curves and the inspection flags stored in the two result CSV files."""

import argparse
import csv
from datetime import date
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

from ndvi_sites import ROOT

PILOT = {
    "nl-halsteren-2021": ("Halsteren · лес", "2021-03-23", "2021-03-23"),
    "nl-rijsbergen-2020": ("Rijsbergen · лес", "2020-02-01", "2020-03-31"),
    "nl-baarle-q203-2024": ("Baarle-Nassau Q203 · пашня", "2024-03-20", "2024-03-20"),
    "nl-baarle-r765-2024": ("Baarle-Nassau R765 · пашня", "2024-05-21", "2024-05-21"),
    "nl-baarle-gorpeind-field-2024": ("Gorpeind · проба навоза на поверхности", "2024-05-21", "2024-05-21"),
}


def plot(series, scores, output):
    with series.open(encoding="utf-8", newline="") as f:
        observations = list(csv.DictReader(f))
    with scores.open(encoding="utf-8", newline="") as f:
        scored = list(csv.DictReader(f))
    observed = dict.fromkeys(row["case_id"] for row in observations)
    ids = [cid for cid in PILOT if cid in observed] + [cid for cid in observed if cid not in PILOT]
    nrows = max(1, len(ids))
    fig, panels = plt.subplots(nrows, 2, figsize=(12, 2.12 * nrows + 1.35), squeeze=False)
    if not ids:
        for ax in panels[0]:
            ax.set_axis_off()
        fig.text(.5, .5, "Нет пригодных наблюдений за выбранный период", ha="center", va="center")
    colors = {"site": "#116959", "control": "#a2aab4", "gap": "#365885", "alert": "#ba4622"}
    for i, cid in enumerate(ids):
        left, right = panels[i]
        label, start, end = PILOT.get(cid, (cid, None, None))
        rows = [r for r in observations if r["case_id"] == cid]
        x = [date.fromisoformat(r["date"]) for r in rows]
        for key, c in [("control_ndvi", "control"), ("site_ndvi", "site")]:
            left.scatter(x, [float(r[key]) for r in rows], s=11, c=colors[c], alpha=.85, linewidth=0)
        right.axhline(0, color="#a7b0b9", lw=.8)
        right.scatter(x, [float(r["site_minus_control"]) for r in rows], s=12,
                      color=colors["gap"], linewidth=0)
        for r in scored:
            if r["case_id"] == cid and r["role"] == "site" and r["status"] == "alert":
                right.scatter(date.fromisoformat(r["date"]), float(r["gap"]), s=44,
                              marker="D", color=colors["alert"], zorder=4, edgecolor="white", linewidth=.5)
        for ax, lower, upper, ylabel in ((left, -.15, 1.01, "NDVI"),
                                          (right, -.9, .55, "Δ NDVI")):
            data_min, data_max = ax.get_ylim()
            ax.set(ylim=(min(lower, data_min), max(upper, data_max)), ylabel=ylabel)
        left.set_title(label, loc="left", fontweight="bold", fontsize=11, pad=4)
        right.set_title("Участок минус соседний контроль", loc="left", fontsize=10, pad=4)
        for ax in (left, right):
            if start is not None:
                a, b = date.fromisoformat(start), date.fromisoformat(end)
                ax.axvline(a, color="#83669c", ls=":", lw=1.2, zorder=0)
                if a != b:
                    ax.axvspan(a, b, color="#a88bbd", alpha=.17)
            if cid == "nl-halsteren-2021":
                ax.axvspan(date(2023, 11, 1), date(2024, 1, 1), color="#e6b657", alpha=.35)
            ax.xaxis.set_major_locator(mdates.YearLocator())
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
            ax.tick_params(labelsize=8)
            ax.grid(axis="y", alpha=.2)
            ax.spines[["top", "right"]].set_visible(False)
    if ids:
        title = "Sentinel-2  ·  Состояние растительности"
        if ids == list(PILOT):
            title += " на пяти площадках"
        fig.suptitle(title, x=.065, ha="left", y=.988, fontsize=17, fontweight="bold")
        legend = [Line2D([], [], ls="", marker="o", color=colors[k], label=t, markersize=5)
                  for k, t in (("site", "Участок"), ("control", "Соседний контроль"))]
        legend += [Line2D([], [], ls=":", color="#83669c", label="Обнаружение, жалобы или проба"),
                   Patch(facecolor="#ead19a", label="Санация в Halsteren"),
                   Line2D([], [], ls="", marker="D", color=colors["alert"], markersize=5, label="Повторный сигнал")]
        fig.legend(handles=legend, loc="upper left", bbox_to_anchor=(.059,.958), ncol=5,
                   fontsize=9, frameon=False, handlelength=1.5, columnspacing=1.2)
        fig.subplots_adjust(left=.07, right=.985, top=.905, bottom=.045, wspace=.23, hspace=.58)
        fig.text(.07, .009, "Одна точка — одна пригодная дата. Источники: Copernicus Sentinel-2 L2A, CLMS LC100 и OpenStreetMap.",
                 color="#414b55", fontsize=9)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=165)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=ROOT / "docs")
    args = parser.parse_args()
    plot(args.dir / "ndvi_series.csv", args.dir / "ndvi_scores.csv", args.dir / "ndvi_series.png")
