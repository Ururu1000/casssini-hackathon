"""Quick exploration of CDSE catalogues (no login needed).

Usage: python3 explore_cdse.py [lon] [lat] [days]
Default point: Frankfurter Kreuz (A3/A5 motorway junction).
"""
import json
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

STAC = "https://stac.dataspace.copernicus.eu/v1"
ODATA = "https://catalogue.dataspace.copernicus.eu/odata/v1"
OUT = Path(__file__).parent / "data"
OUT.mkdir(exist_ok=True)
HDR = {"User-Agent": "cdse-explore/0.1", "Content-Type": "application/json"}

lon = float(sys.argv[1]) if len(sys.argv) > 1 else 8.59
lat = float(sys.argv[2]) if len(sys.argv) > 2 else 50.06
days = int(sys.argv[3]) if len(sys.argv) > 3 else 60
end = datetime.now(timezone.utc)
start = end - timedelta(days=days)
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")


def get(url, body=None):
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, headers=HDR)
    return json.load(urllib.request.urlopen(req, timeout=60))


def stac_search(collection, **extra):
    body = {
        "collections": [collection],
        "intersects": {"type": "Point", "coordinates": [lon, lat]},
        "datetime": f"{iso(start)}/{iso(end)}",
        "limit": 100,
        **extra,
    }
    return get(f"{STAC}/search", body)["features"]


print(f"Point {lon},{lat}  |  {start:%Y-%m-%d} .. {end:%Y-%m-%d}\n")

# 1. Sentinel-2 optical, sorted by cloud cover
s2 = stac_search(
    "sentinel-2-l2a",
    sortby=[{"field": "properties.eo:cloud_cover", "direction": "asc"}],
)
print(f"Sentinel-2 L2A: {len(s2)} scenes")
for f in s2[:5]:
    p = f["properties"]
    print(f"  {p['datetime'][:10]}  cloud {p['eo:cloud_cover']:5.1f}%  {f['id']}")
if s2:
    best = s2[0]
    thumb = OUT / f"s2_{best['properties']['datetime'][:10]}_thumb.jpg"
    req = urllib.request.Request(best["assets"]["thumbnail"]["href"], headers=HDR)
    thumb.write_bytes(urllib.request.urlopen(req, timeout=60).read())
    print(f"  -> thumbnail saved: {thumb}")

# 2. Sentinel-5P NO2 (near-real-time stream)
no2 = stac_search("sentinel-5p-l2-no2-nrti")
print(f"\nSentinel-5P NO2 (NRTI): {len(no2)} granules")

# 3. Sentinel-1 radar via OData (the other catalogue API)
flt = (
    "Collection/Name eq 'SENTINEL-1' and "
    "Attributes/OData.CSC.StringAttribute/any(a:a/Name eq 'productType' "
    "and a/OData.CSC.StringAttribute/Value eq 'GRD') and "
    f"OData.CSC.Intersects(area=geography'SRID=4326;POINT({lon} {lat})') and "
    f"ContentDate/Start gt {iso(start)}"
)
q = urllib.parse.urlencode(
    {"$filter": flt, "$orderby": "ContentDate/Start desc", "$top": 100}
)
s1 = get(f"{ODATA}/Products?{q}")["value"]
print(f"\nSentinel-1 GRD (OData): {len(s1)} products")
for p in s1[:5]:
    print(f"  {p['ContentDate']['Start'][:16]}  {p['ContentLength']/1e9:.1f} GB  {p['Name']}")

(OUT / "summary.json").write_text(
    json.dumps({"s2": s2[:10], "no2_count": len(no2), "s1": s1[:10]}, indent=1)
)
