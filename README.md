# Spilltrace

**Satellite screening of unexplained vegetation loss — find the sites that need a closer look.**

CASSINI Hackathon · EU Space for Peace and Resilience · Challenge #3 — Countering transnational crime and terrorism with space data.

## Idea

When vegetation changes across a large area, it can be hard to tell which sites need attention. A drop in vegetation cover can follow routine harvesting, forest clearing, construction or chemical contamination.

Spilltrace detects unusual changes in satellite imagery and checks whether seasonal patterns, land-use data or available aerial photos can explain them. When the evidence points to a likely cause, the map shows it. If the change remains unexplained, the system flags it for an operator and provides the location, observation date, affected area and before-and-after imagery. The operator reviews the evidence and decides whether a field visit or sampling is needed.

The same workflow can support forest monitoring, investigation of unexplained vegetation loss and screening for suspected illegal dumping, including waste from illicit drug production.

## How it works

1. **Detect.** Sentinel-2 L2A scenes for the season are compared with the same season in previous years. Each pixel is compared with its own field on the same date (inside agricultural parcels) or with its surroundings (forest, verges, nature), so that harvest, mowing and ploughing, which affect a whole field at once, do not trigger. Whole fields are also compared with fields growing the same crop.
2. **Explain.** Candidates are checked against what is expected on the plot: declared crops and field boundaries (BRP), forest and cropland (CLMS), roads and buildings (OSM), and recovery one year later. Aerial photos (PDOK, 25 cm) show the most common causes in seconds: construction, earthworks, yards, farming practice.
3. **Flag.** Changes that remain unexplained are passed to an operator with location, observation date, affected area, score and before-and-after imagery.
4. **Decide.** The operator decides on a field visit or sampling. Spilltrace produces plots to check, not accusations.

## EU space technologies

- **Copernicus Sentinel-2 Level-2A.** NDVI from the 10 m red (B04) and near-infrared (B08) bands; clouds and shadows masked with the scene classification layer (SCL); recent observations compared with the same season in previous years.
- **Copernicus Land Monitoring Service** (CLMS LC100) for forest and cropland context.
- **Copernicus Data Space Ecosystem** (STAC, openEO) for search and processing; open Sentinel-2 COGs on Earth Search for windowed reads without login.

Supporting open data: BRP crop parcels (RVO via PDOK), PDOK aerial photos (Beeldmateriaal Nederland), OpenStreetMap, PDOK cadastre.

## Results so far

- **Baarle-Nassau, 2024 (historical test).** In a window of about 11.6 km² of farmland, the prototype flagged 18 candidate sites. Aerial-photo review found plausible explanations for 15 (construction and earthworks, yards, farming practice) and left three for follow-up. [Method](docs/detector.md) · [Review](docs/detector_review.md)
- **Halsteren.** At a documented drug-waste pit, the area scan found the remediation (forest clearing and soil excavation, about 2,000 m²).
- **Ground truth.** A catalogue of 22 documented drug-waste dumps in the Netherlands, Belgium and Germany with sources and georeferencing. [Catalogue](docs/dumping_cases.md)

## Limitations

- Spills of a few to a few tens of m² are smaller than a 10 m pixel and are not visible; Spilltrace sees changes of hundreds to thousands of m².
- At the documented dump sites, no signal was visible at the time of the event; what became visible was the later clean-up. There is no confirmed case yet of a dump being found from space before it was found on the ground.
- Clouds limit the number of usable scenes; Sentinel-1 radar is a planned complement.
- Direct detection of drug labs from gas emissions is not possible with Sentinel-5P (pixel ~5.5×3.5 km, wrong species) and is not part of the project.

## Repository layout

```
detector/          # area scan: candidates, BRP context, masks, aerial-photo panels (docs/detector.md)
live_map/          # in-browser map: live scan, detector candidates, before/after comparison (live_map/README.md)
ndvi_*.py          # NDVI series and detector for known sites, CLMS/OSM masks (docs/ndvi.md)
halsteren_ndvi.py  # Halsteren pilot (docs/halsteren.md)
docs/              # method, results, ground-truth catalogue, review
tests/             # unit tests
explore_cdse.py, login.py, fetch_s2_chip.py   # CDSE exploration and openEO login
data/              # output and caches (in .gitignore)
```

## Quick start

```bash
python3 -m venv .venv
.venv/bin/pip install numpy rasterio requests shapely pyproj scipy matplotlib pyogrio osmium pillow openeo

# area scan: ranked GeoJSON of plots to check + preview
.venv/bin/python -m detector.scan --bbox 4.885,51.412,4.935,51.442 --year 2024 --name baarle-2024
# aerial-photo panels (2023/2024/2025) for each candidate
.venv/bin/python -m detector.ortho data/scan/baarle-2024/alerts.geojson data/ortho/baarle-2024

# map
cd live_map && npm ci && npm run dev

# tests
.venv/bin/python -m unittest discover -s tests -p "test_*.py"
```

openEO on CDSE needs a free account (https://dataspace.copernicus.eu); run `.venv/bin/python login.py` once.

Imagery: contains modified Copernicus Sentinel data. Aerial photos © Beeldmateriaal Nederland via PDOK, CC BY 4.0. © OpenStreetMap contributors, ODbL.
