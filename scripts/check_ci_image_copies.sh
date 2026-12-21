#!/usr/bin/env bash
# Keep CI's copies of Docker Hub images in GHCR, and say when a tag moves.
#
#   bash scripts/check_ci_image_copies.sh
#
# CI's service containers and named pulls use the copies listed in
# .github/ci-image-copies.txt, not Docker Hub: on 2026-12-16 a Docker Hub
# outage failed every unit shard before its first step. For each listed
# image this makes sure the copy exists, copying it by digest if it does
# not. It then reads the tag's digest on Docker Hub. When the tag has moved,
# it copies the new digest too and fails, naming the line and the pins to
# change; it never changes a pin itself, so a new image is tested in a PR
# first. A Docker Hub that does not answer is only a warning: the copies do
# not depend on it.

set -euo pipefail

LIST="${CI_IMAGE_LIST:-.github/ci-image-copies.txt}"
COPIES="${CI_IMAGE_COPIES:-ghcr.io/altakleos/hartmesh-ci-images}"
SOURCE="${CI_IMAGE_SOURCE:-docker.io/library}"
ATTEMPTS="${CI_IMAGE_ATTEMPTS:-3}"
PAUSE="${CI_IMAGE_PAUSE:-30}"
SUMMARY="${GITHUB_STEP_SUMMARY:-/dev/null}"
# Bound each registry call, so a stalled registry ends in a warning or an
# error inside the job's limit: with both registries down, five images take
# about 70 minutes of the workflow's 120.
READ_LIMIT="${CI_IMAGE_READ_TIMEOUT:-60}"
COPY_LIMIT="${CI_IMAGE_COPY_TIMEOUT:-600}"
ERRORS=$(mktemp)
trap 'unlink "$ERRORS"' EXIT

# The digest of $1, asked up to $ATTEMPTS times; the last error is kept in $ERRORS.
digest() {
  local attempt status
  for attempt in $(seq 1 "$ATTEMPTS"); do
    status=0
    timeout "$READ_LIMIT" crane digest "$1" 2> "$ERRORS" || status=$?
    if [ "$status" -eq 0 ]; then
      return 0
    fi
    if [ "$status" -eq 124 ]; then
      echo "timed out after ${READ_LIMIT}s" > "$ERRORS"
    fi
    if [ "$attempt" -lt "$ATTEMPTS" ]; then
      sleep "$PAUSE"
    fi
  done
  return 1
}

# Copies $SOURCE/<name>@<digest> to its tag in $COPIES and checks the result.
copy() {
  local image="$1" pinned="$2" destination
  destination="$COPIES:${image//:/-}-${pinned:7:12}"
  if ! timeout "$COPY_LIMIT" crane copy "$SOURCE/${image%%:*}@$pinned" "$destination" > /dev/null; then
    return 1
  fi
  [ "$(digest "$destination")" = "$pinned" ]
}

echo "### CI's copies of Docker Hub images" >> "$SUMMARY"
failed=0
lines=0
# The last line counts even without a newline.
while read -r image pinned extra <&3 || [ -n "${image:-}" ]; do
  case "$image" in '' | '#'*) continue ;; esac
  lines=$((lines + 1))
  if [ -n "${extra:-}" ] || ! [[ "$image" =~ ^[a-z0-9._-]+:[A-Za-z0-9._-]+$ && "$pinned" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    echo "::error title=Bad line::$LIST: '$image $pinned${extra:+ $extra}' is not '<name>:<tag> sha256:<digest>'"
    failed=1
    continue
  fi
  if ! digest "$COPIES@$pinned" > /dev/null; then
    if copy "$image" "$pinned"; then
      echo "::notice title=Copy made::$image, $pinned, was missing from $COPIES and has been copied"
    else
      echo "::error title=Copy missing::$COPIES@$pinned ($image) is missing and could not be copied"
      failed=1
      continue
    fi
  fi
  if ! current=$(digest "$SOURCE/$image"); then
    echo "::warning title=Docker Hub unreachable::could not read the digest of $image after $ATTEMPTS tries ($(tail -1 "$ERRORS")); checking again tomorrow"
    echo "- \`$image\`: Docker Hub did not answer" >> "$SUMMARY"
    continue
  fi
  if [ "$current" = "$pinned" ]; then
    echo "$image is still $pinned"
    echo "- \`$image\`: unchanged" >> "$SUMMARY"
    continue
  fi
  if copy "$image" "$current"; then
    echo "::error title=Docker Hub image moved::$image is now $current, which is copied to $COPIES. In a PR, change its line in $LIST and every pin of $COPIES@$pinned in .github/workflows to $COPIES@$current"
    echo "- \`$image\`: moved to \`$current\`, copied; change the pins" >> "$SUMMARY"
  else
    echo "::error title=Docker Hub image moved::$image is now $current, and copying it to $COPIES failed"
    echo "- \`$image\`: moved to \`$current\`, not copied" >> "$SUMMARY"
  fi
  failed=1
done 3< "$LIST"

if [ "$lines" -eq 0 ]; then
  echo "::error title=No images::$LIST lists no images"
  exit 1
fi
exit "$failed"
