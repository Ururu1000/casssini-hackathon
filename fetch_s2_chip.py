"""Download a full-resolution Sentinel-2 chip via openEO and render RGB + rainbow-enhanced PNG."""
import sys
from datetime import date as D, timedelta
import numpy as np
import openeo
import rasterio
from PIL import Image

date = sys.argv[1] if len(sys.argv) > 1 else "2026-10-05"
# Frankfurter Kreuz (A3/A5) ~2.5 x 2 km
bbox = dict(west=8.575, south=50.048, east=8.610, north=50.066)

con = openeo.connect("openeo.dataspace.copernicus.eu").authenticate_oidc()
cube = con.load_collection(
    "SENTINEL2_L2A",
    spatial_extent=bbox,
    temporal_extent=[date, str(D.fromisoformat(date) + timedelta(days=1))],
    bands=["B02", "B03", "B04", "B08"],
)
out = f"data/s2_kreuz_{date}.tif"
cube.max_time().download(out)
print("saved", out)

with rasterio.open(out) as src:
    b, g, r, nir = (src.read(i).astype("float32") for i in range(1, 5))
print("shape", r.shape, "| reflectance range", float(r.min()), float(r.max()))

def stretch(x, lo=2, hi=98):
    a, z = np.percentile(x, [lo, hi])
    return (np.clip((x - a) / (z - a), 0, 1) * 255).astype("uint8")

def save(arr, path, scale=6):
    img = Image.fromarray(arr)
    img = img.resize((img.width * scale, img.height * scale), Image.NEAREST)
    img.save(path)
    print("saved", path)

save(np.dstack([stretch(r), stretch(g), stretch(b)]), f"data/s2_kreuz_{date}_rgb.png")

# Moving vehicles: bands captured ~0.5-1 s apart -> blue/green/red offsets.
# Highlight pixels where visible bands disagree strongly (classic "rainbow" signature).
vis = np.dstack([r, g, b])
spread = vis.max(axis=2) - vis.min(axis=2)
ndvi = (nir - r) / (nir + r + 1e-6)
cand = (spread > np.percentile(spread, 99.5)) & (ndvi < 0.3)
overlay = np.dstack([stretch(r), stretch(g), stretch(b)]) // 2
overlay[cand] = [255, 0, 255]
save(overlay, f"data/s2_kreuz_{date}_rainbow_candidates.png")
print("rainbow candidate pixels:", int(cand.sum()))
