# CASSINI Hackathon — satellite detector for drug-lab waste dumping

> This file is the context for people and AI agents joining the project.
> Read it in full before you start. Update the "Status" section when something changes.

## Project goal

Use Copernicus satellite data to find **indirect signs of synthetic drug production**
(amphetamine, MDMA) in Europe, first of all **illegal dumping of chemical waste** in the countryside.

- Production leaves many litres of toxic waste per kg of product. It is poured out in forests, fields
  and ditches or abandoned in drums and vans. A dump burns off the vegetation.
- Prototype region: **the Netherlands and Belgium** — the main hub of synthetic drug production in the EU
  (EUDA/EMCDDA and Europol reports), with many publicly documented dumps (police, municipalities,
  local media). These cases serve as ground truth for testing the detector.
- Customers: environmental inspectorates, police, municipalities, landowners (who pay for the clean-up).

### Key decisions (already made, do not revisit without a reason)

1. **Direct detection of lab gas or vapour emissions does NOT work.** A Sentinel-5P pixel is
   ~5.5×3.5 km and measures only NO₂/SO₂/CO/CH₄/HCHO/aerosols (not solvents or reagents),
   and the emission of one lab is orders of magnitude smaller than a factory stack. Thermal bands (S3 1 km,
   Landsat 100 m) cannot tell a lab from an ordinary building. Do not promise this in the pitch.
2. **We work with indirect signs:** sudden local vegetation die-off
   (a drop in NDVI and other indices) in a natural area that the season, a fire, logging
   or ploughing do not explain. Sentinel-2 (10 m, ~5 days) is the main source; Sentinel-1 (radar) helps under clouds.
3. **Ethics/pitch:** the system outputs "plots to check", not accusations. False positives
   are expected (drought, logging, fertiliser, construction); a person makes the decision.

Fallback alternatives that were discussed: coca/poppy cultivation (as UNODC does), new clearings
in the jungle near rivers (cocaine labs in Latin America).

## Data and APIs (Copernicus Data Space Ecosystem, CDSE)

| API | Used for | Login |
|---|---|---|
| **STAC** `https://stac.dataspace.copernicus.eu/v1` | scene search (428 collections: S1, S2, S3, S5P, DEM, Landsat, MODIS, 221 CLMS layers) | not needed for search and previews |
| **OData** `https://catalogue.dataspace.copernicus.eu/odata/v1` | search and download of whole products (.SAFE) | needed for download |
| **openEO** `openeo.dataspace.copernicus.eu` | server-side processing, download of 10 m chips | needed (OIDC) |
| **Sentinel Hub** | Process/Statistical API, JS evalscripts | needed |
| **S3** `s3://eodata/...` | direct access to raw files | keys `CDSE_S3_ACCESS_KEY`/`CDSE_S3_SECRET_KEY` |

Useful notebook examples:
- https://github.com/Open-EO/openeo-community-examples/tree/main/python (folders `10_getting-started`, `50_thematic-notebooks`)
- https://github.com/eu-cdse/notebook-samples (`openeo/`, `sentinelhub/`, `geo/`)

### Pitfalls we already hit

- openEO: `temporal_extent` must be a pair of dates in the same format (`["2026-10-05", "2026-10-06"]`).
  Mixing a date and a datetime gives `500 TypeError: can't compare datetime.datetime to datetime.date`.
- openEO login: use `authenticate_oidc_device(store_refresh_token=True)`, otherwise the token
  is not stored and every script asks for the browser again. After the first login `authenticate_oidc()` is enough.
  The token lives in `~/.local/share/openeo-python-client/` (outside the repository, one per person).
- STAC: the `sentinel-5p-l2-no2-offl` collection appears with a delay; use `-nrti` for fresh data.
- STAC `/collections` is paginated: use `?limit=500`. Frequent requests can get `429`.
- STAC assets are `s3://` links (login needed); only `thumbnail` (343×343) is public.

## Repository layout

```
explore_cdse.py    # STAC + OData search without login: S2, S5P NO2, S1 for a point
                   #   python3 explore_cdse.py [lon] [lat] [days]
login.py           # openEO login in the browser (device flow), stores the refresh token
fetch_s2_chip.py   # openEO: Sentinel-2 L2A 10 m chip (B02,B03,B04,B08) -> GeoTIFF + PNG
                   #   .venv/bin/python fetch_s2_chip.py 2026-10-05
docs/session-context.md  # summary of the first session: how we reached the decisions, open questions
ndvi_*.py          # NDVI series and detector for known sites, CLMS/OSM masks (docs/ndvi.md)
detector/          # area search for "plots to check" with BRP field parcels (docs/detector.md)
                   #   .venv/bin/python -m detector.scan --bbox W,S,E,N --year 2024 --name <name>
                   #   .venv/bin/python -m detector.ortho <alerts.geojson> <out_dir>  # PDOK aerial photos
live_map/          # in-browser alert map (live_map/README.md)
data/              # output files (in .gitignore)
```

### Environment

```bash
uv venv .venv && uv pip install --python .venv/bin/python openeo pillow rasterio
.venv/bin/python login.py          # once; opens a link to log in to CDSE
```
A CDSE account is free: https://dataspace.copernicus.eu

## Status

- [x] API reconnaissance; access to STAC/OData/openEO verified (November 2026)
- [x] Downloaded a 10 m S2 chip through openEO (test point: the Frankfurter Kreuz motorway junction,
      left over from the dropped idea of counting lorries)
- [x] Ground truth collected for confirmed dumps in NL/BE with dates and georeferencing.
      [Catalogue and sources](docs/dumping_cases.md) · [CSV](docs/dumping_cases.csv) · [Cadastral parcels](docs/dumping_parcels.geojson)
- [x] 289 NDVI observations for five sites. At Halsteren a repeated signal appeared
      after the remediation. [Results and chart](docs/ndvi.md) · [Case review](docs/case_review.csv)
- [x] Pilot detector for given sites verified, with neighbour and seasonal controls,
      SCL, CLMS forest/cropland and OSM roads/buildings. [Code](ndvi_anomaly.py) · [Masks for integration](ndvi_masks.py) · [Signal GeoJSON](docs/ndvi_alerts.geojson)
- [x] Area search for "plots to check": pixel vs its own BRP field and surroundings,
      field vs fields with the same crop, the same season in earlier years, recovery one year later.
      Halsteren: the remediation of the dump site was found. Baarle-Nassau: 18 candidates in an 11.6 km² window,
      the confirmed fields are not visible. [Method and results](docs/detector.md) ·
      [Aerial-photo check of candidates](docs/detector_review.md)
- [x] Interface prototype: map of "plots to check" alerts ([live_map](live_map/README.md))
- [ ] Pitch

## Rules for agents

- Do not commit secrets, tokens or `.env`. Do not commit data (`data/`, `*.tif`).
- Do not add AI authorship lines to commits and PRs (Co-Authored-By and the like).
- Do not invent coordinates or dates of dumps — only from verifiable sources with a link.
- Talk to the team in Russian.
