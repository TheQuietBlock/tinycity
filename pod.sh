#!/usr/bin/env bash
# Run any step of the build inside a rootless Podman container, so the host needs nothing but Podman.
#   ./pod.sh ./build.sh                          the whole build
#   ./pod.sh python3 scripts/fetch.py            one step
#   ./pod.sh node render/run.mjs crop 0 0 2546 1303 --scale 0.6
#   ./pod.sh bash                                a shell inside
#   ./pod.sh --rebuild ...                       rebuild the image first (after editing container/Containerfile)
# POD_MEMORY (default 10g) caps the container's memory; POD_SWAP sets memory plus swap (default: unlimited swap).
# Only this repository is mounted (at /work); output lands in data/, out/ and site/ as usual, owned by you.
# The Python package cache and node_modules live in Podman volumes, not on the host.
# Clean up everything with: podman rmi isometric-build; podman volume rm isometric-uv isometric-node
set -euo pipefail
builtin cd "$(dirname "$0")"
IMAGE=isometric-build

if [ "${1:-}" = "--rebuild" ]; then
  shift
  podman build --pull --no-cache -t "$IMAGE" container/   # after editing container/Containerfile
elif ! podman image exists "$IMAGE"; then
  podman build -t "$IMAGE" container/
fi

tty=(); [ -t 0 ] && [ -t 1 ] && tty=(-it)
exec podman run --rm "${tty[@]}" \
  --userns=keep-id \
  --cap-drop=all \
  --security-opt=no-new-privileges \
  --memory="${POD_MEMORY:-10g}" --memory-swap="${POD_SWAP:--1}" --pids-limit="${POD_PIDS:-2048}" --shm-size=2g \
  -v "$PWD:/work:z" \
  -v isometric-node:/work/node_modules:U \
  -v isometric-uv:/cache/uv:U \
  "$IMAGE" \
  bash -c '[ -e node_modules/three ] || cp -r /opt/deps/node_modules/. node_modules/; exec "$@"' -- "${@:-bash}"
