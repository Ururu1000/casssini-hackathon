# Manual check of candidates against aerial photos

Every `detector.scan` candidate was checked against [PDOK Luchtfoto RGB](https://service.pdok.nl/hwh/luchtfotorgb/wms/v1_0?SERVICE=WMS&REQUEST=GetCapabilities) aerial photos (layers `2023_ortho25`, `2024_ortho25`, `2025_ortho25`, 25 cm). This is what an inspector's work with the detector output looks like: each candidate takes seconds, and most are dismissed for an obvious reason. The panels are built by `detector/ortho.py`; the candidate outline is drawn in red.

Aerial photos on the panels: © Samenwerkingsverband Beeldmateriaal Nederland, distributed through [PDOK](https://www.pdok.nl/introductie/-/article/luchtfoto-pdok) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Candidate outlines are drawn on top of the images. Red lines inside an outline are the boundaries of excluded areas (holes in the polygon).

The classes below are a visual interpretation of the images; there was no field check. Aerial photos are taken once a year, usually in spring or summer. A short-lived event between flights may not show on them.

The classes are also stored in the GeoJSON (`docs/detector_halsteren_2024.geojson`, `docs/detector_baarle_2024.geojson`) in the `review_class` and `review_note` properties. `review_class` values: `remediation`, `construction` (construction, earthworks, clearing), `yard` (yard, garden, working area), `agriculture` (farming practice), `unexplained` (no visible cause, pass on for checking).

## Summary

| Area | Candidates | Construction, earthworks, clearing | Yard, garden, working area | Farming practice and crop | No visible cause |
|---|---:|---:|---:|---:|---:|
| Halsteren 2024 | 2 | 1 (soil excavation during remediation) | 1 (horse paddock) | 0 | 0 |
| Baarle-Nassau 2024 | 18 | 5 | 4 | 6 | 3 |

There are no confirmed dumps among the candidates. At Halsteren the detector found the remediation of the dump site. Three Baarle-Nassau candidates have no obvious explanation. They are worth checking on site.

## Halsteren

| No. | Area | What is visible |
|---|---:|---|
| 1 | 600 m² | Grassland by a riding arena. In 2024–2025 the grass is trampled down to bare ground, looks like a paddock or a horse area. |
| 2 | 2100 m² | Felling and soil excavation in the forest at the waste pit (remediation November–December 2023). In 2024 a stockpile of excavated sand is visible to the west; in 2025 machinery stands there. |

![Halsteren No. 2: remediation of the dump site](detector_ortho/halsteren_02.jpg)

![Halsteren No. 1: paddock by a riding arena](detector_ortho/halsteren_01.jpg)

## Baarle-Nassau

| No. | Type | Area | What is visible | Class |
|---|---|---:|---|---|
| 1 | patch | 600 m² | Business yard; in 2024–2025 the area is filled with stored items | yard |
| 2 | patch | 1100 m² | Garden by a house, cleared to bare ground in 2024; earthworks in the field next to it | yard |
| 3 | patch | 500 m² | Strip by a stable and riding arena | yard |
| 4 | patch | 800 m² | Yard behind houses; a new building there in 2025 | construction |
| 5 | patch | 12,400 m² | New housing block, construction 2024–2025 | construction |
| 6 | field | 4.6 ha | Temporary grassland: bare arable land in 2023, young sowing in 2024 | agriculture |
| 7 | patch | 2000 m² | Strip in a field near a farm, no visible cause | unexplained |
| 8 | patch | 400 m² | Square disturbed patch in a maize field on the 2024 image, gone in 2025 | unexplained |
| 9 | patch | 800 m² | Dark patch at a field edge next to houses in 2024 | unexplained |
| 10 | field | 9.0 ha | Temporary grassland, mown or harvested in 2025 | agriculture |
| 11 | patch | 4195 m² | Vacant lot behind houses: green in 2023, cleared to sand in 2024–2025 | clearing |
| 12 | patch | 700 m² | House plot in the forest, changes in the garden | yard |
| 13 | patch | 600 m² | Edge of the building site of a new housing block | construction |
| 14 | patch | 600 m² | Track or ditch across a maize field in 2024 | agriculture |
| 15 | patch | 400 m² | Grassland strip under a different use in 2024 | agriculture |
| 16 | patch | 400 m² | Forest edge by earthworks in the neighbouring field in 2024 | earthworks |
| 17 | field | 4.3 ha | Potatoes, uneven field | agriculture |
| 18 | field | 3.0 ha | Potatoes, green patch in the middle of the field in 2024 | agriculture |

![Baarle-Nassau No. 8: patch in a maize field in 2024, no visible cause](detector_ortho/baarle_08.jpg)

![Baarle-Nassau No. 5: construction of a housing block](detector_ortho/baarle_05.jpg)

![Baarle-Nassau No. 11: clearing of a vacant lot](detector_ortho/baarle_11.jpg)

![Baarle-Nassau No. 16: earthworks next to a forest edge](detector_ortho/baarle_16.jpg)

![Baarle-Nassau No. 6: temporary grassland, new sowing](detector_ortho/baarle_06.jpg)

## What follows

- **The detector output is quick to check.** A window of about 11.6 km² of countryside (about 7.6 km² of BRP fields) produced 18 candidates; they can be reviewed in about 10 minutes using public aerial photos.
- **False positives come in three types:** construction and earthworks, yards and working areas, farming practice. The first two can be filtered out automatically with up-to-date building data (BAG, Top10NL) and building permits. Our OSM masks come from a 2019 archive, so new housing blocks are not in them.
- **The three unexplained candidates**, No. 8 first of all, are exactly the "plots to check" the system should pass on to a person. No conclusion about a dump can be drawn from them.
