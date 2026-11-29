# Live Sentinel‑2 map

Pick an area from the list, or press "Pick centre" and click the map to set the window centre. The date defaults to the current UTC date. "Scan" looks for fresh satellite scenes, checks cloud cover and marks groups of pixels with an NDVI drop. "2024 example" reruns the same analysis with the Halsteren date of 17 August 2024. The archived outline from `docs/ndvi_alerts.geojson` can be toggled on and off. It is labelled separately from the run results.

The "Detector candidates" layer shows the published 2024 runs of the area scanner. Patches are filled with colour, fields have a dashed outline, and plots with no visible explanation are highlighted more strongly. The colour and the card come from the review labels in the GeoJSON. For an export without labels the map shows a neutral outline and says that the aerial-photo review has not been published yet. The Baarle‑Nassau window covers all candidates of the run.

When colour GeoTIFFs are available, the "Sentinel‑2 image comparison" block shows one frame of the seasonal baseline next to the analysis image. Both chips cover the same window and are labelled with their acquisition dates. On the analysis image, zones of NDVI decrease are shown with a semi-transparent orange fill and an orange outline, and the selected plot is highlighted lighter. The "Larger" button opens both images in an enlarged window. The "Compare images" link in a plot card leads to this block.

## Running

From the repository root with Node.js 20 or 22+:

```sh
cd live_map
npm ci
npm run dev
```

Open the local address printed by Vite. `npm run build` creates static files in `live_map/dist`. The build uses the archived GeoJSON published in the repository. Internet access is needed for scene search, analysis and the base map.

## Data and processing

- Search requests go to the public [Copernicus Data Space STAC](https://documentation.dataspace.copernicus.eu/APIs/STAC.html). The interface shows the date of the latest acquisition in the catalogue and, separately, the date of the latest scene with usable pixels.
- CDSE band files require authentication. The demo matches CDSE products with the open [Earth Search](https://registry.opendata.aws/sentinel-2-l2a-cogs/) copies by satellite, acquisition time and tile. Windows of B04, B08 and SCL on one Sentinel‑2 tile are read through HTTP Range. The openEO API remains a separate authenticated path of the project. The demo runs the analysis in the browser.
- The current interval is up to 42 days before the given date. Among the products covering the area, up to two usable dates at least three days apart are used. The seasonal baseline is up to two scenes for each of the three previous years in a ±19-day window around the same calendar date. At least two baseline years are required for each pixel. The mask keeps SCL 4 and 5. A scene must have at least 45% usable pixels.
- Pixels with baseline NDVI of 0.35 or more enter the comparison. The per-pixel drop is corrected for the median change across the area. Groups of at least four adjacent 10 m pixels with a drop of 0.20 or more are outlined with rectangles. The area in the card is counted from the group's pixels. A signal is marked as repeated if the drop is visible in a sufficient part of the same group on the second usable date. This is a lightweight in-browser signal search. Judging the cause needs extra data, for example information on harvest, mowing or remediation.
- With auto-check on, an open visible tab queries the catalogue every 15 minutes and starts a scan when the latest product changes. If clouds or publication delays limit access, the interface says so. How often the result updates depends on overpasses and on usable acquisitions appearing.
