# Facts and figures for the pitch

Reference material: what we did, what our numbers are and where the method stops. Every figure leads to a document in the repository. The team decides the pitch format.

## The problem

- The Netherlands and Belgium are the main hub of synthetic drug production in the EU (EUDA and Europol reports). Production leaves many litres of toxic waste for every kilogram of amphetamine or MDMA. It is poured out in forests, fields and ditches, and municipalities and landowners pay for the clean-up.
- Dumps are found by chance: by smell, through complaints, on patrols. The countryside is huge and inspectors are few.

## What we deliberately do not promise

- **Detecting labs by their gases.** A Sentinel-5P pixel is about 5.5×3.5 km, and the instrument measures NO₂, SO₂, CO and CH₄, not solvents. The emission of one lab is orders of magnitude smaller than that of a factory stack.
- **Detecting the spill itself.** Documented dumps range from 1×9 m (Hamont-Achel) to a few tens of m². A Sentinel-2 pixel is 100 m².
- **Accusations.** The system outputs plots to check; a person makes the decision.

## The data we collected

- **A catalogue of 22 cases** of drug production waste dumps in NL, BE and DE (18 / 3 / 1). Each has a source: Raad van State rulings, courts, police, provinces. It states what the date means (`date_basis`) and the level of evidence: 4 cases with instrumental detection of the substance in the environment, 6 with identified waste, 5 linked to a specific lab. [docs/dumping_cases.md](dumping_cases.md)
- **Georeferencing.** 6 cases have an exact plot, 3 a landmark, 12 only a street or search area, 1 case is anonymised. 4 cases have PDOK cadastral outlines (6 parcels), plus the separate Halsteren pilot. That is all the pixel labels there are for training a model, so we did not train one and built the detector on physics and rules instead.

## What the satellite data showed

**Known sites.** The dump is not visible at the time of the event at any of them. This was checked with two independent methods: [docs/ndvi.md](ndvi.md) — 289 "site–date" observations, and [docs/detector.md](detector.md) — all seasons, up to 317 scenes per site.

| Site | Event | At the time of the event | Later |
|---|---|---|---|
| Halsteren | pit with cocaine waste, discovered 03.2021 | no signal | persistent signal from 10.2023: felling and soil excavation during remediation |
| Rijsbergen | MDMA in groundwater, 2020 | no signal | — |
| Baarle-Nassau Q203, R765 | methamphetamine in samples, 2024 | no signal | — |

**Why.** Normal farm work changes NDVI by 0.3–0.5: harvest, mowing, crop changes. A dump, even when visible, gives about 0.1. On field Q203 the crop changed every year (beet → potatoes → maize → onions → beet, per BRP), and in the year of the dump it grew onions, which have a naturally low NDVI. Compared with five other onion fields in the area, Q203 is no worse than them. [docs/detector.md](detector.md)

**What the method does see.** Changes of hundreds and thousands of m² that the season and farming practice do not explain. At Halsteren the area search over 1.4×1.3 km returned 2 candidates, one of them the remediation of the dump site.

## The product: a short list of plots to check

`detector.scan` takes an area and a year and outputs a ranked GeoJSON. Inside:
- **Each pixel is compared with its own field on the same date.** Uses the open BRP fields with the crop per year. Mowing, harvest and ploughing affect the whole field at once and do not trigger.
- **Each field is compared with fields of the same crop.** Catches waste spread over a whole field.
- **Comparison with the same season in earlier years, and a recovery check one year later.**
- **Masks.** OSM roads and buildings are excluded; CLMS forest is compared with forest.

**Baarle-Nassau 2024.** A window of about 11.6 km², of which about 7.6 km² are BRP fields where crops change every year. 18 candidates came out. In an independent review, a naive "field minus neighbours < −0.15" rule triggered on 38% of the images of the same fields (these are the reviewer's figures; they are not in the repository). Checking the 18 candidates against PDOK aerial photos took about 10 minutes. [docs/detector_review.md](detector_review.md)

| Class | Candidates |
|---|---:|
| construction, earthworks, clearing | 5 |
| yard, garden, working area | 4 |
| farming practice, crop | 6 |
| no visible cause, pass on for checking | 3 |

## How it works for a customer

1. **Customer.** A municipality, province or environmental service (omgevingsdienst, e.g. OMWB) sets its area.
2. **Once a season.** The detector outputs a short list with a score, area and land type for each candidate.
3. **Screening at the desk.** An inspector dismisses construction and farming practice using aerial photos, seconds per candidate.
4. **On-site check.** The rest is checked on site or matched against complaints and police tips.

The dump catalogue serves as a ground lead for areas where the satellite is powerless.

## Limitations we state ourselves

- **Scale.** Small spills below roughly 400 m² are not visible.
- **There is no confirmed case** of the detector finding a dump before people did.
- **Clouds.** At Halsteren 160 of 468 scenes over 2017–2026 were clear under the local mask. Sentinel-1 (radar) is not connected yet as a complement.
- **Mask freshness.** Our OSM masks come from a 2019 archive, so new housing blocks cause false positives. The next step is BAG and Top10NL.

## Data sources

All open:
- Copernicus Sentinel-2 L2A (through Earth Search and CDSE);
- BRP Gewaspercelen (RVO, PDOK);
- PDOK Luchtfoto aerial photos;
- CLMS LC100;
- OpenStreetMap;
- PDOK cadastre.
