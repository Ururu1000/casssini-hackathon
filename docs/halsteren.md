# Halsteren, the Netherlands

| Field | Value |
| --- | --- |
| Location | Brabantse Wal forest near Nieuwe Zandstraat 4, Halsteren, Noord-Brabant |
| Cadastral parcel | Bergen op Zoom, section A, No. 1735 (`BGN01-A-1735`) |
| Discovery | 23 March 2021. When the dumping started is unknown. |
| Pit location | `51.52022 N, 4.30920 E` (WGS84). Estimated by overlaying the province map on the 2024 PDOK orthophoto. Uncertainty of a few tens of metres. |
| Confirmation | Cocaine-processing waste was dumped straight into the soil. Soil and groundwater contamination confirmed. |
| Excavation of contaminated soil | November–December 2023. About 400 trees were felled during the remediation. |

[Province notice of the discovery and soil test results](https://zoek.officielebekendmakingen.nl/prb-2022-5129.html) · [Remediation map with the pit marked](https://www.omwb.nl/wp-content/uploads/2025/01/Kaart-bodemsanering-Halsteren_januari-2025.pdf) · [Province remediation report](https://www.brabant.nl/publish/pages/18827/feiten_en_cijfers_bodemsanering_brabantse_wal_te_halsteren.pdf) · [PDOK orthophoto service](https://service.pdok.nl/hwh/luchtfotorgb/wms/v1_0?SERVICE=WMS&REQUEST=GetCapabilities)

## Sentinel-2 check

We compare the area around the pit and the excavation with two neighbouring forest areas. The boundaries in the [script](../halsteren_ndvi.py) are set in RD New (`EPSG:28992`) from the remediation map and orthophotos. We take June–August 2018–2024, up to three dates per month from tile `31UET`. Scenes with less catalogue cloud cover come first. Each area must have at least 70% usable pixels. The SCL mask keeps classes 4 (vegetation) and 5 (bare soil) so that possible vegetation loss is not hidden. The 20 m SCL is brought to the 10 m B04/B08 grid with nearest neighbour. Scale and offset come from each scene's metadata. With `earthsearch:boa_offset_applied=true` the offset is already in the pixels. For this catalogue there are known cases where it also remained in the metadata. [Description of the Earth Search inconsistency](https://github.com/Element84/earth-search/issues/71)

In the [CSV](halsteren_ndvi.csv) each row is one scene. `site_minus_control` is the median NDVI of the site minus the mean of the two control medians. The number of usable and total pixels is recorded for each area. A negative value means the site is less green than the control forest in that scene.

The comparison of 2018–2020 with 2021–2023 uses the discovery date as a reference point. Contamination may have started before 2018. The case concerns cocaine processing, so it remains open whether the result carries over to amphetamine or MDMA production waste.

## Result

**33 scenes** went into the calculation. The table gives medians over the scenes of each summer. The difference was first computed per scene between the site and the control, then the median of the differences was taken. The number of scenes per month varies because of the quality mask.

| Summer | Scenes (June / July / August) | Site NDVI | Control NDVI | Site minus control |
| --- | --- | ---: | ---: | ---: |
| 2018 | 3 / 1 / 0 | 0.760 | 0.831 | −0.071 |
| 2019 | 0 / 3 / 2 | 0.740 | 0.798 | −0.059 |
| 2020 | 2 / 0 / 3 | 0.725 | 0.795 | −0.074 |
| 2021 | 3 / 0 / 2 | 0.690 | 0.767 | −0.075 |
| 2022 | 0 / 3 / 3 | 0.754 | 0.817 | −0.064 |
| 2023 | 3 / 0 / 1 | 0.725 | 0.808 | −0.082 |
| 2024 | 1 / 0 / 3 | 0.560 | 0.840 | −0.275 |

Before the excavation the gap stayed within roughly 0.06–0.08 NDVI. There is no sharp change in the year of discovery. In summer 2024 the gap grew to 0.275 after the documented felling and excavation. The sample shows a clear change after the remediation. It cannot tell whether the original dump would have been detected before it was discovered.

## Reproduction

From the repository root, in an active Python environment:

```sh
python -m pip install numpy rasterio requests
python halsteren_ndvi.py
```

The script reads only small windows of the open GeoTIFFs from the [Earth Search Sentinel-2 L2A catalogue](https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a). Internet access is needed. The imagery is Copernicus Sentinel-2 data. Earth Search is used as a public source of the same Sentinel-2 bands without a CDSE account.
