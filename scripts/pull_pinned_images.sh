#!/usr/bin/env bash
# Make sure digest-pinned images are on this machine, asking the registry
# only for those that are not.
#
#   bash scripts/pull_pinned_images.sh ghcr.io/owner/name@sha256:<digest>...
#
# An image pinned by digest is the same image wherever it comes from, so one
# already here is used as it is. Asking the registry about it anyway can only
# fail: on 2026-12-21 a queue run stopped because the registry answered "not
# found" for an image the runner had pulled a minute before.
# A pull that fails, or that has not finished after ten minutes, is tried
# again, three times in all, after 15 and then 45 seconds. An image that still
# cannot be pulled fails the step.

set -euo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <image@sha256:digest>..." >&2
  exit 2
fi

ATTEMPTS="${PULL_PINNED_ATTEMPTS:-3}"
LIMIT="${PULL_PINNED_TIMEOUT:-600}"
read -r -a PAUSES <<< "${PULL_PINNED_PAUSES:-15 45}"
if ! [[ "$ATTEMPTS" =~ ^[1-9][0-9]*$ && "$LIMIT" =~ ^[1-9][0-9]*$ ]] || [ "${#PAUSES[@]}" -eq 0 ]; then
  echo "error: PULL_PINNED_ATTEMPTS and PULL_PINNED_TIMEOUT must be positive whole numbers and PULL_PINNED_PAUSES name at least one pause" >&2
  exit 2
fi
for pause in "${PAUSES[@]}"; do
  if ! [[ "$pause" =~ ^[0-9]+$ ]]; then
    echo "error: PULL_PINNED_PAUSES must be whole numbers of seconds" >&2
    exit 2
  fi
done

for image in "$@"; do
  # pull_base_images.sh allows tags: a Dockerfile's bases are what a build would take anyway.
  if [ -z "${PULL_PINNED_ALLOW_TAGS:-}" ] && ! [[ "$image" =~ @sha256:[0-9a-f]{64}$ ]]; then
    echo "error: $image is not pinned by digest" >&2
    exit 2
  fi
done

for image in "$@"; do
  if docker image inspect "$image" > /dev/null 2>&1; then
    echo "$image is already here"
    continue
  fi
  attempt=1
  while true; do
    status=0
    timeout "$LIMIT" docker pull --quiet "$image" || status=$?
    if [ "$status" -eq 0 ]; then
      break
    fi
    if [ "$attempt" -ge "$ATTEMPTS" ]; then
      echo "::error title=Image pull failed::$image: $attempt tries, last exit status $status"
      exit "$status"
    fi
    pause="${PAUSES[$((attempt - 1))]:-${PAUSES[$((${#PAUSES[@]} - 1))]}}"
    echo "::warning title=Image pull tried again::$image: try $attempt of $ATTEMPTS ended with exit status $status; trying again in ${pause}s"
    sleep "$pause"
    attempt=$((attempt + 1))
  done
done
