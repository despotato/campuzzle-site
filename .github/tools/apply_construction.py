"""Adds current construction (from OpenStreetMap) to a campus pack, for drawing only; changes nothing else.

Usage: python3 -I tools/apply_construction.py src/main/resources/campus/packs/<id>.json [more packs...]

Asks the Overpass API for construction inside the pack's bounds and writes pack["construction"]:
  sites:     fenced construction sites (landuse=construction): outline [[lon, lat], ...] and name
  buildings: buildings going up (building=construction): outline, name and planned height if mapped
  roads:     road works (highway=construction): [[lon, lat], ...]
  cranes:    tower cranes (man_made=crane): [lon, lat]
  fetched:   the date of the data
The page draws hoarding, scaffolding, cones and cranes. Nothing here changes where players can walk or any puzzle:
Java ignores this field. Re-run it to refresh (OSM construction data can be out of date).
Only the plain top-level "bounds" and "construction" fields are touched, so the encoded daily schedule is never decoded:
the same file runs on the published site's packs (campuzzle-site, .github/workflows/construction.yml, weekly).
"""
import datetime
import json
import math
import sys
import time
import urllib.parse
import urllib.request

ENDPOINTS = ["https://overpass.kumi.systems/api/interpreter", "https://overpass-api.de/api/interpreter",
             "https://overpass.private.coffee/api/interpreter"]
MAX_SITE_M2 = 60000      # bigger "sites" are usually whole districts or highway projects, not a fenced lot


def overpass(query):
    last = None
    for attempt in range(6):
        url = ENDPOINTS[attempt % len(ENDPOINTS)]
        try:
            request = urllib.request.Request(url, data=urllib.parse.urlencode({"data": query}).encode(),
                                             headers={"User-Agent": "campus-game-build-tool"})
            with urllib.request.urlopen(request, timeout=90) as response:
                return json.load(response)
        except Exception as error:   # busy servers answer 429/502/504: wait and try the next one
            last = error
            time.sleep(4 + attempt * 4)
    raise RuntimeError(f"Overpass failed: {last}")


def area_m2(ring):
    lat0 = math.radians(sum(p[1] for p in ring) / len(ring))
    xs = [p[0] * 111320 * math.cos(lat0) for p in ring]
    ys = [p[1] * 110540 for p in ring]
    return abs(sum(xs[i] * ys[i + 1] - xs[i + 1] * ys[i] for i in range(len(ring) - 1))) / 2


def ring_of(element):
    """A way's closed outline, or a relation's largest outer ring."""
    if element["type"] == "way":
        pts = [[round(g["lon"], 6), round(g["lat"], 6)] for g in element.get("geometry", [])]
        return pts if len(pts) >= 4 and pts[0] == pts[-1] else None
    rings = []
    for member in element.get("members", []):
        if member.get("role") == "outer" and member.get("geometry"):
            pts = [[round(g["lon"], 6), round(g["lat"], 6)] for g in member["geometry"]]
            if len(pts) >= 4 and pts[0] == pts[-1]:
                rings.append(pts)
    return max(rings, key=area_m2) if rings else None


def number(value):
    try:
        return float(str(value).split()[0].replace(",", "."))
    except (TypeError, ValueError, IndexError):
        return None


def main(pack_path, skip_fresh=False):
    pack = json.load(open(pack_path))   # the encoded daily schedule stays as it is
    fetched = (pack.get("construction") or {}).get("fetched")
    if skip_fresh and fetched and (datetime.date.today() - datetime.date.fromisoformat(fetched)).days < 7:
        print(f"{pack['id']}: fetched {fetched}, still fresh")
        return
    b = pack["bounds"]
    box = f'{b["south"]},{b["west"]},{b["north"]},{b["east"]}'
    data = overpass(f'[out:json][timeout:60];(way["landuse"="construction"]({box});relation["landuse"="construction"]({box});'
                    f'way["building"="construction"]({box});way["highway"="construction"]({box});'
                    f'node["man_made"="crane"]({box}););out geom;')
    sites, going_up, roads, cranes = [], [], [], []
    for e in data["elements"]:
        tags = e.get("tags") or {}
        if e["type"] == "node":
            cranes.append([round(e["lon"], 6), round(e["lat"], 6)])
        elif tags.get("highway") == "construction":
            line = [[round(g["lon"], 6), round(g["lat"], 6)] for g in e.get("geometry", [])]
            if len(line) >= 2:
                roads.append(line)
        else:
            ring = ring_of(e)
            if not ring:
                continue
            item = {"outline": ring}
            if tags.get("name"):
                item["name"] = tags["name"]
            if tags.get("building") == "construction":
                height = number(tags.get("height")) or ((number(tags.get("building:levels")) or 0) * 3.2) or None
                if height:
                    item["height"] = round(height, 1)
                going_up.append(item)
            elif area_m2(ring) <= MAX_SITE_M2:
                sites.append(item)
    pack["construction"] = {"sites": sites, "buildings": going_up, "roads": roads, "cranes": cranes,
                            "fetched": datetime.date.today().isoformat()}
    with open(pack_path, "w") as f:
        json.dump(pack, f, separators=(",", ":"), ensure_ascii=False)
    print(f"{pack['id']}: {len(sites)} sites, {len(going_up)} buildings going up, {len(roads)} road works, "
          f"{len(cranes)} cranes")


if __name__ == "__main__":
    # --skip-fresh: leave packs fetched in the last 6 days (to resume a run, or top up after a deploy). A campus that fails keeps its old data;
    # the run goes on and exits non-zero at the end only if every campus failed.
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    failed = 0
    for path in args:
        try:
            main(path, "--skip-fresh" in sys.argv)
        except Exception as error:   # a busy server or a network blip: keep this campus's old data
            failed += 1
            print(f"{path}: kept old data ({error})")
        time.sleep(3)   # be gentle with the public Overpass servers
    sys.exit(1 if args and failed == len(args) else 0)
