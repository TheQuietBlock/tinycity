# Tinycity: isometric Vianen

A zoomable isometric pixel-art map of Vianen (Utrecht) with Hoef en Haag, the village of Hagestein, the Lek and the south of IJsselstein with the Gerbrandytoren: 7.5 × 5.5 km, from the Lekpoort and the Voorstraat to the Everdingen interchange. It is rendered procedurally from Dutch open data, so it is exact, seamless and can be rebuilt from scratch.

Built on [Isometric Helenaveen](https://jankeesvw.github.io/isometric-helenaveen/) by [@jankeesvw](https://x.com/jankeesvw) ([code](https://github.com/jankeesvw/isometric-helenaveen)), which works the same way. That repository's README describes every step of the pipeline in detail.

## Quick start (in a container)

The host needs only [Podman](https://podman.io) (`sudo dnf install podman`). Everything else (Python, uv, Node, Playwright's Chromium, libvips, ImageMagick) lives in the image `container/Containerfile`, and the caches in Podman volumes, so nothing is installed on the host.

```sh
./pod.sh ./build.sh                       # everything: fetch, preprocess, render, cut tiles into site/
./pod.sh env RENDER_ONLY=1 ./build.sh     # render, stitch and cut again from data/build as it is
./pod.sh bash -c 'cd scripts && uv run --quiet landmarks.py'   # one step
./pod.sh bash                             # a shell inside
./pod.sh --rebuild ...                    # rebuild the image first (after editing container/Containerfile)
```

`pod.sh` runs rootless with `--userns=keep-id` (files stay yours), `--cap-drop=all` and `no-new-privileges`, and mounts only this repository. `POD_MEMORY` (default `10g`) caps its memory. Inside the container Chromium renders on the CPU with SwiftShader (`CHROMIUM_ARGS` in the Containerfile); outside it, `render/run.mjs` uses the GPU through Vulkan.

A full build takes about 80 minutes on 6 cores once the 1.3 GB of raw data is downloaded (preprocessing, then rendering four directions on the CPU into a 36,770 × 18,585 px image each), and `site/` comes to about 480 MB.

Look at the result in a temporary, read-only web container on http://localhost:8000:

```sh
podman run --rm -d --name tinycity-preview -p 127.0.0.1:8000:8000 -v "$PWD/site:/site:ro,z" \
  --cap-drop=all --security-opt=no-new-privileges --read-only --userns=keep-id \
  isometric-build python3 -m http.server 8000 -d /site
podman stop tinycity-preview
```

Remove everything the container added with `podman rmi isometric-build; podman volume rm isometric-uv isometric-node`.

## Pipeline

1. `scripts/fetch.py` downloads the raw data into `data/raw/`: 3D BAG buildings (LoD2.2 with roof shapes), BGT surfaces, the PDOK aerial photo at 25 cm, AHN surface and terrain heights at 50 cm, the BAG addresses of every place in `PLACES` that lies on the map (there is a second Vianen in Noord-Brabant), and roads, routes and points of interest from OpenStreetMap. Files that exist are skipped, so a second run after a busy Overpass server fetches only what is missing. The aerial and height chunks are numbered from the corner of the map: after changing the area, delete `data/raw` first.
2. `scripts/landmarks.py` holds the named places (buildings and points with a story, series to step through, masts). A landmark can bring its own `parts` instead of its 3D BAG shape, as the Gerbrandytoren does. `scripts/build_buildings.py` triangulates the 3D BAG and lays the aerial photo on every roof (`scripts/roof_atlas.py`).
3. `scripts/build_trees.py` finds individual trees in the AHN canopy height model.
4. `scripts/build_ground.py` paints the BGT polygons and bakes the sun shadows of buildings and trees into them, one 500 m strip at a time with a 64 m margin, so a large area fits in 10 GB.
5. `render/scene.js` (three.js, 2:1 isometric orthographic camera) is rendered tile by tile by `render/run.mjs` in headless Chromium, from all four diagonal directions (`VIEWS` in `scripts/config.py`).
6. `site.sh` cuts the image into a Deep Zoom pyramid of WebP tiles and assembles `site/` with `viewer/index.html` (OpenSeadragon): address search over Vianen, Hoef en Haag, Hagestein and IJsselstein, quick jumps, hover cards, series, the "Vianen van toen" tour (`scripts/build_history.py`), walking routes, traffic, evening mode, the Christmas lights on the Gerbrandytoren, and a link to this repository.

Overlays (search, hotspots, routes, tour, traffic) are JSON files next to the tiles: changing them needs only the small build script and `./pod.sh ./site.sh`, no new render. `node render/run.mjs crop <x> <y> <w> <h> --scale 4 --out out/crop.png` renders one region in seconds.

## Adapted from Helenaveen

- `scripts/config.py`: the area in RD New (x 131500–139000, y 442000–447500) and `PLACES = ("Vianen", "Hoef en Haag", "Hagestein", "IJsselstein")`; `short_address()` shows addresses outside Vianen with their place ("Dorpsstraat 1, Hagestein").
- The places and the tour of Helenaveen are gone. `scripts/landmarks.py` has a template and one place so far, the Gerbrandytoren (concrete shaft, platform and a 366.8 m steel mast); the viewer hides the series and the tour while they are empty.
- `viewer/index.html`: titles, texts and link previews for Vianen; quick jumps to the town centre, the Lek, Hoef en Haag, Hagestein and the Gerbrandytoren; the fixed spots `HOME`, `CENTRE` and `DIPPERS` as constants (the swimmers are off); the "make your own village" dialog replaced by a link to this repository.
- The Gerbrandytoren is the country's biggest Christmas tree from December to Epiphany: the viewer draws a cone of twinkling strings of lights and a star (`XMAS_TREE`), which glow in evening mode. `?xmas=1` or `?xmas=0` turns them on or off whatever the date.
- The tile pyramids are called `map_files/` instead of `helenaveen_files/`.
- `build_ground.py` and `build_trees.py` work in strips, so they fit in memory for an area this size.
- `build.sh` has `RENDER_ONLY=1`; the Chromium flags come from `CHROMIUM_ARGS`.

## Hosting on your own server (rootless)

The server only serves static files: it needs Podman, not the build tools. Build here, copy `site/` over, and run an unprivileged nginx as a systemd user service with the Quadlet unit in `container/tinycity.container`:

```sh
# from this machine
rsync -a --delete site/ server:tinycity/site/      # or: tar -C site -cf - . | ssh server 'tar -C tinycity/site -xf -'
scp container/tinycity.container server:.config/containers/systemd/

# on the server, as a normal user
systemctl --user daemon-reload && systemctl --user start tinycity
loginctl enable-linger "$USER"
curl -I http://127.0.0.1:8080/
```

The container runs as an unprivileged user with no capabilities and a read-only root filesystem, and it mounts the site read-only. It listens on `127.0.0.1:8080`. For a domain and HTTPS, put a reverse proxy or a tunnel in front of it; if that runs as a container, share a Podman network with it and use `http://tinycity:8080` (see the comments in the unit). On SELinux systems, the site files need the label `container_file_t` (`chcon -R -t container_file_t ~/tinycity/site`) when the user running the container does not own them. After a new build, copying `site/` again updates the site.

For link previews, set `SITE_URL` (or put `SITE_URL=https://…` in `site.env`, which git ignores) before `./site.sh`; it fills in `og:url` and `og:image`.

GitHub Pages works too: `./deploy.sh` publishes `site/` to the `gh-pages` branch as one fresh commit.

## Production: tinycity.vdgun.eu

The live site runs on pandora from [TheQuietBlock/box-of-pods](https://github.com/TheQuietBlock/box-of-pods): the units `web/tinycity.container` and `web/tinycity.nginx.conf` (see "Tiny city" in its README). It serves the output of `./site.sh` from `/var/www/tinycity`. `container/tinycity.container` in this repository is not used there.

The nginx config sends a Content-Security-Policy that allows the one inline `<script>` in `viewer/index.html` by its hash. When that script changes, update the `sha256-...` value in `web/tinycity.nginx.conf` in box-of-pods, or the map stops working. Compute the new hash with:

```sh
python3 -c "import re,hashlib,base64;s=open('viewer/index.html').read();b=re.findall(r'<script>(.*?)</script>',s,re.S)[0];print('sha256-'+base64.b64encode(hashlib.sha256(b.encode()).digest()).decode())"
```

The OpenSeadragon script from cdnjs carries a Subresource Integrity hash. When you change its version, replace the `integrity` value with the one cdnjs lists for that file.

## Still to do

- Places and stories in `scripts/landmarks.py` (Lekpoort, Grote Kerk, Stadhuis, Batenburg…), a tour in `scripts/build_history.py`

## Data

3D BAG (TU Delft, 3DGI, CC BY 4.0), BGT (CC0), AHN (CC0), BAG addresses (CC0) and the aerial photo (Beeldmateriaal Nederland, CC BY 4.0), all via [PDOK](https://www.pdok.nl). Roads, routes and points of interest © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) (ODbL). The viewer credits these on the map. The viewer loads OpenSeadragon (BSD-3-Clause) from cdnjs and its fonts from Google Fonts (SIL OFL); the build uses three.js (MIT) and Playwright (Apache-2.0). There is no music any more, and `viewer/og.png` is a screenshot of this map.

## Licence

The original invites everyone to do this. Its "Make your own village" button gives a prompt that says to clone [the code](https://github.com/jankeesvw/isometric-helenaveen), make the map for your own place and put it online. This map does exactly that, and credits the original here and on the map. The open data keeps its own licences (above).
