# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy"]
# ///
"""Named places of the map: style overrides and extra geometry for buildings, plus the viewer's place list.

Fill BUILDINGS and POINTS with the places of Vianen, Hoef en Haag and Hagestein, each with a short story. Positions are RD New meters ("at"), a
WGS84 "latlon", or a BAG address ("addr" / "addrs", looked up in data/raw/addresses.json). A building entry is matched
to the 3D BAG building under its point (or the nearest within 20 m).

Output: data/build/landmarks.json
"""

import json

import numpy as np

from config import BUILD, RAW, short_address
from geo import wgs_to_rd

# Buildings found by an address or point; `pand` is resolved to the 3D BAG building under that point. An entry looks
# like this (only "name" and a position are required; "style", "wall", "roof", "frame" recolor the building, "tower"
# or "turret" add what 3D BAG smooths away, measured in AHN):
#   {
#       "name": "Grote Kerk",
#       "kind": "Rijksmonument",
#       "note": "One line for the search list",
#       "text": "The story on the card.",
#       "latlon": (51.99, 5.09),
#       "style": "church", "wall": (146, 80, 62), "roof": (70, 72, 80),
#       "tower": {"x": 134700.0, "y": 444700.0, "w": 6.0, "body": 30.0, "top": 45.0, "cross": False},
#   },
BUILDINGS = [
    {
        "name": "Gerbrandytoren",
        "kind": "Zendtoren · 1961",
        "note": "Zendmast van 366,8 m bij IJsselstein, het hoogste bouwwerk van Nederland",
        "text": "De Gerbrandytoren bij IJsselstein werd in 1961 gebouwd als straalzender voor radio en televisie: een betonnen schacht met daarop een stalen mast. Met 366,8 meter is hij het hoogste bouwwerk van Nederland. Elke december hangen er lichtsnoeren aan, en dan is hij de grootste kerstboom van het land.",
        "at": (132092.5, 446906.0),
        "style": "silo",
        "wall": (200, 200, 194),
        "roof": (150, 152, 150),
        # Concrete shaft, the closed platform near its top, and the base of the steel mast (MASTS below).
        "parts": [
            {"r0": 5.6, "r1": 4.8, "z0": 0.0, "z1": 92.0},
            {"r0": 9.5, "r1": 9.5, "z0": 92.0, "z1": 101.0, "wall": (176, 178, 176)},
            {"r0": 4.4, "r1": 4.0, "z0": 101.0, "z1": 104.0},
        ],
    },
]

# Named spots that are not a building (a monument, a square, a statue): a disc to hover on the map.
POINTS = []

# Series in the viewer's panel, stepped through like a tour: (key for the #link, label, names of places above).
CATEGORIES = []

# What the viewer shows when a place is clicked; the rest of an entry is for the render.
INFO = ("note", "kind", "text", "address", "web", "more", "photo", "stop")

# Steel lattice masts that 3D BAG does not have: {"at": RD or "latlon": (lat, lon), "height": m, "base": m, "tip": m}
# (base and tip are the width at the foot and the top).
MASTS = [
    # The steel mast of the Gerbrandytoren, from inside the concrete shaft up to 366.8 m.
    {"at": (132092.5, 446906.0), "height": 366.8, "base": 3.6, "tip": 1.0},
]


def point_in_ring(x, y, ring):
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, np.roll(ring, -1, axis=0)):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


ADDRESSES = None


def address_xy(name):
    """RD position of a BAG address such as "Voorstraat 1" or "Dorpsstraat 1, Hagestein" (data/raw/addresses.json, from scripts/fetch.py)."""
    global ADDRESSES
    if ADDRESSES is None:
        ADDRESSES = {short_address(label): (x, y) for x, y, label in json.loads((RAW / "addresses.json").read_text())}
    return ADDRESSES[name]


def building_at(rings, x, y):
    for rid, ring, a in rings:
        if point_in_ring(x, y, ring):
            return rid, a
    return None, None


def main():
    feats = [json.loads(line) for line in open(RAW / "3dbag.jsonl")]
    rings = []
    for f in feats:
        t = f["transform"]
        V = np.array(f["vertices"], dtype=np.float64) * t["scale"] + t["translate"]
        co = f["CityObjects"][f["id"]]
        rings.append((f["id"], V[co["geometry"][0]["boundaries"][0][0]][:, :2], co["attributes"]))

    out = {"buildings": {}, "places": [], "masts": [], "hotspots": [], "categories": []}
    for b in BUILDINGS:
        if "addrs" in b:
            pts = [address_xy(a) for a in b["addrs"]]
            pids = [building_at(rings, *pt)[0] for pt in pts]
            assert all(pids), f"{b['name']}: no building at {b['addrs']}"
            x, y = np.mean(pts, axis=0)
            out["places"].append({"name": b["name"], "note": b.get("note"), "x": x, "y": y, "h": 4.0})
            out["hotspots"].append({"name": b["name"], "pids": pids, "x": x, "y": y, **{k: b[k] for k in INFO if k in b}})
            print(f"{b['name']}: {', '.join(pids)}")
            continue
        x, y = b["at"] if "at" in b else wgs_to_rd(*b["latlon"])
        pid, attrs = None, None
        for rid, ring, a in rings:
            if point_in_ring(x, y, ring):
                pid, attrs = rid, a
                break
        if pid is None:
            d = [(np.hypot(*(ring.mean(0) - (x, y))), rid, a) for rid, ring, a in rings]
            dist, pid, attrs = min(d, key=lambda t: t[0])
            if dist > 20:
                pid = None
        height = ((attrs or {}).get("b3_h_dak_max") or 0) - ((attrs or {}).get("b3_h_maaiveld") or 0)
        if "tower" in b:
            height = b["tower"]["top"]
        elif "turret" in b:
            height = b["turret"]["top"]
        out["places"].append({"name": b["name"], "note": b.get("note"), "x": x, "y": y, "h": round(height, 1)})
        if pid and "style" in b:
            out["buildings"][pid] = {**{k: v for k, v in b.items() if k not in ("at", "latlon", *INFO)}, "at": (x, y)}
        if pid:
            out["hotspots"].append({"name": b["name"], "pid": pid, "x": x, "y": y, **{k: b[k] for k in INFO if k in b}})
        print(f"{b['name']}: {pid or 'no building'}")
    for p in POINTS:
        x, y = p["at"] if "at" in p else address_xy(p["addr"]) if "addr" in p else wgs_to_rd(*p["latlon"])
        out["places"].append({"name": p["name"], "note": p.get("note"), "x": x, "y": y, "h": 2.0})
        out["hotspots"].append({"name": p["name"], "x": x, "y": y, **{k: p[k] for k in INFO if k in p}})
    for m in MASTS:
        x, y = m["at"] if "at" in m else wgs_to_rd(*m["latlon"])
        out["masts"].append({**{k: v for k, v in m.items() if k not in ("at", "latlon")}, "x": x, "y": y})
    names = {h["name"] for h in out["hotspots"]}
    for key, label, members in CATEGORIES:
        missing = [n for n in members if n not in names]
        assert not missing, f"{label}: no hotspot for {missing}"
        out["categories"].append({"key": key, "label": label, "names": members})
    BUILD.mkdir(parents=True, exist_ok=True)
    (BUILD / "landmarks.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
