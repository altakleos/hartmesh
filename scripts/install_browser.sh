#!/usr/bin/env bash
# Run a Playwright browser install, trying again when it fails.
#
#   bash "$GITHUB_WORKSPACE/scripts/install_browser.sh" \
#     pnpm exec playwright install chromium --with-deps
#
# --with-deps runs apt-get, which stops at the first package source that
# refuses it. The runner image has package lists for packages.microsoft.com
# that no browser needs, and that host has answered 403. On a CI runner those
# lists are set aside first: renamed, so apt no longer reads them. Then the
# install runs up to three times. Only the install is tried again, never a test, and an
# install that keeps failing still fails the job.

set -euo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <install command>..." >&2
  exit 2
fi

ATTEMPTS="${INSTALL_BROWSER_ATTEMPTS:-3}"
PAUSE="${INSTALL_BROWSER_PAUSE:-15}"
SUDO="${INSTALL_BROWSER_SUDO-sudo}"
if ! [[ "$ATTEMPTS" =~ ^[1-9][0-9]*$ && "$PAUSE" =~ ^[0-9]+$ ]]; then
  echo "error: INSTALL_BROWSER_ATTEMPTS must be a positive whole number and INSTALL_BROWSER_PAUSE a whole number" >&2
  exit 2
fi
# Package lists are set aside only on a CI runner, which is thrown away after
# the job, never on a developer's machine.
SOURCES="${INSTALL_BROWSER_APT_SOURCES:-}"
if [ -z "$SOURCES" ] && [ "${GITHUB_ACTIONS:-}" = true ]; then
  SOURCES="${INSTALL_BROWSER_RUNNER_SOURCES:-/etc/apt/sources.list.d}"
fi
# A source line, one-line or deb822 (whose field names apt reads in any case),
# that names the host. A comment does not count.
ACTIVE='^[[:space:]]*(deb(-src)?[[:space:]]|URIs:)[^#]*packages\.microsoft\.com'

if [ -n "$SOURCES" ] && [ -d "$SOURCES" ]; then
  while IFS= read -r list; do
    if $SUDO mv "$list" "$list.disabled"; then
      echo "Set aside $list, which no browser needs"
    else
      echo "::warning title=Package list kept::could not set aside $list"
    fi
  done < <(grep -liE -s "$ACTIVE" "$SOURCES"/*.list "$SOURCES"/*.sources || true)
fi

attempt=1
while true; do
  status=0
  "$@" || status=$?
  if [ "$status" -eq 0 ]; then
    exit 0
  fi
  if [ "$attempt" -ge "$ATTEMPTS" ]; then
    echo "::error title=Browser install failed::$attempt tries, last exit status $status"
    exit "$status"
  fi
  echo "::warning title=Browser install tried again::try $attempt of $ATTEMPTS ended with exit status $status"
  attempt=$((attempt + 1))
  sleep "$PAUSE"
done
