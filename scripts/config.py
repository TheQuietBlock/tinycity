"""Shared settings: the area we render, in RD New (EPSG:28992) meters."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
BUILD = ROOT / "data" / "build"

# The places on the map as the BAG names them (woonplaatsnaam), for the address search; the first is the main one,
# whose addresses go without the place name. SLUG names files and the user agent.
PLACES = ("Vianen", "Hoef en Haag", "Hagestein", "IJsselstein")
SLUG = "vianen"

# Vianen (Utrecht), the walled town on the Voorstraat, with Hoef en Haag and the village of Hagestein to the east, the
# Lek with its north bank, and to the north-west the south of IJsselstein with the Gerbrandytoren: 7.5 x 5.5 km. The
# margin around the tower keeps its 367 m top inside the picture from all four directions.
XMIN, YMIN, XMAX, YMAX = 131500, 442000, 139000, 447500
CX, CY = (XMIN + XMAX) / 2, (YMIN + YMAX) / 2

# Downloads and ground textures come in square chunks of this many meters.
CHUNK = 500
NX, NY = int((XMAX - XMIN) / CHUNK), int((YMAX - YMIN) / CHUNK)

# Ground raster resolution in meters per pixel.
GROUND_RES = 0.25

# The compass directions the map is rendered from (render/run.mjs --look); the first is the one the viewer opens on.
VIEWS = (45, 135, 225, 315)


def short_address(label):
    """A BAG label such as "Voorstraat 1, 4132AP Vianen" as the viewer shows it: "Voorstraat 1", with the place
    added for places other than the first ("Dorpsstraat 1, Hagestein")."""
    street, _, rest = label.partition(", ")
    place = rest.split(" ", 1)[1] if " " in rest else rest
    return street if place == PLACES[0] else f"{street}, {place}"


def write_area():
    """The renderer and the viewer read the area from here."""
    BUILD.mkdir(parents=True, exist_ok=True)
    (BUILD / "area.json").write_text(
        json.dumps({"xmin": XMIN, "ymin": YMIN, "xmax": XMAX, "ymax": YMAX, "cx": CX, "cy": CY, "chunk": CHUNK, "nx": NX, "ny": NY})
    )
