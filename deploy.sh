#!/usr/bin/env bash
# Publish site/ to GitHub Pages: one fresh commit on the gh-pages branch, force-pushed,
# so the tile pyramid never piles up in the repository history.
set -euo pipefail
builtin cd "$(dirname "$0")"
[ -f site/index.html ] || { echo "site/ is empty: run ./build.sh first" >&2; exit 1; }

remote=$(git remote get-url origin)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp -r site/. "$tmp"
git -C "$tmp" init -q -b gh-pages
git -C "$tmp" add -A
git_name=$(git config user.name || true)
git_email=$(git config user.email || true)
[ -n "$git_name" ] && [ -n "$git_email" ] || { echo "git user.name and user.email must be set" >&2; exit 1; }
git -C "$tmp" -c user.name="$git_name" -c user.email="$git_email" \
  commit -q -m "Publish map ($(git rev-parse --short HEAD))"
git -C "$tmp" push -q -f "$remote" gh-pages
sha=$(git -C "$tmp" rev-parse HEAD)
echo "Pushed $(find site -type f | wc -l) files to gh-pages"

# Wait for GitHub Pages to build exactly this commit; its builds sometimes fail for no stated reason,
# so ask for one more build before giving up.
repo=$(echo "$remote" | sed -E 's#^(ssh://git@github.com/|git@github.com:|https://github.com/)##; s#\.git$##')
if [[ ! "$repo" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]]; then
  echo "Unexpected GitHub repository slug: $repo" >&2
  exit 1
fi
for attempt in 1 2; do
  for _ in $(seq 60); do
    read -r status commit < <(gh api "repos/$repo/pages/builds/latest" --jq '.status + " " + .commit' 2>/dev/null || echo "unknown -")
    [ "$commit" = "$sha" ] && { [ "$status" = built ] || [ "$status" = errored ]; } && break
    sleep 10
  done
  if [ "$commit" = "$sha" ] && [ "$status" = built ]; then
    echo "GitHub Pages is live"
    exit 0
  fi
  echo "GitHub Pages build: $status, requesting another build" >&2
  gh api -X POST "repos/$repo/pages/builds" >/dev/null
  sleep 20
done
echo "GitHub Pages did not build $sha" >&2
exit 1
