#!/usr/bin/env bash
# Pull the images that Dockerfiles take from a registry, with retries, before
# `docker build`, which asks only once and then uses what is already here.
#
#   bash scripts/pull_base_images.sh backend/Dockerfile frontend-hm/Dockerfile
#
# Reads FROM and COPY --from, and fills ${NAME} from the file's ARG default.

set -euo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <Dockerfile>..." >&2
  exit 2
fi

images=$(awk '
  function expand(ref,    name) {
    while (match(ref, /\$\{[A-Za-z_0-9]+\}/)) {
      name = substr(ref, RSTART + 2, RLENGTH - 3)
      ref = substr(ref, 1, RSTART - 1) value[name] substr(ref, RSTART + RLENGTH)
    }
    return ref
  }
  function take(ref) {
    ref = expand(ref)
    if (!(ref in stage) && ref !~ /^[0-9]+$/ && ref != "scratch") print ref
  }
  FNR == 1 { split("", stage); split("", value) }
  $1 == "ARG" && (at = index($2, "=")) { value[substr($2, 1, at - 1)] = substr($2, at + 1) }
  $1 == "FROM" {
    i = 2
    while ($i ~ /^--/) i++
    take($i)
    if (toupper($(i + 1)) == "AS") stage[$(i + 2)] = 1
  }
  $1 == "COPY" && $2 ~ /^--from=/ { take(substr($2, 8)) }
' "$@" | sort -u)

SCRIPT_DIR=$(dirname "$0")
export PULL_PINNED_ALLOW_TAGS=1
# shellcheck disable=SC2086 # image references hold no spaces
bash "$SCRIPT_DIR/pull_pinned_images.sh" $images
