# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "scipy", "pillow", "shapely"]
# ///
"""Paint the ground: BGT polygons in a pixel-art palette, with baked sun shadows.

Painted one row of chunks at a time, so large areas fit in memory. Output, in 2000x2000 px chunks of 500 m
(0.25 m/px), row 0 north:
  data/build/ground/{ix}_{iy}.png   the ground, with the roads filled in by the surfaces around them
  data/build/roads/{ix}_{iy}.png    the roads' own colours (shadows included), running on past their edges
  data/build/roads.json             the road polygons, which render/scene.js draws with hard edges
"""

import hashlib
import json
import math

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

from aerial import load_aerial
from config import BUILD, CHUNK, CX, CY, GROUND_RES, NX as CHUNKS_X, NY as CHUNKS_Y, RAW, XMAX, XMIN, YMAX, YMIN
from sun import SUN_AZIMUTH, SUN_ELEVATION

NX, NY = int((XMAX - XMIN) / GROUND_RES), int((YMAX - YMIN) / GROUND_RES)

# Style categories. Order matters only for readability.
STYLES = {
    "gap": (150, 150, 120),
    "grass": (116, 160, 70),
    "meadow": (124, 166, 74),
    "berm": (120, 158, 74),
    "shrub": (84, 122, 56),
    "forest": (68, 98, 50),
    "field": (150, 118, 82),
    "orchard": (118, 152, 72),
    "heath": (146, 118, 96),
    "marsh": (104, 132, 92),
    "water": (70, 128, 172),
    "ditch": (98, 128, 70),
    "bank": (108, 144, 68),
    "yard": (160, 155, 140),
    "sand": (222, 204, 160),
    "asphalt": (98, 100, 106),
    "motorway": (84, 86, 92),
    "concrete_pavers": (160, 156, 148),
    "tiles": (180, 177, 170),
    "clinkers": (164, 104, 84),
    "concrete": (178, 175, 164),
    "gravel": (176, 164, 138),
    "grass_pavers": (138, 160, 98),
    "dirt": (178, 156, 114),
    "building": (168, 162, 150),
    "bridge": (150, 140, 126),
}
CAT = {k: i for i, k in enumerate(STYLES)}
WATERY = {CAT["water"]}
SOFT = {CAT[k] for k in ("grass", "meadow", "berm", "shrub", "forest", "field", "orchard", "heath", "marsh", "ditch", "bank", "yard", "dirt", "sand", "gap")}


def style_for(coll, p):
    fv = p.get("fysiek_voorkomen") or ""
    plus = p.get("plus_fysiek_voorkomen") or ""
    func = p.get("functie") or ""
    if coll == "waterdeel":
        return "ditch" if fv.startswith("greppel") else "water"
    if coll == "ondersteunendwaterdeel":
        return "bank"
    if coll in ("pand", "overigbouwwerk"):
        return "building" if p.get("type") != "bassin" else "water"
    if coll == "overbruggingsdeel":
        return "bridge"
    if coll == "begroeidterreindeel" or fv == "groenvoorziening":
        return {
            "grasland agrarisch": "meadow",
            "grasland overig": "meadow",
            "bouwland": "field",
            "loofbos": "forest",
            "gemengd bos": "forest",
            "naaldbos": "forest",
            "houtwal": "forest",
            "struiken": "shrub",
            "fruitteelt": "orchard",
            "boomteelt": "orchard",
            "heide": "heath",
            "moeras": "marsh",
        }.get(fv, "shrub" if plus in ("heesters", "bosplantsoen", "planten") else ("berm" if func == "berm" else "grass"))
    if func == "rijbaan autosnelweg":
        return "motorway"
    if plus == "asfalt" or (fv == "gesloten verharding" and plus != "cementbeton"):
        return "asphalt"
    if plus in ("cementbeton", "beton element"):
        return "concrete"
    if plus == "betonstraatstenen":
        return "concrete_pavers"
    if plus in ("tegels", "sierbestrating"):
        return "tiles"
    if plus == "gebakken klinkers":
        return "clinkers"
    if plus == "grasklinkers":
        return "grass_pavers"
    if plus in ("grind", "puin") or fv == "half verhard":
        return "gravel"
    if fv == "open verharding":
        return "concrete_pavers"
    if fv == "erf":
        return "yard"
    if fv == "zand" or plus == "zand":
        return "sand"
    if fv == "onverhard":
        return "dirt"
    return "yard"


# Surfaces that are drawn as crisp polygons over the ground (see render/scene.js, makeRoads): the whole road
# network, bridges, and paved squares and yards. Grass verges and plain yards stay part of the soft ground.
ROAD_STYLES = {"asphalt", "motorway", "concrete_pavers", "tiles", "clinkers", "concrete", "gravel", "grass_pavers", "dirt", "sand", "bridge"}
PAVED_STYLES = {"asphalt", "concrete_pavers", "tiles", "clinkers", "concrete", "gravel"}


def is_road(coll, style):
    if coll in ("wegdeel", "overbruggingsdeel"):
        return style in ROAD_STYLES
    if coll in ("ondersteunendwegdeel", "onbegroeidterreindeel"):
        return style in PAVED_STYLES
    return False


def load_polygons():
    colls = [
        "begroeidterreindeel",
        "onbegroeidterreindeel",
        "ondersteunendwaterdeel",
        "ondersteunendwegdeel",
        "waterdeel",
        "wegdeel",
        "overigbouwwerk",
        "pand",
        "overbruggingsdeel",
    ]
    polys = []
    for coll in colls:
        for f in json.load(open(RAW / f"bgt_{coll}.geojson"))["features"]:
            g = f["geometry"]
            if g is None:
                continue
            parts = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"] if g["type"] == "MultiPolygon" else []
            for rings in parts:
                ext = np.array(rings[0])[:, :2]
                area = 0.5 * abs(np.dot(ext[:, 0], np.roll(ext[:, 1], 1)) - np.dot(ext[:, 1], np.roll(ext[:, 0], 1)))
                # Bridges sit over water and are drawn last; everything else by size, large first.
                prio = 2 if coll == "overbruggingsdeel" else (1 if coll in ("pand", "overigbouwwerk") else 0)
                polys.append((prio, -area, coll, f["properties"], rings))
    polys.sort(key=lambda t: (t[0], t[1]))
    return polys


def to_px(ring):
    a = np.asarray(ring)[:, :2]
    return list(zip(((a[:, 0] - XMIN) / GROUND_RES).tolist(), ((YMAX - a[:, 1]) / GROUND_RES).tolist()))


class Noise:
    """Smooth noise in [0,1] with features of about `cell` pixels over the whole raster, served a band of rows at a
    time (bilinear between random values on a coarse grid), so every strip sees the same field."""

    def __init__(self, cell, seed, octaves=1):
        rng = np.random.default_rng(seed)
        self.layers, amp, total = [], 1.0, 0.0
        for o in range(octaves):
            c = max(1, int(cell / (2**o)))
            self.layers.append((c, amp, rng.random((NY // c + 2, NX // c + 2)).astype(np.float32)))
            total += amp
            amp *= 0.5
        self.total = total

    def rows(self, r0, r1):
        out = np.zeros((r1 - r0, NX), np.float32)
        for c, amp, g in self.layers:
            r = np.arange(r0, r1) / c
            i, fi = r.astype(np.int64), (r % 1).astype(np.float32)[:, None]
            band = g[i] * (1 - fi) + g[i + 1] * fi
            q = np.arange(NX) / c
            j, fj = q.astype(np.int64), (q % 1).astype(np.float32)
            out += amp * (band[:, j] * (1 - fj) + band[:, j + 1] * fj)
        return out / self.total


# The ground is painted one row of chunks (a strip of CHUNK m) at a time, so a large map fits in memory. Each strip
# is painted with this many pixels of the strips around it: the filters reach about 30 px, and a road is filled in
# from the surfaces beside it up to this far.
HALO = 256


def draw_ids(polys, rows_of, a0, a1):
    """Polygon index (1-based, 0 for none) of every pixel in rows a0..a1; later polygons on top."""
    ids = Image.new("I", (NX, a1 - a0), 0)
    d = ImageDraw.Draw(ids)
    for i, (_, _, _, _, rings) in enumerate(polys, start=1):
        lo, hi = rows_of[i - 1]
        if hi < a0 or lo > a1:
            continue
        d.polygon([(x, y - a0) for x, y in to_px(rings[0])], fill=i)
        for hole in rings[1:]:
            d.polygon([(x, y - a0) for x, y in to_px(hole)], fill=0)
    return np.array(ids, dtype=np.int32)


def main():
    aerial = load_aerial(mmap=True)
    polys = load_polygons()
    print(f"{len(polys)} polygons")
    rows_of = [((YMAX - max(p[1] for p in rings[0])) / GROUND_RES, (YMAX - min(p[1] for p in rings[0])) / GROUND_RES)
               for _, _, _, _, rings in polys]
    px = int(CHUNK / GROUND_RES)

    # Per polygon: median aerial color at 1 m, ignoring tree canopy that hides the surface.
    chm = np.load(BUILD / "chm.npy")  # 0.5 m
    labs, smalls = [], []
    for r0 in range(0, NY, px):
        lab = draw_ids(polys, rows_of, r0, r0 + px)[::4, ::4]
        lab[chm[r0 // 2 : (r0 + px) // 2 : 2, ::2] > 2.0] = 0
        labs.append(lab)
        smalls.append(np.asarray(aerial[r0 : r0 + px : 4, ::4], np.float32))
    lab, small = np.concatenate(labs), np.concatenate(smalls)
    del labs, smalls, chm
    idx = np.arange(1, len(polys) + 1)
    med = np.stack([ndi.median(small[..., c], lab, idx) for c in range(3)], -1)
    med = np.nan_to_num(med, nan=128.0)
    del lab, small

    cats = np.zeros(len(polys) + 1, np.int32)
    roads = np.zeros(len(polys) + 1, bool)
    base = np.zeros((len(polys) + 1, 3), np.float32)
    stripes_dir = np.zeros(len(polys) + 1, np.float32)
    for i, (_, _, coll, props, rings) in enumerate(polys, start=1):
        # Seeded per polygon, so a field keeps its crop when the map area changes.
        rng = np.random.default_rng(int(hashlib.md5(str(props.get("lokaal_id", i)).encode()).hexdigest()[:8], 16))
        s = style_for(coll, props)
        cats[i] = CAT[s]
        roads[i] = is_road(coll, s)
        c = np.array(STYLES[s], np.float32)
        m = med[i - 1]
        if s == "field":
            # Pick a crop look per field; the photo decides whether it is green or bare.
            green = m[1] > m[0] + 6
            choice = rng.random()
            if green:
                c = np.array((128, 166, 72) if choice < 0.6 else (150, 176, 84), np.float32)
            elif choice < 0.55:
                c = np.array((152, 116, 80), np.float32) * (0.9 + 0.2 * rng.random())
            elif choice < 0.8:
                c = np.array((206, 184, 108), np.float32)
            else:
                c = np.array((136, 160, 76), np.float32)
        elif s == "meadow" and m[0] >= m[1] - 2:
            # Brown in the spring photo: moor grass or a dry pasture, not a green one.
            s = "heath"
            cats[i] = CAT[s]
            c = 0.45 * np.array(STYLES["heath"], np.float32) + 0.55 * m * np.array((1.08, 1.02, 0.9), np.float32)
        elif s in ("meadow", "grass", "berm"):
            c = c * (0.94 + 0.12 * rng.random())
        elif s == "yard":
            c = 0.55 * m + 0.45 * c
        elif s == "heath":
            c = 0.5 * c + 0.5 * m
        base[i] = c
        ext = np.asarray(rings[0])[:, :2]
        ext = ext - ext.mean(0)
        w, v = np.linalg.eigh(ext.T @ ext)
        stripes_dir[i] = math.atan2(v[1, -1], v[0, -1])
    base[0] = STYLES["gap"]

    shadow, contact = compute_shadows()  # 0.5 m, for the whole map
    n1, n2 = Noise(20, 1, octaves=2), Noise(40, 2, octaves=2)
    for out in (BUILD / "ground", BUILD / "roads"):
        if out.exists():
            for f in out.glob("*.png"):
                f.unlink()
        out.mkdir(exist_ok=True)
    previews = []
    for r0 in range(0, NY, px):
        a0, a1 = max(0, r0 - HALO), min(NY, r0 + px + HALO)
        ids = draw_ids(polys, rows_of, a0, a1)
        up = lambda m: np.repeat(np.repeat(m[a0 // 2 : a1 // 2], 2, 0), 2, 1)
        img, road = paint_strip(ids, a0, a1, aerial, cats, roads, base, stripes_dir, n1, n2, up(shadow), up(contact))
        keep = slice(r0 - a0, r0 - a0 + px)
        previews.append(img[keep][::8, ::8].copy())
        # Two layers. The roads are drawn as polygons with hard edges and sample their own layer, in which each road
        # colour runs on outward, so a pixel on the edge never picks up the verge. The ground layer has the roads
        # filled in with the colours around them, so its soft texture doesn't smear grey past those hard edges.
        ri = ndi.distance_transform_edt(~road, return_distances=False, return_indices=True)
        save_chunk_row(img[ri[0], ri[1]][keep], BUILD / "roads", r0)
        del ri
        gi = ndi.distance_transform_edt(road, return_distances=False, return_indices=True)
        save_chunk_row(img[gi[0], gi[1]][keep], BUILD / "ground", r0)
        del gi, img, road, ids
        print(f"ground rows {r0}-{r0 + px} of {NY}")
    Image.fromarray(np.concatenate(previews)).save(BUILD / "ground_preview.png")
    save_road_polygons(polys, roads, cats)
    print("ground done")


def paint_strip(ids, a0, a1, aerial, cats, roads, base, stripes_dir, n1, n2, shadow, contact):
    """Paint rows a0..a1 of the ground; returns the colours (uint8) and the road mask."""
    cat = cats[ids]
    img = base[ids]  # (rows, NX, 3) float32
    road = roads[ids]
    # The outer metre of a road stays clean: the photo's road edge never lines up exactly with the BGT polygon,
    # and its detail there turns a straight road edge into a blotchy one.
    road_rim = road & ~ndi.binary_erosion(road, iterations=4)
    photo = np.asarray(aerial[a0:a1])

    yy, xx = np.ogrid[a0:a1, 0:NX]
    yy, xx = yy.astype(np.float32), xx.astype(np.float32)
    # Field furrows along the long axis of each parcel.
    ang = stripes_dir[ids]
    field = cat == CAT["field"]
    along = xx * np.sin(ang) + yy * np.cos(ang)
    furrow = (np.sin(along * (2 * np.pi / 7.0)) > 0.3).astype(np.float32)
    img[field] *= (0.96 + 0.05 * furrow[field])[:, None]
    del along, furrow, ang

    # Orchards and tree nurseries: rows of small dark shrubs.
    orch = cat == CAT["orchard"]
    rows = ((xx.astype(np.int32) // 6) % 3 == 0) & ((yy.astype(np.int32) // 6) % 2 == 0)
    img[orch & rows] *= 0.72
    del rows

    n1, n2 = n1.rows(a0, a1), n2.rows(a0, a1)
    soft = np.isin(cat, list(SOFT))
    img[soft] *= (0.96 + 0.08 * n1[soft])[:, None]
    grassy = np.isin(cat, [CAT[k] for k in ("grass", "meadow", "berm", "bank", "orchard")])
    img[grassy] *= (0.95 + 0.1 * n2[grassy])[:, None]
    shrub = np.isin(cat, [CAT["shrub"], CAT["forest"], CAT["marsh"]])
    img[shrub & (n1 > 0.62)] *= 0.9
    img[shrub & (n1 < 0.3)] *= 1.05
    heath = cat == CAT["heath"]
    purple = np.array((132, 104, 118), np.float32)
    straw = np.array((168, 150, 102), np.float32)
    img[heath & (n2 > 0.6)] = img[heath & (n2 > 0.6)] * 0.5 + purple * 0.5
    img[heath & (n1 < 0.35)] = img[heath & (n1 < 0.35)] * 0.6 + straw * 0.4
    del soft, grassy, shrub, heath

    # Yards: lawn where the photo is green, light paving elsewhere.
    yard = cat == CAT["yard"]
    sm = ndi.gaussian_filter(photo.astype(np.float32), (6, 6, 0))
    greenish = ndi.median_filter((sm[..., 1] > sm[..., 0] + 2) & (sm[..., 1] >= sm[..., 2]), size=7)
    lawn = np.array((112, 156, 68), np.float32)
    paving = np.array((176, 170, 156), np.float32)
    img[yard & greenish] = lawn * (0.96 + 0.08 * n1[yard & greenish])[:, None]
    img[yard & ~greenish] = paving * (0.97 + 0.05 * n1[yard & ~greenish])[:, None]
    del sm, greenish, yard

    # Real objects from the aerial photo: parked cars, road markings, garden paths, sheds' surroundings.
    # Only distinct things come through (a strong local contrast), not the photo's grain.
    paved = np.isin(cat, [CAT[k] for k in ("asphalt", "motorway", "concrete_pavers", "tiles", "clinkers", "concrete",
                                           "gravel", "grass_pavers", "bridge")]) & ~road_rim
    yard = cat == CAT["yard"]
    lum = photo.astype(np.float32).mean(-1)
    strong = np.abs(lum - ndi.gaussian_filter(lum, 5)) > 14
    strong = ndi.binary_opening(strong, iterations=1)  # objects, not single noisy pixels
    del lum
    for k in range(3):
        ch = photo[..., k].astype(np.float32)
        hp = np.where(strong, np.clip(ch - ndi.gaussian_filter(ch, 5), -60, 60), 0)
        img[..., k][paved] += 0.7 * hp[paved]
        img[..., k][yard] += 0.3 * hp[yard]
        del ch, hp
    del paved, yard, strong

    # Keep a little of the real ground texture (tracks, paths, field patterns) on soft surfaces.
    lum = photo.astype(np.float32).mean(-1)
    detail = lum - ndi.uniform_filter(lum, 9)
    detail = np.clip(detail, -18, 18)
    keep = np.isin(cat, [CAT[k] for k in ("field", "heath", "meadow", "marsh", "dirt", "sand", "gap")]) & ~road_rim
    img[keep] += (0.2 * detail[keep])[:, None]
    del lum, detail, keep, photo

    # Pavement patterns.
    # Not on the roads: their layer is sampled by sharp-edged polygons, where a 1 m grid turns into moiré.
    pav = np.isin(cat, [CAT["tiles"], CAT["concrete_pavers"], CAT["clinkers"]]) & ~road
    grid = ((xx.astype(np.int32) % 4 == 0) | (yy.astype(np.int32) % 4 == 0))
    img[pav & grid] *= 0.97
    asph = np.isin(cat, [CAT["asphalt"], CAT["motorway"]])
    img[asph] *= (0.985 + 0.03 * n1[asph])[:, None]
    del pav, grid, asph

    # Water: ripples and a darker far bank, which is the side of the canal you look into.
    water = np.isin(cat, list(WATERY))
    ripple = (np.sin((xx * 0.7 + yy * 0.7) * 0.9 + n2 * 20) > 0.93) & (n1 > 0.55)
    img[water & ripple] = img[water & ripple] * 0.5 + np.array((140, 186, 214), np.float32) * 0.5
    land = ~water
    # The camera looks north-east, so the visible bank is the land to the north and east of the water.
    far = np.zeros_like(water)
    for k in range(1, 4):
        far |= np.roll(land, -k, axis=1) | np.roll(land, k, axis=0)
    bank = water & far
    img[bank] = np.array((92, 84, 62), np.float32)
    edge = water & ~bank & ndi.binary_dilation(land, iterations=1)
    img[edge] *= 0.8
    del ripple, far, bank, edge, xx, yy, n1, n2

    paint_osm(img, cat, a0)

    # Darken edges between unlike surfaces so plots read as crisp shapes. Roads get their edge from their polygon.
    hard = ~np.isin(cat, list(SOFT)) & ~road
    border = (cat != np.roll(cat, 1, 0)) | (cat != np.roll(cat, 1, 1))
    img[border & hard] *= 0.86
    del hard, border, road_rim

    # Baked shadows from buildings and trees, plus a contact shadow along every wall.
    img *= np.where(shadow[..., None], np.array((0.62, 0.66, 0.8), np.float32), 1.0)
    img[contact] *= 0.8
    return np.clip(img, 0, 255).astype(np.uint8), road


def save_chunk_row(img, out, r0):
    """Save one strip of CHUNK m (rows r0.. of the raster) as chunk PNGs."""
    px = int(CHUNK / GROUND_RES)
    iy = CHUNKS_Y - 1 - r0 // px
    for ix in range(CHUNKS_X):
        Image.fromarray(img[:, ix * px : ix * px + px]).save(out / f"{ix}_{iy}.png", optimize=False, compress_level=1)


def save_road_polygons(polys, roads, cats):
    """The road polygons and their kerbs in scene coordinates (x east, z south, from the center), for render/scene.js.

    The kerbs are the outlines of the road surfaces merged per kind of surface: so a road gets an edge where it
    meets the verge or a pavement of another kind, but not where the BGT happens to cut it into segments.
    """
    from shapely import STRtree
    from shapely.geometry import Polygon, box
    from shapely.ops import unary_union

    local = lambda ring: [(round(x - CX, 2), round(CY - y, 2)) for x, y, *_ in ring]
    rounded = lambda ring: [[round(x, 2), round(z, 2)] for x, z in ring.coords]
    extent = box(XMIN - CX, CY - YMAX, XMAX - CX, CY - YMIN)
    names = list(STYLES)
    shapes = [Polygon(local(rings[0]), [local(r) for r in rings[1:]]).buffer(0) for _, _, _, _, rings in polys]
    tree = STRtree(shapes)
    out, kinds = [], {}
    for i, (_, _, coll, _, rings) in enumerate(polys, start=1):
        if not roads[i]:
            continue
        shape = shapes[i - 1]
        if not shape.intersects(extent):
            continue
        # The BGT has overlaps (lawns lying on a footpath, roads on a viaduct over the motorway). The ground
        # raster paints them in list order, later ones on top, so the road keeps only what the raster shows:
        # minus every later polygon that isn't a road. Buildings stay out of it; they cover the road anyway.
        later = [shapes[j] for j in tree.query(shape) if j > i - 1 and not roads[j + 1] and names[cats[j + 1]] != "building"]
        if later:
            shape = shape.difference(unary_union(later))
        # Drop slivers thinner than 10 cm that the cut can leave along shared borders.
        shape = shape.buffer(-0.05, join_style="mitre").buffer(0.05, join_style="mitre")
        for part in getattr(shape, "geoms", [shape]):
            if part.geom_type != "Polygon" or part.is_empty:
                continue
            out.append({"rings": [rounded(part.exterior), *map(rounded, part.interiors)], "bridge": coll == "overbruggingsdeel"})
            kinds.setdefault(names[cats[i]], []).append(part)

    edges = []
    for shapes in kinds.values():
        # Closing by a few centimetres fuses neighbours whose shared border doesn't match exactly. Not clipped to
        # the map: the renderer clips per chunk, and a clip here would draw a kerb along the edge of the map.
        merged = unary_union(shapes).buffer(0.05, join_style="mitre").buffer(-0.05, join_style="mitre")
        for part in getattr(merged, "geoms", [merged]):
            if part.geom_type != "Polygon":
                continue
            for ring in [part.exterior, *part.interiors]:
                edges.append([[round(x, 2), round(z, 2)] for x, z in ring.coords])
    (BUILD / "roads.json").write_text(json.dumps({"polygons": out, "edges": edges}, separators=(",", ":")))
    print(f"{len(out)} road polygons, {len(edges)} kerb lines")


def paint_osm(img, cat, a0=0):
    """Sports pitches, riding arenas and graveyards from OpenStreetMap, drawn onto the ground: onto a strip of rows
    from a0 down, as tall as img."""
    path = RAW / "osm_landmarks.json"
    if not path.exists():
        return
    from geo import wgs_to_rd

    for el in json.load(open(path))["elements"]:
        t = el.get("tags", {})
        g = el.get("geometry")
        if el["type"] != "way" or not g:
            continue
        rd = np.array([wgs_to_rd(p["lat"], p["lon"]) for p in g])
        px = [((x - XMIN) / GROUND_RES, (YMAX - y) / GROUND_RES - a0) for x, y in rd]
        x0, y0 = np.floor(np.min(px, 0)).astype(int) - 4
        x1, y1 = np.ceil(np.max(px, 0)).astype(int) + 4
        H = img.shape[0]
        if x1 < 0 or y1 < 0 or x0 >= NX or y0 >= H:
            continue
        x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, NX), min(y1, H)
        w, h = x1 - x0, y1 - y0
        area = Image.new("L", (w, h), 0)
        ImageDraw.Draw(area).polygon([(a - x0, b - y0) for a, b in px], fill=1)
        area = np.array(area) > 0
        lines = Image.new("L", (w, h), 0)
        d = ImageDraw.Draw(lines)
        sub = img[y0:y1, x0:x1]
        # The pitch's own axes, from its outline.
        pts = np.array(px) - (x0, y0)
        if np.allclose(pts[0], pts[-1]):
            pts = pts[:-1]  # OSM repeats the first node to close the ring; it would pull the center toward it
        c = pts.mean(0)
        _, vecs = np.linalg.eigh((pts - c).T @ (pts - c))
        ua, va = vecs[:, -1], vecs[:, 0]
        hu = np.abs((pts - c) @ ua).max()
        hv = np.abs((pts - c) @ va).max()
        P = lambda a, b: tuple(c + a * hu * ua + b * hv * va)
        sport = t.get("sport")
        if t.get("landuse") == "cemetery":
            sub[area] = np.array((108, 150, 70), np.float32)
            gy, gx = np.mgrid[0:h, 0:w]
            along = (gx - c[0]) * ua[0] + (gy - c[1]) * ua[1]
            across = (gx - c[0]) * va[0] + (gy - c[1]) * va[1]
            stones = (np.mod(along, 7) < 2) & (np.mod(across, 12) < 3) & area
            sub[stones] = np.array((176, 176, 170), np.float32)
            path_m = (np.abs(along) < 3) | (np.abs(across) < 3)
            sub[area & path_m] = np.array((196, 186, 160), np.float32)
        elif sport == "tennis":
            sub[area] = np.array((190, 104, 72), np.float32)
            d.polygon([P(-0.8, -0.7), P(0.8, -0.7), P(0.8, 0.7), P(-0.8, 0.7)], outline=1, width=2)
            d.line([P(0, -0.8), P(0, 0.8)], fill=1, width=2)
            d.line([P(-0.45, -0.55), P(0.45, -0.55)], fill=1, width=1)
            d.line([P(-0.45, 0.55), P(0.45, 0.55)], fill=1, width=1)
        elif sport == "equestrian":
            sub[area] = np.array((214, 196, 154), np.float32)
            d.polygon([tuple(p) for p in pts], outline=1, width=2)
        elif t.get("leisure") == "pitch":
            # Football: mowing stripes and the full set of lines, scaled to the pitch.
            gy, gx = np.mgrid[0:h, 0:w]
            along = (gx - c[0]) * ua[0] + (gy - c[1]) * ua[1]
            stripe = (np.mod(along, 40) < 20) & area
            sub[area] = np.array((96, 156, 64), np.float32)
            sub[stripe] = np.array((110, 170, 72), np.float32)
            m = 0.94
            d.polygon([P(-m, -m), P(m, -m), P(m, m), P(-m, m)], outline=1, width=2)
            d.line([P(0, -m), P(0, m)], fill=1, width=2)
            r = 9.15 / GROUND_RES
            d.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], outline=1, width=2)
            for s_ in (-1, 1):
                d.polygon([P(s_ * m, -0.6), P(s_ * (m - 0.3), -0.6), P(s_ * (m - 0.3), 0.6), P(s_ * m, 0.6)], outline=1, width=2)
                d.polygon([P(s_ * m, -0.28), P(s_ * (m - 0.1), -0.28), P(s_ * (m - 0.1), 0.28), P(s_ * m, 0.28)], outline=1, width=2)
        else:
            continue
        sub[np.array(lines) > 0] = np.array((240, 240, 236), np.float32)


def compute_shadows(res=0.5):
    """Hard shadows at 0.5 m from building roofs and tree crowns, for the whole map."""
    nx, ny = int((XMAX - XMIN) / res), int((YMAX - YMIN) / res)
    top = np.zeros((ny, nx), np.float32)
    bot = np.full((ny, nx), np.inf, np.float32)

    v = np.fromfile(BUILD / "buildings.bin", dtype=np.float32).reshape(-1, 12)
    tris = v.reshape(-1, 3, 12)
    tris = tris[tris[:, 0, 8] == 2]  # roofs
    for t in tris:
        col = (t[:, 0] + CX - XMIN) / res
        row = (YMAX - (CY - t[:, 2])) / res
        c0, c1 = int(max(col.min(), 0)), int(min(col.max() + 1, nx))
        r0, r1 = int(max(row.min(), 0)), int(min(row.max() + 1, ny))
        if c1 <= c0 or r1 <= r0:
            continue
        gy, gx = np.mgrid[r0:r1, c0:c1].astype(np.float32) + 0.5
        (x0, x1, x2), (y0, y1, y2) = col, row
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(den) < 1e-9:
            continue
        a = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / den
        b = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / den
        c = 1 - a - b
        inside = (a >= -0.01) & (b >= -0.01) & (c >= -0.01)
        h = a * t[0, 1] + b * t[1, 1] + c * t[2, 1]
        sub = top[r0:r1, c0:c1]
        np.maximum(sub, np.where(inside, h, 0), out=sub)
        sb = bot[r0:r1, c0:c1]
        np.minimum(sb, np.where(inside, 0, np.inf), out=sb)

    trees = np.fromfile(BUILD / "trees.bin", dtype=np.float32).reshape(-1, 10)
    for x, z, h, r, base, *_ in trees:
        col, row = (x + CX - XMIN) / res, (YMAX - (CY - z)) / res
        rr = r / res
        c0, c1 = int(max(col - rr, 0)), int(min(col + rr + 1, nx))
        r0, r1 = int(max(row - rr, 0)), int(min(row + rr + 1, ny))
        if c1 <= c0 or r1 <= r0:
            continue
        gy, gx = np.mgrid[r0:r1, c0:c1].astype(np.float32) + 0.5
        dd = ((gx - col) ** 2 + (gy - row) ** 2) / (rr * rr)
        inside = dd < 1
        mid, half = (h + base) / 2, (h - base) / 2
        s = np.sqrt(np.clip(1 - dd, 0, 1)) * half
        sub = top[r0:r1, c0:c1]
        np.maximum(sub, np.where(inside, mid + s, 0), out=sub)
        sb = bot[r0:r1, c0:c1]
        np.minimum(sb, np.where(inside, mid - s, np.inf), out=sb)

    az, el = math.radians(SUN_AZIMUTH), math.radians(SUN_ELEVATION)
    dx, dy = math.sin(az), -math.cos(az)  # toward the sun, in columns and rows
    shadow = np.zeros((ny, nx), bool)
    maxh = float(top.max())
    steps = int(maxh / math.tan(el) / res) + 1
    for k in range(1, steps + 1):
        ox, oy = int(round(dx * k)), int(round(dy * k))
        z = k * res * math.tan(el)
        if z > maxh:
            break
        src_t = shift(top, ox, oy, 0)
        src_b = shift(bot, ox, oy, np.inf)
        shadow |= (src_t >= z) & (src_b <= z)
    occupied = top > 0.3
    shadow &= ~occupied
    contact = ndi.binary_dilation(occupied & (bot < 0.5) & (top > 1.5), iterations=1) & ~occupied
    return shadow, contact  # at 0.5 m: the caller scales them up per strip


def shift(a, ox, oy, fill):
    """out[r, c] = a[r + oy, c + ox]"""
    out = np.full_like(a, fill)
    h, w = a.shape
    rs, re = max(0, -oy), min(h, h - oy)
    cs, ce = max(0, -ox), min(w, w - ox)
    out[rs:re, cs:ce] = a[rs + oy : re + oy, cs + ox : ce + ox]
    return out


if __name__ == "__main__":
    main()
