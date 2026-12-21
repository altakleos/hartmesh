#!/usr/bin/env bash
# Check that upstream's sandbox tags still name the digests the smoke job tests.
#
#   bash scripts/check_sandbox_upstream.sh
#
# The sandbox smoke job pulls copies of upstream's all-in-one-sandbox images
# from this repository's GHCR package, pinned by digest, so no PR check
# downloads from the Beijing registry. This is the one place that still asks
# that registry, and it only reads digests. When a tag has moved, it says what
# to copy and which pin to change, and fails. It never changes a pin itself:
# a new image is tested in a PR before any check uses it. A registry that does
# not answer is only a warning: it is often unreachable for a while, and the
# copies do not depend on it.

set -euo pipefail

WORKFLOW="${SANDBOX_SMOKE_WORKFLOW:-.github/workflows/sandbox-image-smoke.yml}"
UPSTREAM="${SANDBOX_UPSTREAM:-enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox}"
COPIES="${SANDBOX_COPIES:-ghcr.io/altakleos/hartmesh-sandbox-base}"
ATTEMPTS="${SANDBOX_WATCH_ATTEMPTS:-3}"
PAUSE="${SANDBOX_WATCH_PAUSE:-60}"
SUMMARY="${GITHUB_STEP_SUMMARY:-/dev/null}"
# Each upstream tag, and the smoke job's variable that pins its copy.
PAIRS=("latest SANDBOX_SMOKE_IMAGE_REF" "1.11.0 FOWNER_SMOKE_IMAGE_REF")

digest() {
  local reference="$1" attempt=1 answer
  while true; do
    if answer=$(crane digest "$reference"); then
      printf '%s\n' "$answer"
      return 0
    fi
    if [ "$attempt" -ge "$ATTEMPTS" ]; then
      return 1
    fi
    sleep "$PAUSE"
    attempt=$((attempt + 1))
  done
}

failed=0
for pair in "${PAIRS[@]}"; do
  read -r tag variable <<< "$pair"
  pinned=$(sed -nE "s#^ *${variable}: .*'${COPIES//./\\.}@(sha256:[0-9a-f]{64})'.*#\\1#p" "$WORKFLOW")
  if [ "$(printf '%s\n' "$pinned" | grep -c .)" != 1 ]; then
    echo "::error title=Pin not found::$WORKFLOW must pin $variable to exactly one $COPIES@sha256:<digest>"
    failed=1
    continue
  fi
  if ! digest "$COPIES@$pinned" > /dev/null; then
    echo "::error title=Copy missing::$COPIES@$pinned, which $variable pins, could not be read"
    failed=1
  fi
  if ! current=$(digest "$UPSTREAM:$tag"); then
    echo "::warning title=Upstream unreachable::could not read the digest of $UPSTREAM:$tag after $ATTEMPTS tries; checking again tomorrow"
    echo "- \`$tag\`: upstream did not answer" >> "$SUMMARY"
    continue
  fi
  if [ "$current" = "$pinned" ]; then
    echo "$UPSTREAM:$tag is still $pinned"
    echo "- \`$tag\`: unchanged, \`$pinned\`" >> "$SUMMARY"
    continue
  fi
  copy="$COPIES:upstream-$tag-${current:7:12}"
  echo "::error title=Upstream sandbox image moved::$UPSTREAM:$tag is now $current, but $variable pins $pinned. Copy it with: crane copy $UPSTREAM@$current $copy. Then change $variable in $WORKFLOW to $COPIES@$current in a PR, whose checks test the new image."
  echo "- \`$tag\`: moved to \`$current\`; copy it to \`$copy\` and change \`$variable\`" >> "$SUMMARY"
  failed=1
done
exit "$failed"
