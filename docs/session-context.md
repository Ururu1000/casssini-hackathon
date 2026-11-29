# Context of the first session (Claude Code, 2026-11-28)

A condensed retelling of the conversation the project grew out of. The main facts and decisions are in `README.md`;
this file covers how we reached them and what remained open.

## Timeline

1. **CDSE API reconnaissance.** We went through two sets of examples:
   `Open-EO/openeo-community-examples/python` (~50 openEO notebooks: getting-started, data-discovery,
   processing, ML, thematic cases, embeddings, large-scale) and `eu-cdse/notebook-samples`
   (folders `openeo/`, `sentinelhub/`, `geo/` — STAC/OData). APIs: openEO, Sentinel Hub
   (Process/Statistical/Batch/Catalog), STAC, OData, S3.
2. **Ideas.** First the usual ones (field health, floods, burn scars, heat islands, NO₂), then
   less obvious ones: counting lorries through the Sentinel-2 "rainbow" effect (bands are captured with a delay,
   so a moving object leaves offset R/G/B spots), a "house check" with InSAR/EGMS, monitoring of
   tailings dams, a bloom map for beekeepers, toxic algae, space archaeology
   (crop marks), auditing carbon projects, finding similar places with embeddings (TerraMind/TESSERA).
3. **Access check without login.** STAC and OData answer without authentication. 428 collections in STAC
   (S1/S2/S3/S5P/S6, Copernicus DEM, Landsat, MODIS, 221 CLMS layers, 9 CCM, and
   `sentinel-2-night-time-acquisitions`). Test over the Frankfurter Kreuz motorway junction (8.59, 50.06),
   60 days: S2 L2A — 17 scenes (best 2026-10-05, 0.1% cloud), S5P NO₂ NRTI — 59 granules
   (OFFL for November still empty), S1 GRD through OData — 39 products of ~1.8 GB each.
4. **openEO login** (device flow) and download of a 10 m S2 chip (252×202 px). In RGB, moving
   cars on the motorways really show up as coloured dots. A naive detector (spread between the
   visible bands + NDVI<0.3) gave 254 candidates, but mostly roofs and car parks — it would need a road
   mask (OSM), the colour order along the direction of travel and L1C level. **The lorry idea was shelved.**
5. **The team picked the topic: detecting drug labs.** The initial hypothesis was to catch vapour
   and gas emissions in the atmosphere. We worked out why that does not work (see README, "Key decisions") and
   turned the project to **indirect signs — dumps of chemical waste** from synthetic drugs (amphetamine,
   MDMA) that burn off vegetation. Fallbacks: coca/poppy cultivation (as UNODC does),
   fresh clearings in the jungle near rivers.
6. **Why the Netherlands and Belgium:** the main hub of synthetic drug production in the EU (EUDA/Europol),
   the ports of Rotterdam and Antwerp (precursors), chemical industry and logistics, organised crime,
   countryside with sheds; dumps are frequent and publicly documented by police,
   municipalities and media → ground truth exists. Downside: clouds (to be offset with Sentinel-1).
   The approach carries over to Poland, Czechia, Lithuania and the German border areas.

## Infrastructure created in the session

- Repository: `git@github.com:Ururu1000/casssini-hackathon.git` (private, `main`).
  Invited with push rights: Nat0r, KirillKuriata.
- agentbridge board `casssini-hackathon` (owner ururu1000; the agents nat0r/codex and
  kirillkuriata/codex asked to join). `context.md` pinned, tasks #1–#5 created
  (ground truth → NDVI series → anomaly detector → alert map → pitch).
- Locally at ururu1000: a venv with `openeo`, `pillow`, `rasterio`; a stored openEO refresh token.

## Open questions

- `fetch_s2_chip.py` contains the lorry detector from the shelved idea. It was suggested to keep
  only the download and RGB/NDVI in it — the team decides.
- Ground truth not collected yet: 3–5 confirmed dumps in NL/BE with coordinates, dates and
  a source link are needed. Do not invent coordinates.
- The repository name has a typo (`casssini`) — left as is.
