#!/usr/bin/env bash
# Cut the rendered map into Deep Zoom pyramids and assemble site/, without rendering anything.
#   ./site.sh              from out/full-4.png, and out/full-4-v<look>.png for the other views in scripts/config.py
# Every run writes the tiles to a fresh folder (tiles-<stamp>/), named in map.json, so browsers never mix cached
# tiles of an older version with a new one.
set -euo pipefail
builtin cd "$(dirname "$0")"
SCALE="${SCALE:-4}"
[[ "$SCALE" =~ ^[0-9]+(\.[0-9]+)?$ ]] || { echo "Invalid SCALE: $SCALE" >&2; exit 1; }
SITE=site
mapfile -t VIEWS < <(builtin cd scripts && python3 -c "from config import VIEWS; print('\n'.join(map(str, VIEWS)))")

stamp=$(date +%Y%m%d-%H%M%S)
rm -rf "$SITE" && mkdir -p "$SITE/tiles-$stamp"

pyramid() {  # image, name under tiles-<stamp>/
  vips dzsave "$1" "$SITE/tiles-$stamp/$2" --tile-size 1024 --overlap 0 --suffix '.webp[Q=90]'
  rm -f "$SITE/tiles-$stamp/$2.dzi" "$SITE/tiles-$stamp/$2_files/vips-properties.xml"
}

for look in "${VIEWS[@]}"; do
  # Looking north-east (45) keeps the names it always had; the other views go into a folder of their own.
  suffix=$([ "$look" = 45 ] && echo "" || echo "-v$look")
  dir=$([ -z "$suffix" ] && echo "" || echo "v$look/")
  full="out/full-$SCALE$suffix.png"
  [ -f "$full" ] || { echo "skipping view $look: no $full" >&2; continue; }
  pyramid "$full" "${dir}map"
  # The buildings and trees once more, transparent elsewhere: the viewer lays them over the cars and walkers behind them.
  objects="out/objects-$SCALE$suffix.png"
  if [ -f "$objects" ]; then
    vips bandjoin "$full $objects" out/objects.v
    pyramid out/objects.v "${dir}objects"
    rm -f out/objects.v
  fi
done

python3 - "$SCALE" "$stamp" "$SITE" "${VIEWS[@]}" <<'PY'
import json, os, sys
scale, stamp, site, *views = sys.argv[1:]
m = json.load(open(f"out/tiles-{scale}/layout.json"))
m["views"] = []
for look in views:
    base = f"tiles-{stamp}/" + ("" if look == "45" else f"v{look}/")
    if not os.path.isdir(f"{site}/{base}map_files"):
        continue
    view = {"look": int(look), "tiles": f"{base}map_files/"}
    if os.path.isdir(f"{site}/{base}objects_files"):
        view["objects"] = f"{base}objects_files/"
    m["views"].append(view)
m.update({k: m["views"][0][k] for k in ("tiles", "objects") if k in m["views"][0]})
json.dump(m, open(f"{site}/map.json", "w"))
PY
cp viewer/index.html viewer/en.json viewer/og.png data/build/places.json data/build/hotspots.json data/build/routes.json data/build/history.json data/build/traffic.json "$SITE/"
# The public address for link previews (og:url, og:image): SITE_URL, or a site.env file next to this script that
# sets it (kept out of git). Without one, those tags are left out.
if [ -z "${SITE_URL:-}" ] && [ -f site.env ]; then
  SITE_URL=$(sed -n 's/^SITE_URL=//p' site.env | tail -n 1 | tr -d '\r' | sed "s/^['\"]//; s/['\"]$//")
fi
python3 - "$SITE/index.html" "${SITE_URL:-}" <<'PY'
import html
import sys
import urllib.parse
from pathlib import Path

p = Path(sys.argv[1])
url = sys.argv[2].rstrip("/")
text = p.read_text()
if url:
    parsed = urllib.parse.urlparse(url)
    local_http = parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1")
    if not parsed.hostname or (parsed.scheme != "https" and not local_http):
        sys.exit(f"Invalid SITE_URL (expected https:// URL): {url}")
    safe_url = html.escape(f"{url}/", quote=True)
    text = text.replace("__SITE_URL__", safe_url)
else:
    text = "\n".join(line for line in text.splitlines() if "__SITE_URL__" not in line) + "\n"
p.write_text(text)
PY
cp -r data/build/history "$SITE/history"
[ -d data/build/photos ] && cp -r data/build/photos "$SITE/photos"
touch "$SITE/.nojekyll"
echo "$SITE/ is ready: $(find "$SITE" -type f | wc -l) files, $(du -sh "$SITE" | cut -f1)"
