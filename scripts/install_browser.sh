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
# On a CI runner, apt's Ubuntu mirror is measured before the first try. apt
# leaves a mirror only when it fails, never because it is slow: on 2026-12-22
# one runner drew about 0.1 MB/s from its mirror for 221 MB of packages, three
# times over, while others were served quickly. Below 2 MB/s, where the 221 MB
# that install needed would take about two minutes, other mirrors are
# measured at once and the fastest is written first in the runner image's
# mirror list, for this job only. apt checks Ubuntu's signatures whatever
# mirror serves a package. A measurement that fails changes nothing.
#
# A try is also stopped after four minutes. Of 400 installs, half took under
# 0.7 minutes and all but four under 2.5; those four had a slow mirror. Three
# limits add up to 12 minutes, and a calling job has at least 25; the cleanup
# after a stopped try has limits of its own and is normally quick. A mirror can
# turn slow after it was measured, so the one in use is then left too. Stopping a try
# does not stop apt: it runs as root under sudo, which passes the stop only to
# its own child, and the runner's user cannot signal root. So whatever still
# holds apt's locks is stopped as root, and any package setup it interrupted
# is finished. A stop while packages were being unpacked can leave some that
# setup cannot finish, and apt then refuses every later install until they are
# repaired (seen 2026-12-27), so apt repairs them, from the mirror now in use.
# Once a try has been stopped, every later failed try is cleaned up the same way,
# since a cleanup can fail too.
# Packages already downloaded stay for the next try.

set -euo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <install command>..." >&2
  exit 2
fi

ATTEMPTS="${INSTALL_BROWSER_ATTEMPTS:-3}"
PAUSE="${INSTALL_BROWSER_PAUSE:-15}"
LIMIT="${INSTALL_BROWSER_TIMEOUT:-240}"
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
# The mirror list is changed only on a CI runner, as the package lists are.
MIRRORS="${INSTALL_BROWSER_APT_MIRRORS:-}"
if [ -z "$MIRRORS" ] && [ "$RUNNER" = true ]; then
  MIRRORS="${INSTALL_BROWSER_RUNNER_MIRRORS:-/etc/apt/apt-mirrors.txt}"
fi
CURL="${INSTALL_BROWSER_CURL:-curl}"
# Bytes a second under which a mirror is slow.
MIN_SPEED=2000000
# Mirrors with every package, tried besides the listed ones when the first is slow.
EXTRA_MIRRORS=(http://us-east-2.ec2.archive.ubuntu.com/ubuntu/ http://us.archive.ubuntu.com/ubuntu/ https://archive.ubuntu.com/ubuntu/)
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

# The listed mirrors that carry every package, best priority (lowest number)
# first. security.ubuntu.com does not, so it is never measured or chosen. Fails
# on a list that is not all "address<TAB>priority:N" lines.
listed_mirrors() {
  [ -f "$MIRRORS" ] || return 1
  awk '
    /^[[:space:]]*(#|$)/ { next }
    $1 !~ /^https?:\/\// || !match($0, /[[:space:]]priority:[0-9]+([[:space:]]|$)/) { exit 1 }
    $1 !~ /^https?:\/\/security\.ubuntu\.com\// { p = substr($0, RSTART, RLENGTH); gsub(/[^0-9]/, "", p); print p + 0, NR, $1 }
  ' "$MIRRORS" | sort -k1,1n -k2,2n | awk '{ print $3 }'
}

# Bytes a second over the first 4 MiB of a large index that apt does not fetch,
# in at most five seconds, or "failed".
measure() {
  local speed status=0
  speed=$("$CURL" -sfL -o /dev/null -r 0-4194303 --max-time 5 -w '%{speed_download}' \
    "${1%/}/dists/$CODENAME/Contents-amd64.gz" 2> /dev/null) || status=$?
  if { [ "$status" -eq 0 ] || [ "$status" -eq 28 ]; } && [[ "$speed" =~ ^[0-9]+(\.[0-9]*)?$ ]]; then
    echo "${speed%.*}"
  else
    echo failed
  fi
}

host() {
  local name=${1#*://}
  echo "${name%%/*}"
}

rate() {
  if [ "$1" = failed ]; then
    echo "not measured"
  else
    awk -v bytes="$1" 'BEGIN { printf "%.2f MB/s", bytes / 1000000 }'
  fi
}

# Writes the list: the given mirrors in order, then security.ubuntu.com.
write_list() {
  local uri n=0 text=""
  for uri in "$@" $(awk '$1 ~ /^https?:\/\/security\.ubuntu\.com\// { print $1 }' "$MIRRORS"); do
    n=$((n + 1))
    text+="$uri"$'\t'"priority:$n"$'\n'
  done
  printf '%s' "$text" | $SUDO tee "$MIRRORS" > /dev/null
}

left=" "
# Before the first try ("false"), replaces a slow first mirror with a faster one.
# After a try stopped for time ("true"), leaves the first mirror for the fastest
# other one, unless that one is both slow and slower.
choose_mirror() {
  local stopped=$1 found current now=failed uri speed fd each i best="" best_speed=0
  local -a listed candidates=() fds=() speeds=() order=() measured=()
  if ! found=$(listed_mirrors) || [ -z "$found" ]; then
    if [ "$stopped" = true ]; then
      echo "::warning title=Ubuntu mirror kept::$MIRRORS is missing or not as expected"
    else
      echo "Ubuntu mirrors not measured: $MIRRORS is missing or not as expected"
    fi
    return 0
  fi
  mapfile -t listed <<< "$found"
  current=${listed[0]}
  # shellcheck source=/dev/null
  CODENAME=$(. /etc/os-release && echo "${VERSION_CODENAME:-}")
  if [ "$stopped" = false ]; then
    now=$(measure "$current")
    if [ "$now" = failed ]; then
      echo "Ubuntu mirrors not measured: nothing could be fetched from $(host "$current")"
      return 0
    fi
    if [ "$now" -ge "$MIN_SPEED" ]; then
      echo "Ubuntu mirrors: $(host "$current") $(rate "$now"); using it"
      return 0
    fi
  fi

  for uri in "${listed[@]:1}" "${EXTRA_MIRRORS[@]}"; do
    case " $current ${candidates[*]} $left " in *"//$(host "$uri")/"*) continue ;; esac
    candidates+=("$uri")
  done
  # All at once. A stopped try's mirror is measured with them.
  if [ "$stopped" = true ]; then
    exec {fd}< <(measure "$current")
  fi
  for i in "${!candidates[@]}"; do
    exec {each}< <(measure "${candidates[i]}")
    fds[i]=$each
  done
  if [ "$stopped" = true ]; then
    read -r now <&"$fd"
    exec {fd}<&-
  fi
  measured=("$(host "$current") $(rate "$now")")
  for i in "${!candidates[@]}"; do
    read -r speed <&"${fds[i]}"
    fd=${fds[i]}
    exec {fd}<&-
    speeds[i]=$speed
    measured+=("$(host "${candidates[i]}") $(rate "$speed")")
    if [ "$speed" != failed ] && [ "$speed" -gt "$best_speed" ]; then
      best=${candidates[i]} best_speed=$speed
    fi
  done
  local report
  report=$(printf '%s, ' "${measured[@]}")
  report="Ubuntu mirrors: ${report%, }"

  if [ -n "$best" ] && [ "$now" != failed ] && [ "$best_speed" -le "$now" ] &&
    { [ "$stopped" = false ] || [ "$best_speed" -lt "$MIN_SPEED" ]; }; then
    echo "::warning title=Ubuntu mirror kept::$report; none of the others is better, using $(host "$current")"
    return 0
  fi
  if [ -z "$best" ]; then
    # Nothing else could be measured. A stopped try still leaves its mirror for the next listed one.
    if [ "$stopped" = false ] || [ "${#listed[@]}" -lt 2 ]; then
      echo "::warning title=Ubuntu mirror kept::$report; using $(host "$current")"
      return 0
    fi
    order=("${listed[@]:1}")
  else
    # The fastest, with two more behind it for apt to turn to if it fails:
    # the fastest of the rest, and listed ones even if they were not measured.
    order=("$best")
    while IFS=' ' read -r _ uri; do
      [ "${#order[@]}" -ge 3 ] || order+=("$uri")
    done < <(
      for i in "${!candidates[@]}"; do
        uri=${candidates[i]} speed=${speeds[i]}
        [ "$uri" != "$best" ] || continue
        if [ "$speed" != failed ]; then
          echo "$speed $uri"
        elif [[ " ${listed[*]} " == *" $uri "* ]]; then
          echo "-1 $uri"
        fi
      done | sort -s -k1,1nr
    )
  fi
  if ! write_list "${order[@]}"; then
    echo "::warning title=Ubuntu mirror kept::$report; $MIRRORS cannot be changed"
    return 0
  fi
  left+="$current "
  local slow=""
  if [ -n "$best" ] && [ "$best_speed" -lt "$MIN_SPEED" ]; then
    slow="; all are under $(rate "$MIN_SPEED")"
  fi
  echo "::warning title=Ubuntu mirror left::$report; blacklisted $(host "$current") for this job$slow; using $(host "${order[0]}")"
}

if [ -n "$MIRRORS" ]; then
  choose_mirror false
fi

attempt=1
# Set once a stopped try on a runner may have left apt unfinished.
cleanup=false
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
      cleanup=true
    fi
  else
    echo "::warning title=Browser install tried again::try $attempt of $ATTEMPTS ended with exit status $status"
  fi
  if [ "$cleanup" = true ]; then
    release_locks
    # apt may have been stopped while it set packages up; the next install refuses until that is finished.
    $SUDO env DEBIAN_FRONTEND=noninteractive timeout 120 "${INSTALL_BROWSER_DPKG:-dpkg}" --configure -a ||
      echo "::warning title=Package setup not finished::dpkg --configure -a failed"
  fi
  if [ "$stopped" = true ] && [ -n "$MIRRORS" ]; then
    choose_mirror true
  fi
  # After the mirror, since a repair may download.
  if [ "$cleanup" = true ]; then
    $SUDO env DEBIAN_FRONTEND=noninteractive timeout -k 30 120 "${INSTALL_BROWSER_APT:-apt-get}" --fix-broken install -y --no-install-recommends ||
      echo "::warning title=Packages not repaired::apt-get --fix-broken install failed"
  fi
  attempt=$((attempt + 1))
  sleep "$PAUSE"
done
