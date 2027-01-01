# Docker, nginx and provisioner (`docker/`)

Compose files, nginx configuration and the sandbox provisioner. The Helm chart
in `deploy/helm/` carries the same nginx routes.

The mounted Compose qualification for company MCP connections runs three read-only
fixtures from the signed backend image. Their counters distinguish requests, discovery,
and real tool calls. See [release qualification](../RELEASING.md#company-connection-qualification).
The signed catalogue Settings rehearsal uses a separate network namespace with
only loopback. Mount test support alone and load application modules from the image.

The dispatch-only upgrade rehearsal (`.github/workflows/upgrade-rehearsal.yml`) installs a
published bundle on a loop-backed data disk, upgrades it in place and takes the way back.
Its rules and host commands sit in `backend/tests/_compose_upgrade_rehearsal.py`;
`backend/tests/test_upgrade_rehearsal_contract.py` checks them and the workflow without
Docker. See [upgrade rehearsal](../RELEASING.md#upgrade-rehearsal).

The Docker acceptance job runs ordinary recovery against the pinned Compose AIO
image in open mode and with the default allowlist relay. The command fsyncs one
effect before Docker removes its original full ID. Keep the receipt unknown and
require fresh admission before using the stored files. The hosted allowlist
case binds a verified ext4 backing and holds the real pool owner and native
journal. When the missing primary leaves its relay and networks, keep their
custody and report the incomplete cleanup. The fixture removes only previously
captured original IDs and checks their absence before qualifying a fresh owner
on the same journal and reading the saved files. The native withdrawal cases
also exercise the startup census's removal of unclaimed relay and network
leftovers. The resident cases qualify synth Home containment and replacement.
[Operator qualification](../deploy/compose/README.md#storage-and-agents).

`sandbox/slim.py` checks the vendor sources at image build time. Only the full
set of slim switches and a zero-sized Jupyter pool select deferred kernel
imports and the on-demand web terminal. On a base update check the API
lifespan, kernel creation and both web terminal handlers before updating
the digests. Keep the persistent command shell and its pool independent.

```bash
cd backend && python -m pytest tests -q -k "nginx or compose or sigterm"
```

- **Place the browser-stream WebSocket location before the generic threads
  location** in the Docker, local and Helm nginx configs. nginx takes the first
  matching regex.
- The run-input submission location also precedes the generic threads regex.
  Stream multipart Queue requests under the upload ingress limit. The hosted
  Compose qualification sends same-named files into ordinary and synth follow-ups
  and verifies the hashes returned by the file tool.
- Use the same 65 MiB streaming location for scoped and unscoped synth Home
  uploads and synth conversation attachments in both Compose nginx configs.
- Sandbox management stays on the internal provisioner service. Public API
  requests go to the Gateway in every maintained nginx configuration.
- **Publish a port with an explicit bind address.** A bare `"${PORT}:2026"`
  binds `0.0.0.0`. Both Compose files default the host to `127.0.0.1`. Only the
  published nginx port is external.
- **A dev `environment:` entry outranks `env_file`.** `make docker-start` runs
  Compose from `docker/` without `--env-file`, so `${VAR:-}` sees only the
  shell. Add a `.env` key that such an entry passes through to the dotenv export
  list in `scripts/docker.sh`, or the container gets an empty value.
- **The root `PORT` controls Docker ingress only.** Local Next.js stays on
  `3000`, so a value in `.env` cannot redirect the wait for the dev port.
- **Production starts the Gateway with the image's Python and `exec`**, and
  Compose sets `init: true`, so SIGTERM reaches the Gateway.
- **In PVC mode the provisioner declares the user-data volume once.** Extra
  mounts and Lark broker credential mounts reuse it with their own sub-paths.
  Credential mounts stay broker-only, and hostPath mode keeps distinct volumes.
- **Provisioner thread directories use the ordinary Gateway storage mapping.**
  Pod and Service IDs remain stable. Helm's shared claim tracks the Gateway's
  startup storage check. Compose hostPaths require explicit qualification or
  verified physical sharing with the Gateway, even when path spelling matches.
  Keep the qualified create endpoint distinct so older provisioners refuse it.
  Redact validation errors for both create endpoints.
- **Keep local temp paths relative to the checkout** and aligned with
  `scripts/serve.sh` and `scripts/nginx.sh`. Docker log and restart commands
  resolve `DEER_FLOW_ROOT` from the checkout before they call Compose, the same
  as start and stop.
