# Area search: plots to check

`detector/` searches a given area for places where vegetation disappeared and the season, harvest, mowing or a crop change do not explain it. The output is a "plots to check" GeoJSON with a score for the alert map (#4). It does not establish that a dump happened; a person makes the decision.

## Main limitation

- **Scale of a dump.** A waste spill covers a few to a few tens of m², while a Sentinel-2 pixel is 100 m². The satellite does not see such dumps.
- **The scale the satellite does see.** Hundreds and thousands of m² also lose vegetation for legitimate reasons, and more strongly. Harvest, mowing, ploughing and crop changes lower NDVI by 0.3–0.5 on thousands of fields every season. A dump, if visible at all, gives about 0.1.
- **Confirmed cases.** At Halsteren, Rijsbergen and field Q203 in Baarle-Nassau there is no signal at the time of the event. The method reliably catches only the aftermath: felling and soil excavation during remediation.

So the detector first answers what is expected on a plot, and only then looks for deviations.

## Method

1. **Scenes.** Earth Search provides Sentinel-2 L2A scenes for the season (April–September by default) in the analysis year, the baseline years and the following year. For each date and tile the newest processing is selected. Scenes with tile cloud cover above 90% are dropped after that selection. The detector uses a tile that covers the whole bbox and asks you to split the area if one tile is not enough. SCL keeps vegetation (4) and bare soil (5). Band masks and the BOA offset are taken into account when computing NDVI. [Earth Search collection](https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a)
2. **BRP fields.** Field boundaries and the declared crop per year come from [BRP Gewaspercelen (RVO, PDOK)](https://service.pdok.nl/rvo/gewaspercelen/atom/basisregistratie_gewaspercelen_brp.xml). Only the needed GeoPackage pages are read through the R-tree, without downloading the whole file. GeoPackages are published from 2020; earlier years use the 2020 fields.
3. **Pixel residual on each date.**
   - Inside a BRP field: pixel NDVI minus the median of its own field on the same date. Mowing, harvest and ploughing affect the whole field and do not show in the residual. A patch inside the field or at its edge does.
   - Outside fields (forest, verges, nature): NDVI minus the mean of non-field pixels within 250 m. Forest according to CLMS LC100 is compared only with forest, the rest with the rest.
   - The edge pixel inside each field is excluded from the comparison, including along the border between two fields.
   - OSM roads and buildings (Noord-Brabant 2019 archive) are excluded both from candidates and from all reference values. The masks come from `ndvi_masks.masks_for_bbox` ([docs/ndvi.md](ndvi.md)). Outside this OSM archive the masks are unavailable, and the search runs on BRP alone (`--no-masks` turns the masks off explicitly).
4. **Comparison with earlier years.** For each pixel the seasonal residual in the analysis year is compared with at least two available baseline seasons with the same reference type (own field or non-field land). The spread is estimated from the MAD between years, with a floor of 0.03. A candidate needs `z ≤ −4`, a residual drop of at least 0.15, baseline NDVI of at least 0.4, and a drop of NDVI itself relative to the same baseline seasons. In the GeoJSON this drop is stored in `ndvi_drop`, and the residual drop in `residual_drop`. At least four pixels with centres inside the bbox are required. The patch geometry is clipped to the bbox.
5. **Whole field.** The field median is compared with parcels of the same crop in the same year. At least five fields take part in the comparison. The candidate and every comparison field need at least 20 usable pixels inside the bbox covering at least 60% of the full field area. For `field`, `ndvi_drop` holds the gap to the median of fields with the same crop.
6. **Recovery.** For patches, the next year's residual is compared with the baseline. If observations with the same reference type are available for fewer than half of the patch pixels, the `recovered_next_year` field is absent from the GeoJSON.

## Halsteren check

An area of about 1.4×1.3 km around the pit with cocaine-processing waste ([docs/halsteren.md](halsteren.md)). Analysis year 2024, baseline years 2021–2023, 139 scenes.

| No. | Score | Area | Where | Recovered in 2025 |
|---|---:|---:|---|---|
| 1 | 9.51 | 600 m² | BRP grassland north-east of the pit | no |
| 2 | 6.29 | 2100 m² | forest (CLMS) outside fields, intersects the excavation polygon | no |

![Halsteren: NDVI of baseline years, 2024 and residual z](detector_halsteren_2024.png)

[Candidate GeoJSON](detector_halsteren_2024.geojson) — sample output for the alert map.

Candidate 2 intersects the documented soil excavation zone (November–December 2023). The cause of the change at plot 1 needs checking against the [PDOK orthophoto](https://service.pdok.nl/hwh/luchtfotorgb/wms/v1_0?SERVICE=WMS&REQUEST=GetCapabilities).

## Baarle-Nassau check

The 3.5×3.3 km window (`4.885,51.412,4.935,51.442`) covers about 11.6 km². About 7.6 km² of the window are 2024 BRP parcels. Analysis year 2024, baseline years 2021–2023, 252 scenes. The masks excluded 21,100 road and building pixels.

On Q203 NFI found methamphetamine in a soil sample in March 2024. On Gorpeind it was found in one surface manure sample in May. Soil samples at the manure injection points on Gorpeind were negative. [Ruling on Q203](https://www.raadvanstate.nl/uitspraken/@148502/202500044-1-r4-en-202500045-1-r4/) · [Ruling on Gorpeind, §6.1](https://www.raadvanstate.nl/uitspraken/@148195/202407589-1-r4/)

The detector flagged 18 plots to check.
- 14 patches with a total area of about 2.5 ha. Seven of them cluster in the north-east of the window (51.434–51.442 N, 4.921–4.934 E), outside BRP fields; what is going on there needs checking against orthophotos. Inside BRP fields there are 3 patches (maize, grassland), all recovered by 2025.
- 4 whole fields: two temporary grassland fields were compared with 11 fields of the same kind, two potato fields with 13.

No candidate intersects Q203 or Gorpeind. The crops declared in BRP are listed by year.

| Year | Q203 | Gorpeind (Q802, Q870, Q921) |
|---|---|---|
| 2021 | sugar beet | carrots |
| 2022 | potatoes | potatoes |
| 2023 | silage maize | grain maize |
| 2024 | onions | Italian ryegrass (cover crop) |
| 2025 | sugar beet | silage maize |

In 2024 BRP lists onions on Q203. Crop differences can affect the comparison with neighbouring fields. Q203 passed the coverage check and joined a group of six onion fields, Q203 included. The alert conditions for Q203 were not met. For Italian ryegrass with the same BRP code as Gorpeind, four fields qualified, Gorpeind included. That is not enough for a whole-field comparison. In this run the Sentinel-2 data produced no candidates on Q203 or Gorpeind.

![Baarle-Nassau: NDVI of baseline years, 2024 and residual z](detector_baarle_2024.png)

[Candidate GeoJSON](detector_baarle_2024.geojson)

## Known-site check (`site.py`)

`site.py` cross-checks the `ndvi_*.py` results. For each site and each scene (all seasons) it compares the site's median NDVI with the median of "similar neighbours": a quarter of the pixels in a 20–300 m ring that tracked the site most closely during the baseline period. The difference is modelled with a level and an annual harmonic. An alert is raised when the median z over three consecutive scenes is at most −3.

| Site | Scenes | Alerts in the baseline period | Signal within a year after the event |
|---|---:|---:|---|
| Halsteren | 160 | 0 | no; persistent alert from 2023-10-07 (remediation) |
| Rijsbergen | 317 | 0 | no (min z −1.1) |
| Baarle-Nassau Q203 | 283 | 0 | no (min z −1.6) |
| Baarle-Nassau R765 | 285 | 0 | no (min z −1.2) |
| Baarle-Nassau Gorpeind | 294 | 11 | no (min z −1.7) |

On Gorpeind the 11 alerts fell in the baseline period. Crop changes may have affected the result. To compare fields by crop, use `scan.py` with BRP.

## Running

```sh
python3 -m venv .venv
.venv/bin/pip install numpy rasterio requests shapely pyproj scipy matplotlib pyogrio osmium
.venv/bin/python -m detector.scan --bbox 4.300,51.514,4.320,51.526 --year 2024 --name halsteren-2024
.venv/bin/python -m detector.site --case nl-halsteren-2021
```

Results are saved to `data/scan/<name>/` (`alerts.geojson`, `preview.png`) and `data/detector/<case>/`. The scene and BRP cache lives in `data/cache/`, so a repeated run hardly uses the network. The first run for a 2×2 km area over five seasons takes 5–10 minutes.

## Next steps

- Widen the Baarle-Nassau window so that at least five usable fields with the same crop code as Gorpeind are available.
- Load BRP years in parallel: from 2023 a GeoPackage is about 3 GB, and a 3×3 km area takes up to 20 minutes per year.
- Add NBR (B12) as a fire mask.
- Add Sentinel-1 for seasons with few clear scenes.
