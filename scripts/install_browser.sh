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
#
# On a CI runner each try is stopped after six minutes. An install normally
# takes under one (2.7 at the 99th percentile), but on 2026-12-21 one
# runner's Ubuntu mirror sent 83 kB/s and the job ran out of time in the
# install. Stopping the try does not stop apt: it runs as root under sudo,
# which passes the stop only to its own child, and the runner's user cannot
# signal root. So whatever still holds apt's locks is stopped as root, and
# any package setup it interrupted is finished, before the next try.

set -euo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <install command>..." >&2
  exit 2
fi

ATTEMPTS="${INSTALL_BROWSER_ATTEMPTS:-3}"
PAUSE="${INSTALL_BROWSER_PAUSE:-15}"
LIMIT="${INSTALL_BROWSER_TIMEOUT:-360}"
WAIT="${INSTALL_BROWSER_LOCK_WAIT:-30}"
SUDO="${INSTALL_BROWSER_SUDO-sudo}"
if ! [[ "$ATTEMPTS" =~ ^[1-9][0-9]*$ && "$LIMIT" =~ ^[1-9][0-9]*$ && "$WAIT" =~ ^[1-9][0-9]*$ && "$PAUSE" =~ ^[0-9]+$ ]]; then
  echo "error: INSTALL_BROWSER_ATTEMPTS, INSTALL_BROWSER_TIMEOUT and INSTALL_BROWSER_LOCK_WAIT must be positive whole numbers and INSTALL_BROWSER_PAUSE a whole number" >&2
  exit 2
fi
RUNNER=false
if [ "${GITHUB_ACTIONS:-}" = true ]; then
  RUNNER=true
fi
# Tries are limited on a runner, or when a limit is asked for. On a developer's
# machine the install runs as it always did, and may ask for a password.
LIMITED=false
if [ "$RUNNER" = true ] || [ -n "${INSTALL_BROWSER_TIMEOUT:-}" ]; then
  LIMITED=true
fi
# The locks apt and dpkg hold while they work, and the tool that finds who holds them.
read -r -a LOCKS <<< "${INSTALL_BROWSER_LOCKS:-/var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock}"
FUSER="${INSTALL_BROWSER_FUSER:-fuser}"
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

held() {
  $SUDO "$FUSER" -s "${LOCKS[@]}" 2> /dev/null
}

# Whatever still holds apt's locks is asked to stop, then made to.
release_locks() {
  local signal _
  if ! command -v "$FUSER" > /dev/null 2>&1; then
    echo "::warning title=fuser missing::$FUSER is not installed, so whatever holds apt's locks is not stopped"
    return 0
  fi
  for signal in TERM KILL; do
    held || return 0
    echo "Stopping what still holds apt's locks (SIG$signal)"
    $SUDO "$FUSER" -s -k "-$signal" "${LOCKS[@]}" 2> /dev/null || true
    for _ in $(seq 1 "$WAIT"); do
      held || return 0
      sleep 1
    done
  done
  echo "::warning title=apt still locked::apt's locks are still held after SIGKILL"
}

attempt=1
while true; do
  status=0
  if [ "$LIMITED" = true ]; then
    timeout -k 30 "$LIMIT" "$@" || status=$?
  else
    "$@" || status=$?
  fi
  stopped=false
  if [ "$LIMITED" = true ] && { [ "$status" -eq 124 ] || [ "$status" -eq 137 ]; }; then
    stopped=true
  fi
  if [ "$status" -eq 0 ]; then
    exit 0
  fi
  if [ "$attempt" -ge "$ATTEMPTS" ]; then
    if [ "$stopped" = true ]; then
      echo "::error title=Browser install failed::$attempt tries, the last stopped after ${LIMIT}s"
    else
      echo "::error title=Browser install failed::$attempt tries, last exit status $status"
    fi
    exit "$status"
  fi
  if [ "$stopped" = true ]; then
    echo "::warning title=Browser install tried again::try $attempt of $ATTEMPTS was stopped after ${LIMIT}s"
    if [ "$RUNNER" = true ] || [ -n "${INSTALL_BROWSER_LOCKS:-}" ]; then
      release_locks
      # apt may have been stopped while it set packages up; the next install refuses until that is finished.
      $SUDO env DEBIAN_FRONTEND=noninteractive timeout 120 "${INSTALL_BROWSER_DPKG:-dpkg}" --configure -a ||
        echo "::warning title=Package setup not finished::dpkg --configure -a failed"
    fi
  else
    echo "::warning title=Browser install tried again::try $attempt of $ATTEMPTS ended with exit status $status"
  fi
  attempt=$((attempt + 1))
  sleep "$PAUSE"
done
