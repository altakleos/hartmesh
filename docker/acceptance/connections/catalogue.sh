#!/usr/bin/env bash
# Run the packaged Settings UI and Gateway connection routes with loopback-only providers.
set -euo pipefail
: "${EVIDENCE:?}" "${GITHUB_SHA:?}" "${BACKEND_IMAGE:?}" "${FRONTEND_IMAGE:?}"

for component in backend frontend; do
  image=$BACKEND_IMAGE
  [[ $component == frontend ]] && image=$FRONTEND_IMAGE
  [[ $image =~ ^ghcr\.io/altakleos/hartmesh-${component}@sha256:[0-9a-f]{64}$ ]]
  revision=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")
  [[ $revision == "$GITHUB_SHA" ]]
done

scratch=$(mktemp -d "${RUNNER_TEMP:?}/catalogue-lifecycle.XXXXXXXX")
gateway=''
frontend=''
cleanup() {
  if [[ -n $frontend ]]; then docker rm -f "$frontend" >/dev/null; fi
  if [[ -n $gateway ]]; then docker rm -f "$gateway" >/dev/null; fi
}
trap cleanup EXIT
gateway=$(docker run -d --pull never --network none --cap-drop ALL --security-opt no-new-privileges \
  --mount "type=bind,src=$PWD/backend/tests/support,dst=/fixture/support,readonly" \
  --workdir /app/backend -e PYTHONPATH=/fixture:/app/backend -e CONNECTION_FIXTURE_PORT=8001 \
  --entrypoint /app/backend/.venv/bin/python "$BACKEND_IMAGE" -B -m support.service_gateway)
frontend=$(docker run -d --pull never --network container:"$gateway" --cap-drop ALL --security-opt no-new-privileges \
  -e DEER_FLOW_AUTH_DISABLED=1 -e DEER_FLOW_INTERNAL_GATEWAY_BASE_URL=http://127.0.0.1:8001 \
  -e NEXT_TELEMETRY_DISABLED=1 -e PORT=3000 "$FRONTEND_IMAGE")
[[ $(docker inspect --format '{{.Image}}' "$gateway") == "$(docker image inspect --format '{{.Id}}' "$BACKEND_IMAGE")" ]]
[[ $(docker inspect --format '{{.Image}}' "$frontend") == "$(docker image inspect --format '{{.Id}}' "$FRONTEND_IMAGE")" ]]
pid=$(docker inspect --format '{{.State.Pid}}' "$gateway")
namespace=(sudo nsenter --target "$pid" --net --setgid "$(id -g)" --setuid "$(id -u)" --)
for address in http://127.0.0.1:8001/fixture http://127.0.0.1:3000; do
  "${namespace[@]}" curl --noproxy '*' --silent --fail --retry 45 --retry-delay 1 --retry-connrefused --max-time 5 "$address" >/dev/null
done

(
  cd frontend-hm
  "${namespace[@]}" env -i PATH="$PATH" HOME="$HOME" CONNECTION_FIXTURE_PORT=8001 E2E_FRONTEND_PORT=3000 \
    CONNECTION_CANDIDATE_EVIDENCE="$scratch" ./node_modules/.bin/playwright test \
    -c playwright.service-connections.config.ts --output="$scratch/browser" --reporter=json \
    --grep '(Gmail|Stripe) connects, checks and disconnects a company account in Settings$|Saved chat dismisses one offer and returns to the other after Gmail sign-in$' \
    > "$scratch/browser.json" 2> "$scratch/browser.log"
) || {
  echo 'Signed catalogue browser lifecycle failed.' >&2
  # Publish the fixed profile name and source line. Keep URLs, browser logs and test data on the ephemeral runner.
  jq -r '.. | objects | select(has("tests") and has("title")) |
    (if (.title | startswith("Gmail ")) then "Gmail" elif (.title | startswith("Stripe ")) then "Stripe" elif (.title | startswith("Saved chat ")) then "Saved chat" else empty end) as $service |
    .tests[].results[] | select(.status != "passed" and .status != "skipped") |
    "\($service) failed; reported source line \(.errors[0].location.line // "unknown")"' "$scratch/browser.json" >&2 || true
  exit 1
}

jq -es --arg revision "$GITHUB_SHA" --arg backend "$BACKEND_IMAGE" --arg frontend "$FRONTEND_IMAGE" \
  'select(length == 3 and .[:2] == [{"service":"gmail","scope":"company","tool":"get_message"},{"service":"stripe","scope":"company","tool":"get_stripe_account_info"}]
     and .[2] == {service:"gmail",scope:"personal",dismissed:true,returned_to_chat:true,eligible_after_connect:false}) |
   {complete:true, revision:$revision, backend:$backend, frontend:$frontend, operations:.[:2], suggestion:.[2]}' \
  "$scratch/gmail.json" "$scratch/stripe.json" "$scratch/suggestion.json" > "$scratch/receipt.json"
install -m 0644 "$scratch/receipt.json" "$EVIDENCE/catalogue-lifecycle.json"
