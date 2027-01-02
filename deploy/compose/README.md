# HartMesh tenant VM compose profile

## Local memory search

Provision 7 GiB of RAM. The Gateway uses a private HTTP service to compare a
question with saved facts. The service runs EmbeddingGemma 300M in 4-bit ONNX
format on two CPU threads. It has no public port or internet route. Only the
Gateway shares its internal Docker network. Reserve `10.201.27.0/29`
for this bridge. The Gateway uses the numeric address `10.201.27.2` so
that stopping the service cannot redirect requests through a DNS search domain.

Before building a server image, read the [Gemma terms](embeddings/TERMS.txt),
[use restrictions](embeddings/PROHIBITED_USE.txt) and [notice](embeddings/NOTICE.txt).
From this directory, run `bash scripts/fetch-embedding-files.sh` with curl and
GNU coreutils available. It downloads the three files pinned in
`embeddings/files.txt` and verifies their sizes and SHA-256 digests. They live
in `embeddings/model/` on the server. The published containers contain no weights.
When replacing the bundle, run the command again with the previous
`embeddings/model` directory as its only argument to reuse verified files.
Ensure uid 1000 can read them. Restart the embeddings service after replacing files.

To opt out, set `HARTMESH_MEMORY_BY_MEANING=off` in the installation's
`.env` and recreate the services. On a 6 GiB guest the model stays unloaded.
If files are missing or damaged, inspect the service log with
`docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env logs embeddings`.
The health check reports process availability even when the model is offline.
Search uses words when the service is unavailable. Changing the configured
address to an external server sends every indexed item's text and every search
question to that server. This includes messages used to update memory.

The Gateway reads `memory.backend_config.embedding` in `config.yaml`.
The local service uses `embeddinggemma-300m`, returns 768 numbers per text
and reads up to 512 tokens. Keep the question and item prefixes in the
profile when using this model. The Gateway's `max_chars` includes the prefix.
If you replace the model with one that produces different vectors, give
it a distinct model name even if it accepts the same input format.
The Gateway indexes existing facts in the background. Searches use words
until every memory in the search is ready. Removing the entire
`embedding` setting stops submissions to the configured address.

### Sizing memory search

Under `memory.backend_config.embedding`, set `max_active` (1–8, default 3)
and `max_waiting` (0–31, default 7) to whole numbers. The sum cannot
exceed 32. This bounds threads occupied by semantic lookups. Use zero
waiting places for immediate word search when busy. Existing
configurations inherit both defaults. Delete either override to restore
its default. Restart the Gateway after editing the file. On live settings
replacement, outstanding work still counts until it finishes. Queued
questions for the old settings use words. Neither setting changes stored
vectors or requires a rebuild.

Each Gateway process admits questions in arrival order and holds a place
through ranking. Waiting, recovery and encoding share one second. An extra
transport and worker allow indexing to progress. For a shared endpoint,
budget up to `max_active + 1` requests per process. The bundled service
accepts nine requests across all clients and encodes one text at a time
to bound model memory. It yields between texts in an indexing batch.
It checks the Gateway's deadline before starting a text. If less time
remains than its fastest observed encode after warm-up, it skips that
text and resets the estimate. Keep the
clocks aligned. External services may continue after the Gateway stops
waiting.

Size for peak arrivals and check actual recall with indexing running.
For example, a serial encoder processing 20 texts per second can handle a
burst of ten within a second. With three active and seven waiting, allow
about 360 ms for admission at the 95th percentile. At 350 ms per encoding,
plan for pairs, since three serial encodes exceed the deadline. For a
shared service processing 100 texts per second, a comparable burst can
reduce that wait to about 80 ms. These figures are illustrative. If
`full` rises while `expired` stays low and indexing keeps up, try adding
waiting places. Raise the active limit only with spare service capacity.

Search Gateway logs for `Memory retrieval totals`. Compare successive
process totals, logged on activity at most once every 30 seconds.
`indexed` counts committed item rows and `ready` counts revisions
finished, including empty memories. Neither proves searches are working.
`mixed` counts rankings using meaning and words. Word fallbacks include
`not_ready`, `invalid_vectors`, `full` (no waiting place), `transport_full`,
`service_full`, `expired`, `paused`, `unavailable` and `changed`.
Check `waited` and cumulative `wait_ms` against `expired` before adding
waiting places. Compare `probes` and `recovered` after a failure.
The current `handoffs`, `active`, `waiting`, `oldest_ms`, `questions` and `transports`
show outstanding work. A healthy process can still be returning only words.

## First upgrade to database memory

Stop all Gateway containers and other writers before the upgrade. Back up
PostgreSQL and the persistent home volume together, including any separate
memory root. Start only the new version. Allow up to five additional PostgreSQL
connections per process that uses personal memory.

The Gateway moves facts and learning progress before serving. Summaries go
away. Source files are removed after commit. Check startup logs for unreadable
memories, which start empty and retain their original files. To roll back,
stop writers and restore both backups with the old version.
See [memory upgrades](../../docs/guide/memory.md#upgrading-to-database-storage).

The `frontend` image is built from `frontend-hm/Dockerfile`, with the app still
installed at `/app/frontend`. Service names and cache mounts remain stable.
The sibling `frontend/` source is an upstream reference. Source changes take
effect on tenants only after the normal candidate publish and digest pinning;
the checked-in image pins continue to identify their existing release.

One KVM guest per customer. Inside it the whole stack runs under Docker
Compose: gateway, frontend, nginx, PostgreSQL 16, Redis 7, with sandboxes
created by the Gateway's local Docker backend as containers under gVisor
(`runsc`). This directory is the profile that guest boots from, and it is
the deployment path this distribution releases. Nothing of Kubernetes is
present in the guest.

The reason for a VM at all is blast radius: the Gateway needs the host Docker
socket to create sandboxes, and a socket that grants root-equivalent control
of one customer's own guest is a trade the operator accepts, where the same
socket on a shared cluster would not be.

## What the operator does with this directory

The golden VM image copies this directory to `/opt/hartmesh` (root-owned,
`0755` directories, every file `0644`, every exec bit stripped) and pre-pulls
every line of `images.txt` by digest. Each tenant clone gets one data disk
mounted at `/srv/hartmesh` with `postgres/ redis/ home/ uploads/ artifacts/`
pre-created as uid/gid 1000, mode `0750`, plus a single `.env` written by the
operator's onboarding verb. The stack is started with:

```bash
docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env up -d
```

Once a tenant uses provider keys set in the product, this command and every
other `up` in this README also need `HARTMESH_PROVIDER_KEYS_SECRET` in the
command's own environment, for example
`HARTMESH_PROVIDER_KEYS_SECRET="$(cat /path/off/the/data/disk)" docker compose ... up -d`;
an `up` without it leaves those providers with no key (§ "Provider keys in
the product").

Nothing in the bundle relies on being executable: every script `compose.yaml`
runs is invoked as `sh /opt/hartmesh/...`, and the operator tools under
`scripts/` are invoked as `bash scripts/...` (their headers say so).

## The `.env` contract

The operator writes exactly these keys; the profile consumes them and needs no
other. Documentation values are in `.env.example`, which renders under
`docker compose config` on its own.

| Key | Consumed by |
| --- | --- |
| `HARTMESH_TENANT` | `DEER_FLOW_TENANT_ID` on the Gateway (a DNS label). |
| `HARTMESH_PUBLIC_HOST` | nginx server name, the public address for Telegram buttons, the sign-on callback and the HTTPS return address for catalogue connections. The frontend derives its API origin from the page. |
| `HARTMESH_CHANNEL_VERIFY` | Set to `on` to include undated chat apps. Otherwise leave unset. |
| `HARTMESH_MODEL_VERIFY` | Test systems only. Set `on` to try model providers lacking a verification date. Omit elsewhere. No other value is valid. |
| `HARTMESH_CONNECTION_VERIFY` | On a dedicated verification installation, `on` includes undated catalogue entries and logs a notice at Gateway startup. Leave this unset on customer installations. |
| `HARTMESH_TECHNICAL_SCREENS` | `on` shows administrators the technical screens. Leave it out at a customer. Any other value, an empty one too, refuses to render and the Gateway does not start (§ "Technical screens"). |
| `HARTMESH_TRUSTED_PROXIES` | nginx `set_real_ip_from`, one per comma-separated address or CIDR. The front-door proxies whose `X-Forwarded-For` is trusted as the client address. |
| `HARTMESH_LISTEN` | nginx's published port, `<bind address>:<port>`; the only published port in the stack. |
| `HARTMESH_DATA_DIR` | Every bind mount, `DEER_FLOW_HOME`, `DEER_FLOW_HOST_BASE_DIR`, the rendered `config.yaml`, and the service-level `env_file` (`${HARTMESH_DATA_DIR}/.env`). Fixed at `/srv/hartmesh` by `config.yaml`, see below. |
| `SANDBOX_RUNTIME` | `DEER_FLOW_SANDBOX_RUNTIME`: the OCI runtime name each sandbox container runs under (`runsc` on the VM). |
| `SANDBOX_EGRESS` | `allowlist` (also when absent) or `open`; selects the `sandbox.network` block of the rendered `config.yaml`. Any other value refuses to render and the Gateway does not start. |
| `POSTGRES_PASSWORD` | `initdb` on the first start and `DATABASE_URL` on every start. Stable for the tenant's lifetime. |
| `REDIS_PASSWORD` | `redis-server --requirepass` and `DEER_FLOW_STREAM_BRIDGE_REDIS_URL`. Stable for the tenant's lifetime. |
| `AUTH_JWT_SECRET` | The Gateway's session-signing secret, so sessions survive a `home/` restored from backup. |
| `HARTMESH_SIGN_ON_ISSUER`, `HARTMESH_SIGN_ON_CLIENT_ID`, `HARTMESH_SIGN_ON_CLIENT_SECRET` | The sign-in mode, one side or the other: all three present is sign-on only, the identity provider as the one way in (§ "Sign-in"). Read by `gateway/render_config.py`; the secret reaches the Gateway as the reference `$HARTMESH_SIGN_ON_CLIENT_SECRET` and is never written to disk. |
| `HARTMESH_LOCAL_PASSWORDS` | The other side: exactly `allowed`, and none of the three above, is local passwords. Neither side, both, one or two of the three, or local passwords without `HARTMESH_LOCAL_REGISTRATION` refuses to render and the Gateway does not start. |
| `HARTMESH_LOCAL_REGISTRATION` | Local-password mode only, and required there: exactly `open` (visitors may create their own account) or `closed` (an administrator adds each person). Absent, empty or any other value refuses to render; set beside the sign-on keys it refuses too (§ "Local passwords"). |

Provider keys follow verbatim, any subset of the `*_API_KEY` names
`config.example.yaml` references; nothing guarantees any particular one is
present. Both datastore passwords are embedded in DSNs as-is, so they must be
URL-safe (the operator generates them that way).

Values pass through Compose's dotenv parser twice (the `--env-file` and the
Gateway's `env_file` are the same file): a bare `$NAME` or `${NAME}` inside a
value is interpolated, ` #` after whitespace starts a comment, and surrounding
quotes are stripped. A secret carrying a `$` would therefore be silently
rewritten before the Gateway saw it. The operator single-quotes every value it
does not fix itself (the bao secrets, every provider key, and the sign-on
client secret), which disables interpolation entirely, and refuses a value
containing a single quote or a newline, which the format cannot carry. The
fixed keys are quote-free by construction; an issuer URL carrying `#` or `$`
must be single-quoted too.

Only the Gateway receives the whole `.env` (`env_file`). The frontend and nginx
get explicit `environment:` entries and never see a provider key.

### Optional keys

| Key | Consumed by |
| --- | --- |
| `HARTMESH_USERS` | User slot count, 1–100; absent 10. (§ "Storage and agents"). |
| `HARTMESH_USER_STORAGE_GIB` | User capacity, 1–1024 GiB; absent 1. (§ "Storage and agents"). |
| `HARTMESH_SYNTHS` | Synths the company may have, and synth slots, 0–100; absent 10; 0 turns synths off. (§ "Storage and agents"). |
| `HARTMESH_SYNTHS_PER_USER` | Synths one person may own, 0–100; absent 5. (§ "Storage and agents"). |
| `HARTMESH_SYNTH_STORAGE_GIB` | Synth capacity, 1–1024 GiB; absent 1. (§ "Storage and agents"). |
| `HARTMESH_COMPANY_STORAGE_GIB` | Company capacity, 1–1024 GiB; absent 1. (§ "Storage and agents"). |
| `HARTMESH_TELEGRAM` | Whether this deployment has Telegram bots: `on` or `off`. Absent, `on`. `off` renders `telegram_bots.enabled: false`: no bot is polled, nothing is sent to any chat, the web app shows Telegram as switched off, and every bot link, token and setting is kept, so `on` brings every bot back without a new set-up. Any other value refuses to render: ``render_config: refusing to render: HARTMESH_TELEGRAM must be `on` or `off` ``. Write `off` before the first start of a copy that will run beside its original (§ "A copy of a deployment"). (§ "Telegram bots"). |
| `HARTMESH_TELEGRAM_VOICE` | Which service turns a voice note into text: `auto`, `openai`, `gemini` or `off`. Absent, `auto`. A service is used only when the model list of this deployment already holds one of that provider's models at the provider's own address; `auto` takes OpenAI, else Gemini, else none. With none, a bot answers a voice note with one sentence that says voice notes are not switched on. Change it to `off` when recordings must never leave the deployment, or to one provider when both are listed and one is preferred. Any other value refuses to render: `render_config: refusing to render: HARTMESH_TELEGRAM_VOICE must be one of auto, openai, gemini, off`. (§ "Telegram bots"). |
| `HARTMESH_TELEGRAM_MAX_BOTS` | How many bot links the deployment may hold: a whole number from 1 to 500. Absent, 100. A link in any state counts, including one whose person's access is turned off. Lowering it removes nothing: a deployment over the limit keeps its bots and cannot add another. Raise it only with the Gateway's memory in view (§ "Memory budget"): every bot is one more polling connection in the Gateway process. Any other value refuses to render: `render_config: refusing to render: HARTMESH_TELEGRAM_MAX_BOTS must be a whole number from 1 to 500`. (§ "Telegram bots"). |
| `HARTMESH_TELEGRAM_MAX_BOTS_PER_PERSON` | How many bot links one person may hold: a whole number from 1 to 40. Absent, 10. Telegram itself allows an account 20 bots, 40 with Telegram Premium, counting every bot that person owns anywhere. Lowering it removes nothing. Any other value refuses to render: `render_config: refusing to render: HARTMESH_TELEGRAM_MAX_BOTS_PER_PERSON must be a whole number from 1 to 40`. (§ "Telegram bots"). |
| `HARTMESH_APP_SUBNET` | The `app` bridge's IPAM subnet **and** the Gateway's `AUTH_TRUSTED_PROXIES`, which are the same reference. Absent -- which is what every existing tenant `.env` is -- both take the shipped default, `10.201.26.0/24`. Set it only when that range collides with something the guest must still reach (§ "Network model"). |
| `HARTMESH_PRODUCT_NAME` | What the product is called: the heading on the sign-in and setup pages, the browser tab, the workspace and built-in About panel, the assistant's own name, and DingTalk's message title. Rendered into `ui.product_name` (the template must not carry it); one line of at most 40 characters, surrounding spaces trimmed. Absent -- which is what every existing tenant `.env` is -- `HartMesh`. A name the Gateway would refuse (a control or reordering character, over 40 characters), or one beginning with `$` (the Gateway would read it as an environment variable), refuses to render. It is read at Gateway start: a new name takes a restart. Quote a name containing `#` (`HARTMESH_PRODUCT_NAME="Acme #1"`), or `.env` reads the rest as a comment. |
| `HARTMESH_MODELS_FILE` | The path of the operator's own model file, read by `gateway/render_config.py` at every Gateway start. Version 2 overlays the shared list. An unversioned file replaces it. With neither file the bundle supplies the models. See Operator-managed models. |
| `HARTMESH_PROVIDER_KEYS_SECRET` | The wrapping key for provider keys an administrator sets in the product and for the tokens of Telegram bots people connect, at least 32 characters (`openssl rand -base64 32`). Absent -- which is what every existing tenant `.env` is -- nothing changes and the product refuses to store a key, saying why, and no Telegram bot can be added or polled (§ "Telegram bots"). Best supplied from the environment of the `docker compose` command rather than this file, which shares a disk with the database it protects (§ "Provider keys in the product"). |
| `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS` | Only while rotating that key: the old value, so keys wrapped under it are read and rewrapped under the new one at the next start (§ "Provider keys in the product"). |
| `HARTMESH_SIGN_IN_SERVICE_ID`, `HARTMESH_SIGN_IN_SERVICE_SECRET` | How this installation identifies itself to the provider's sign-in service: each one line of printable ASCII without spaces, the ID without a colon. With both, people can sign in with the apps of the provider that the pack offers (§ "The provider's apps"). Absent, nothing changes. |
| `HARTMESH_PRIVATE_ENDPOINTS` | Private endpoints that an MCP connection or a custom model made in the product may use although they are not public: exact `host:port` pairs separated by commas, for example `mcp.internal.example:8443,10.0.4.7:9000`. No wildcard, and the port is always written. Absent -- which is what every existing tenant `.env` is -- none. An entry that is not a `host:port` pair is ignored and logged; it allows nothing and never stops a start. Read at Gateway start (§ "MCP connections"). |
| `HARTMESH_BATCHES` | `off` (default) or `on`. Enables personal background batches and large jobs in agent conversations. [Limits and pre-disable procedure](#large-jobs-in-conversations). |
| `HARTMESH_AGENT_CONNECTIONS` | Bundles with this switch accept `on` (default) or `off`. It controls all service connection calls by synths. [Operation and rollback](#agent-connection-grants). |
| `SANDBOX_READY_TIMEOUT` | The cold-start readiness budget, `sandbox.ready_timeout` in the rendered `config.yaml`: whole seconds from 60 to 600. Absent -- which is what every existing tenant `.env` is -- the template's 120 applies. Anything else (zero, a negative or fractional number, text, a value outside the range) refuses to render and the Gateway does not start, so no value can turn the deadline off (§ "Sandbox readiness budget"). |
| `SANDBOX_CAPACITY_WAIT_TIMEOUT` | How long an acquisition waits for one of the two sandbox slots when both are in active use and nothing is parked to evict, `sandbox.capacity_wait_timeout` in the rendered `config.yaml`: whole seconds from 0 to 60, where 0 refuses at once. Absent, the template's 5 applies. Anything else refuses to render, so no value makes the wait unbounded (§ "Memory budget"). |
| `SANDBOX_MAX_RUNS_PER_SYNTH_SANDBOX` | Concurrent runs per synth sandbox, rendered as `sandbox.max_runs_per_synth_sandbox`. Omit for 2. Use a positive decimal integer, with no blank value. The derived shell count must fit a signed 32-bit integer. See [Memory budget](#memory-budget). |
| `HARTMESH_SIGN_ON_ADMINS` | Sign-on only. Comma-separated email addresses that become the provider's `admin_emails`, looked up at every sign-in, which gives the role or ends it (§ "The list of administrators"). Absent, a new deployment has **no administrator** (§ "Sign-in"). |
| `HARTMESH_SIGN_ON_SCOPES` | Sign-on only. Extra scopes to request, separated by spaces or commas, appended to the default `openid email profile`; some providers emit a claim only when its scope is asked for. Absent, the default three. |
| `HARTMESH_SIGN_ON_CLIENT_AUTH` | Sign-on only. How the Gateway authenticates at the token endpoint: `client_secret_post` (absent) or `client_secret_basic`. The deployer registers the client to match. |
| `HARTMESH_SIGN_ON_NAME` | Sign-on only. The label on the sign-in button ("Continue with …"), at most 64 printable characters. Absent, `Single sign-on`. |
| `HARTMESH_SIGN_ON_ACCESS_CLAIM` | Sign-on only, with `_ACCESS_VALUES`. The literal name of one claim the token must carry for a sign-in to be admitted (§ "Membership follows the claim"). Absent, admission is as before. |
| `HARTMESH_SIGN_ON_ACCESS_VALUES` | Sign-on only, with `_ACCESS_CLAIM`. Comma-separated values of that claim that admit (commas only: a value may contain a space, and is trimmed). One without the other refuses to render. |
| `HARTMESH_SIGN_ON_ROLES` | Sign-on only, with the two above. `<value>=admin,<value>=user`, comma-separated, one entry per admitting value: the role then follows the claim at every sign-in, and `HARTMESH_SIGN_ON_ADMINS` must be absent. |
| `HARTMESH_SIGN_ON_CLOCK_SKEW` | Sign-on only. How far this VM's clock may disagree with the provider's on an ID token's timestamps, whole seconds 0 to 300. Absent, 60. A guest between NTP polls is routinely a second or two out, and with no tolerance that refuses every sign-in by everyone until it catches up; outside the tolerance the refusal logs the measured skew, so a clock problem reads differently from a bad token. |
| `AUTH_TOKEN_EXPIRY_DAYS` | Both modes. The session lifetime in whole days, 1 to 30 (the product's bound). Absent -- which is what every existing tenant `.env` is -- 7, exactly as before. Anything else refuses to render and the Gateway does not start. |
| `HARTMESH_SANDBOX_RESOLV_CONF` | The Docker host's upstream DNS file, default `/run/systemd/resolve/resolv.conf` on the Debian tenant VM. The Gateway receives a read-only view; open-mode runsc sandboxes bind the validated file at `/etc/resolv.conf`. On hosts without systemd-resolved, select an existing resolver file containing reachable upstream IP addresses. A loopback stub file is refused (§ "DNS under gVisor"). |

These are absent from `.env.example`: the fixed keys are what onboarding
writes for every tenant. Optional keys adapt the profile when its defaults
do not suit the host or tenant. The resolver source must exist even when
allowlist mode is selected; Compose refuses a missing file instead of
creating an empty directory in its place.

The six storage keys reach `gateway/render_config.py` through the Gateway's
`env_file`. Compose also interpolates five of them once, with an empty default,
into `storage-init`, the only other service that reads these tenant keys. The
sixth, `HARTMESH_SYNTHS_PER_USER`, limits what one person may own and concerns
the Gateway alone, so `storage-init` does not receive it.

They reach the stack by different routes, on purpose. Both `HARTMESH_APP_SUBNET`
uses are the same `${HARTMESH_APP_SUBNET:-...}` reference, so an override
cannot move the network without moving the Gateway's trust with it.
`HARTMESH_MODELS_FILE`, `HARTMESH_PRODUCT_NAME`, `SANDBOX_READY_TIMEOUT`,
`SANDBOX_CAPACITY_WAIT_TIMEOUT`, `SANDBOX_MAX_RUNS_PER_SYNTH_SANDBOX`, the sign-in keys and the
`HARTMESH_SIGN_ON_*` options are not interpolated by `compose.yaml` at all:
they reach the Gateway through `env_file` and are read inside the container by
`gateway/render_config.py`, so leaving one unset is simply an unset variable
rather than a hole in the rendered Compose document.
The resolver source and its Gateway environment value share the same
interpolation, so validation reads the file Docker will bind into the sandbox.
`HARTMESH_PROVIDER_KEYS_SECRET`, its `_PREVIOUS` and the two
`HARTMESH_SIGN_IN_SERVICE_*` keys are interpolated by `compose.yaml` with an empty default and reach only the Gateway, so they may
come from the environment of the `docker compose` command itself: the shell's
value wins over the `--env-file` one, and absent from both they are simply
unset.
`HARTMESH_PRIVATE_ENDPOINTS` is interpolated by `compose.yaml` once, with an
empty default, into the Gateway's `DEER_FLOW_PRIVATE_ENDPOINTS`, so an
existing `.env` without it still renders and lists nothing.
The four Telegram keys are not interpolated by `compose.yaml`: they reach the
Gateway through `env_file` and are read by `gateway/render_config.py`.

## Sign-in

Who may enter a tenant is the `.env`'s to say, and it says it one of two ways.
Nothing is assumed: a `.env` that says neither, says both, sets one or two
of the three sign-on keys, or selects local passwords without saying whether
visitors may sign up refuses to render, `gateway/run.sh` exits, and the
Gateway never becomes ready, with the refusal naming every key involved in
its journal. This deliberately breaks the convention of the optional keys
above, where an absent key means "exactly as before". The reason is the
direction of failure on a tenant published on the internet: a forgotten key
that leaves local registration open is noticed by nobody, while a forgotten
key that leaves a tenant nobody can enter is noticed at once.

### Sign-on only (the three sign-on keys)

```
HARTMESH_SIGN_ON_ISSUER=https://login.example.com/realms/tenant
HARTMESH_SIGN_ON_CLIENT_ID=hartmesh
HARTMESH_SIGN_ON_CLIENT_SECRET='…'
```

All three present, the rendered `config.yaml` carries one OIDC provider,
named `sso`, enabled, with local passwords switched off
(`auth.local.enabled: false`, `allow_registration: false`). The identity
provider is the one way in:

- **The callback** the deployer registers at the provider is
  `https://<HARTMESH_PUBLIC_HOST>/api/v1/auth/callback/sso`, computable from
  the public host alone before the VM exists; the frontend address is
  `https://<HARTMESH_PUBLIC_HOST>`. The host is a bare hostname (a value with
  a port or a scheme refuses to render), and the issuer must be an
  `https://` URL: the ID token's `iss` is checked against it exactly.
- **Client authentication** at the token endpoint is `client_secret_post`
  unless `HARTMESH_SIGN_ON_CLIENT_AUTH=client_secret_basic`; register the
  client to match. The authorization-code flow uses PKCE (S256) and a nonce,
  and the ID token is checked for signature, issuer, audience and expiry.
- **Scopes** requested are `openid email profile`, plus whatever
  `HARTMESH_SIGN_ON_SCOPES` adds.
- **Accounts** are created at a person's first sign-in and a verified email
  is required (the product's defaults). An address on
  `HARTMESH_SIGN_ON_ADMINS` is created as `admin`, any other as `user`.
  First-admin initialization is closed in this mode, so a sign-on-only
  deployment gets its first administrator from that list, from the claim or from
  `accounts make-administrator`: **without any of them it has no
  administrator.** What each role may do is unchanged: an administrator holds
  the developer screens and the administrative routes (lockouts, skill
  install, MCP and integration configuration, sharing removal); a `user`
  runs ordinary chats with every tool and the sandbox.
- **The session** lives `AUTH_TOKEN_EXPIRY_DAYS` days (7 unless set).
- **The button** reads "Continue with `HARTMESH_SIGN_ON_NAME`" (default
  `Single sign-on`), and it is the only thing the login page offers: no
  local form, no create-admin page, no register link.

What this mode closes, whatever the admin count and on whatever database the
Gateway starts on -- an empty one, one with accounts but no admin, one that
already holds local accounts, which is what a restore produces:

- `POST /api/v1/auth/initialize`, `/login/local`, `/register` and
  `/change-password` answer `403` (`change-password` `401`) with the code
  `sign_on_required` and create nothing;
- an account without a provider identity is **inert**: no session and no
  personal access token of such an account is honoured, including ones
  minted before the switch (`401`);
- `GET /api/v1/auth/setup-status` is the constant
  `{"needs_setup": false, "registration_enabled": false, "sign_on_only": true}`;
- the `reset_admin` command refuses and says why, before it opens the
  database;
- `DEER_FLOW_AUTH_DISABLED=1` refuses the start, whatever `DEER_FLOW_ENV`
  says;
- the Gateway's internal-caller headers (`X-DeerFlow-Internal-Token`,
  `X-DeerFlow-Owner-User-Id`) are blanked by nginx in every location it
  proxies, in both modes: the published port is nginx, so whatever a client
  sends in them dies there, whether or not `DEER_FLOW_INTERNAL_AUTH_TOKEN`
  is set. Internal services keep working; their one sender is the channel
  manager inside the Gateway process, which never crosses nginx.

**The readiness signal.** `GET /health` on the Gateway carries `"auth_mode":
"sign_on_only"` or `"local"`, and `"registration": "open"` or `"closed"`
(always `closed` in this mode), readable without credentials from inside the
deployment (`gateway:8001` on the `app` network) and also through nginx,
which proxies `/health`; what they name is what the login page shows
anyone anyway. The Gateway's journal has one line at start, `auth mode:
sign_on_only (local passwords off; provider sso (…); registration closed)`,
or in local mode `auth mode: local (local passwords on; registration open)`
or `… registration closed)`. An apply asserts either before it publishes the
tenant.

**Local accounts from before the switch.** A database that already holds
local-password accounts keeps them, inert. Their owners see the provider's
sign-in and nothing else; a session they still hold answers `401
sign_on_required` and the page sends them to sign in. Their address is
still held by the inert row, so signing in through the provider with that
address is refused with `sso_account_exists` until the row is gone -- an
identity-provider account is never linked onto a local one. Clearing them is
the deployer's job, with the Gateway stopped:
`DELETE FROM users WHERE password_hash IS NOT NULL AND oauth_provider IS NULL;`
(their conversations stay in the database under the old account id and are
not reachable by the new one). The first set-up does not open again after
that, also not when local passwords are turned back on: the deployment
remembers that it had an administrator. Make sure first that somebody signs in
through the provider as an administrator. A tenant deployed in this mode starts with no
local accounts and needs none.

**An account never crosses issuers.** Each provider-created account records
the issuer that created it (`users.oauth_issuer`, migration
`0027_account_access`), and a sign-in whose subject matches but whose
issuer does not is refused with `sso_not_allowed` -- so pointing
`HARTMESH_SIGN_ON_ISSUER` at another provider cannot hand an account to
whoever holds the same subject there. Accounts created before this column
existed carry no issuer; the first start on this release pins every such
row under `sso` to the issuer configured at that moment (the last moment it
is known for certain), and one a bare deployment misses adopts the
configured issuer at its next sign-in.
When the issuer's address legitimately changes (the same provider at a new
URL, the same subjects), re-point the recorded issuer with the Gateway
stopped, then change the key and start:
`UPDATE users SET oauth_issuer = '<new issuer>' WHERE oauth_provider = 'sso' AND oauth_issuer = '<old issuer>';`

**The address follows the sign-in.** A person's subject at the provider is
who they are; their address is something the provider says about them. At
every sign-in of an account that already exists, the account takes the
address the token carries, so a company that corrects someone's address at
the provider does not have to correct it here too. Five things leave the
stored address alone, and each of them still signs the person in: a token
carrying no address; an unverified one where the deployment requires
verification; one from a domain `allowed_email_domains` does not allow (the
same rule, and the same list, that governs account creation -- an address a
new person may not have is not one an existing person may acquire); one no
account record can hold (the paragraph below); and one another account
already holds.

That last is the deployer's to resolve, and what to do depends on the
holder, which the journal names -- subject, provider and issuer, or "a local
password account". `release-email` applies only to a **turned-off provider
account**: it refuses a local-password account, and it refuses one that is
still on, because while a person can sign in their address is theirs. A
leftover local-password account is cleared the way this guide's sign-on-only
section already describes; an address held by someone who still works there
is a duplicate to fix at the provider, not here.

**The list of administrators.** Where no role mapping is configured, every
sign-in looks up `HARTMESH_SIGN_ON_ADMINS`, with the address the account has
after it. Where the stored address is left alone, also because another account
took the new one during the sign-in, the stored one is looked up.

- A new entry gives the role, and a removed one ends it, both when that person
  signs in again. A role given on the page **People** or with
  `accounts make-administrator` outlasts a removed entry. Use `limit-role` where
  you can't wait for the sign-in.
- With no entry at all, sign-ins leave every role alone, and administrators can
  end the ones that an earlier list gave. The first new entry puts the list back
  into effect.
- A sign-in never demotes the last administrator who can sign in. The Gateway
  logs a warning instead.
- **Check the list before you upgrade.** Earlier releases read it for a new
  account or a changed address only, so an old list may lack people who are
  administrators today. The upgrade changes no role, but their next sign-in
  would. Add them, or remove every entry.

That a changed address can promote or demote is why the domain rule above is not
optional: without it, acquiring an address on the administrators' list would
be a promotion the domain list exists to prevent.

**An address another account holds.** A sign-in whose subject has
no account yet, carrying an address that one does, is refused -- an identity
is never given an existing account. What the person is told depends on which
account holds it. A local-password account of their own is theirs to sign in
with: `sso_account_exists`, as before. A **provider account of another
subject** is not, and telling them to use a password would be false, so that
answers `sso_email_taken` with "That email address belongs to another
person's account here. Ask your administrator to release it." The two are
deliberately unlike each other read aloud, because their remedies are
opposite: one is a stale account to clear, the other is a live account of
someone else's, and clearing that would delete a person. The journal names
the holder's subject, provider and issuer -- the provider too, since two
configured providers may point at one issuer. The deployer's remedy is
`release-email` on the account holding it, once it is turned off.

**An address no account can hold.** The address the provider asserts becomes
the account's address, and an account record holds only an address that
parses as one: a special-use domain (`.invalid`, `.test`, `.local`,
`.localhost`, `.arpa`) is refused, so is a domain with no dot at all --
`pat@companyad`, which an on-prem directory readily emits -- and so is any
malformed address. No mail is sent and no name is looked up, so an address
at a plausible domain is held whether or not anyone reads it. Such a sign-in
is refused with `sso_email_unusable` -- its own code, because nothing exists
for it to collide with: no account is created, and the person sees "Your
organization's sign-in did not provide a usable email address. Ask your
administrator to correct it." The journal carries the issuer and the
subject, and the line beside it names the address, which is what you
correct: it is a provider-side fix (correct the address on the identity, or
have the provider assert a real one), never a row to clear from the
database.

**A sign-in mode must be chosen.** A tenant whose `.env` carries neither
side **stops at start**: put `HARTMESH_LOCAL_PASSWORDS=allowed` (with
`HARTMESH_LOCAL_REGISTRATION`; § "Local passwords") or the three sign-on
keys into `.env` first. To check the render before a restart, run the
bundle's renderer against the edited keys passed explicitly -- `docker compose exec` sees the running container's
environment from its creation, not the edited file, so without `-e` it
reports exactly the refusal the check is meant to rule out (the same caveat
as § "Operator-managed models"):

```bash
docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env \
  exec --user 1000 -e HARTMESH_LOCAL_PASSWORDS=allowed -e HARTMESH_LOCAL_REGISTRATION=closed gateway \
  sh -c 'cd /app/backend && PYTHONPATH=. uv run --no-sync python /opt/hartmesh/gateway/render_config.py --template /opt/hartmesh/config.yaml --catalog /opt/hartmesh/providers --check'
```

(or `-e HARTMESH_SIGN_ON_ISSUER=… -e HARTMESH_SIGN_ON_CLIENT_ID=… -e
HARTMESH_SIGN_ON_CLIENT_SECRET=…` for sign-on) reports
`sign-in=sign_on_only (provider sso, callback …)` or `sign-in=local
(registration closed)`, or the refusal. A tenant started without the key shows the refusal in the
Gateway's journal (`render_config: refusing to render: no sign-in mode is
selected …`), the container exits and restarts until the key is added and
`up -d` is run again. A sign-on option (`HARTMESH_SIGN_ON_ADMINS`, `_SCOPES`,
`_CLIENT_AUTH`, `_NAME`, `_ACCESS_CLAIM`, `_ACCESS_VALUES`, `_ROLES`) set
beside `HARTMESH_LOCAL_PASSWORDS=allowed` also refuses rather than being
ignored. `.env.example` shows sign-on-only mode.

### Membership follows the claim (optional)

A consumer that shares one identity provider across many tenants keeps the
membership there: for each deployment the provider knows who belongs and
whether each person administers it, and says so as one claim at sign-in.
Three optional keys make the tenant read that claim; without them
sign-on-only mode behaves exactly as above, which is right for a consumer
with one company per issuer.

```
HARTMESH_SIGN_ON_ACCESS_CLAIM=urn:zitadel:iam:org:project:roles
HARTMESH_SIGN_ON_ACCESS_VALUES=admin,member
HARTMESH_SIGN_ON_ROLES=admin=admin,member=user
```

- **Admission.** With the claim and its values set, a sign-in is admitted
  only when the token carries one of the values under that claim -- checked
  at **every** sign-in, before an account is created and before an existing
  one is returned. The name is taken literally (colons and dots are
  characters of the name, not a path). The claim is read from the ID token,
  and from userinfo only when the ID token does not carry the name at all.
  It may be a list of strings, a single string, or an object whose keys are
  the values (`{"admin": {…}, "member": {…}}`). A claim that is missing,
  empty or of another type refuses; nothing falls back to an email-domain
  filter. The person sees "This account has no access to {product}. Press the
  button again and choose your work account. If you did, ask an administrator
  at your company." (`sso_wrong_account`), which does not name the claim; the
  next press of the sign-in button asks the provider to let them choose an
  account (`prompt=select_account`). A first sign-in with an address from a
  domain that `allowed_email_domains` does not allow is answered the same way.
  The Gateway's journal carries the issuer and subject, never a token.
- **Role.** With `HARTMESH_SIGN_ON_ROLES` set, each admitting value carries
  `admin` or `user`, and the role is re-read and written to the account at
  every sign-in, in both directions; `admin` wins when a token carries
  several. One exception: the last administrator who can sign in keeps the
  role when the claim no longer says `admin`, until somebody else has it and
  they sign in again. To take it all the same, run `limit-role --role user
  --allow-no-administrator` for them (below). Every request reads the account's role afresh, so once the
  demotion is written no open session of that account is an administrator
  any more, in any browser. The mapping covers every admitting value exactly
  (a value without a role, or a role for a value that does not admit,
  refuses to render), it needs the admission claim, and it replaces
  `HARTMESH_SIGN_ON_ADMINS`: setting both refuses to render. Without the
  mapping, roles come from the administrators' list and from what administrators
  decide in the product. With it, only the provider can change a
  role: the page **People** and `accounts make-administrator` refuse to.
- **A half-set pair** -- the claim without values, values without the claim,
  or the mapping without the claim -- refuses to render and names the keys.
  Values and role entries are separated by commas only (a value may contain
  a space); positions in a refusal count from 0.
- **Readiness.** The renderer's summary line carries `admission by claim` and
  `roles from claim` when the keys are set (`sign-in=sign_on_only (provider
  sso, callback …, admission by claim, roles from claim)`).

**The deployer can turn one account off, end its sessions, limit its role,
or release its address.** An operator
command, run inside the deployment like `reset_admin` and never a network
route. Besides the administrators' own page **People**, which takes a browser
session and never a token (§ "Accounts: the page People and the commands"),
nothing reachable over HTTP turns an account off or on or ends another
account's sessions. Accounts are addressed by
the provider's **issuer and subject**, which exist before an account does;
`--email` is a convenience that must resolve to exactly one provider
account. Every form prints one JSON document on stdout and exits non-zero
on failure (the document then carries `error`), and every form is
idempotent.

```bash
docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env \
  exec --user 1000 gateway \
  sh -c 'cd /app/backend && PYTHONPATH=. uv run --no-sync python -m app.gateway.auth.accounts list'
# … disable       --issuer https://login.example.com --subject 3141592
# … enable        --issuer https://login.example.com --subject 3141592
# … end-sessions  --issuer https://login.example.com --subject 3141592 [--end-running-work]
# … release-email --issuer https://login.example.com --subject 3141592
# … limit-role    --issuer https://login.example.com --subject 3141592 [--end-running-work]
# … lift-role-limit --issuer https://login.example.com --subject 3141592
# … disable       --email pat@example.com
# … disable       --issuer https://login.example.com --subjects 3141592 2718281 1414213
```

- `disable` records the refusal (`disabled_identities`, keyed by issuer and
  subject, migration `0027_account_access`), and ends the sessions and
  revokes the personal access tokens of **every account the identity
  covers**, so `enable` revives none of them. From that row every path that acts for
  the account derives its refusal at the next request: the session cookie
  and personal access tokens (`401`), the browser WebSocket, the LangGraph
  auth hook, an internal caller acting for that owner (an IM channel bound
  to it), and every process-internal launch for the owner -- a due
  scheduled task, a channel message, an MCP task notification -- which the
  scheduler records as a failed occurrence naming the refusal, so no run
  starts. A sign-in is refused even when the claim admits, with "Your
  access to this workspace has been turned off. Ask your administrator."
  (`sso_access_off`) and a journal line naming issuer and subject. **What
  was already open ends within seconds**, by the running Gateway: answers being
  streamed, a browser WebSocket (closed with `4401`), a prepared export, and
  the tool sessions and browsers kept for the person. Only a file whose download
  has already begun still completes. It also
  **ends the running work of every account the refusal covers** (a subject
  with an account under each configured provider is refused on both, and both
  have their runs ended).
  **The Gateway goes on with whatever is left.** What still has to end is one
  row for the account (`account_work`, migration `0085_account_work`), written
  with the refusal. The command does the work itself while it runs; if it ends early, is
  killed, or its wait runs out, a running Gateway takes over within 30 seconds, also
  after a restart, and ends what the command can't reach: long tool tasks and
  the person's sandboxes. `work` in the output is what was still open:
  `null` when nothing is, otherwise `state` (`stopping`, or `unconfirmed` once
  two minutes have passed), `can_retry` and `repeated`. A re-run is the same act
  with a new limit. Two things can't be hurried (`can_retry` is false): a part
  of a large job whose worker does not answer has ended after 61 minutes
  at the latest, and a sandbox the provider can't stop for one person, as a
  remote one, stays `unconfirmed` until the account is on again: its idle time
  (`sandbox.idle_timeout`) begins anew when a Gateway restarts, so nobody can
  say when it has ended. The containers of the person's private synths are
  stopped and counted too, with what a reply left running in them.
  **Nothing new begins after the refusal**, not even for a request that was let
  in just before it: a run, a large job and a schedule are refused (`401`) where
  they are stored. A long tool task that has already begun on another server is
  kept and asked to end.
  Each run is cancelled the way the person's own
  cancel would be, the Gateway that owns it applies that, and the command
  waits for each run to reach a terminal status before it answers. What is
  *guaranteed* is that the run is cancelled, its stream ends, and no new run
  starts. Cancelling a run also **attempts** to kill the sandbox command it
  has in flight, along with the children and detached processes that command
  started; that reach depends on the sandbox provider, is best-effort on the
  remote one, and a provider that cannot reach its commands leaves them to
  their own timeout. After the wait the command looks once more for a run
  admitted meanwhile. The output says what was done (`sessions_ended`,
  `tokens_revoked` -- across every covered account -- `schedules_held` --
  the addressed account's active schedules when the command ran, which it
  now holds (below), so 0 on a re-run while `held.schedules` still names
  them; `surfaces.internal_launches.count` counts those of every covered
  account -- plus
  `runs_found`, `runs_cancelled`, `runs_finished_first` and
  `runs_unconfirmed`), and when each surface stopped (below).
- Exit statuses: **0** done; **1** the command refused and changed nothing
  (with `--subjects`, some identity was refused or failed: see *Many people
  in one call*; the document carries `error`; an `error` from an unexpected failure, such
  as a database fault, may leave the command part-done, and re-running it is
  safe); **2** it did what was asked but a run named
  in `runs_unconfirmed` had not reached a terminal status when the wait ran
  out, or a surface named in `surfaces_unconfirmed` was not confirmed
  (something it tried to hold or end is still there, counted under
  `not_ended`). For `enable --restore-held`, 2 means something it held
  could not be turned back on (named under `stayed_off` as
  `restore_failed`, its surface under `surfaces_unconfirmed`). **2 is not
  "nothing happened"** -- the refusal is recorded, the
  sessions are ended and the tokens are revoked either way, and nothing new
  starts. A run can be unconfirmed because it is still unwinding or because
  the Gateway is not answering, and the command cannot tell those apart from
  the database, so it does not guess. A running Gateway goes on by itself; re-run
  the command to see whether the run has
  since stopped, and only investigate the Gateway if it stays unconfirmed.
  `--wait-seconds` moves the bound (default 120). Ids under
  `runs_finished_first` are runs that completed on their own before the
  cancellation reached them -- they stopped, but their results were
  delivered.
- `disable` for a subject that **has no account yet** records the refusal
  anyway and says so (`"account": null`); a person removed before their
  first sign-in cannot create an account later. The row survives a restart
  and comes back with a restored database.
- `enable` withdraws the refusal. Sessions ended and tokens revoked by
  `disable` stay ended and revoked; the person signs in again.
- **Rejoining revives nothing.** `disable` **holds** every covered account's
  active schedules (paused) and connected channel bindings (a held binding
  starts nothing: while the person is off, a message through it gets the
  same "access turned off" answer, and the web app shows it as not
  connected. A held binding that is a Telegram bot of the person's own also
  stops listening: within 30 seconds the bot tells its chat once that access
  is off, and nothing sent afterwards is fetched (§ "Telegram bots")), and
  names them under `held` (`schedules`, `channel_bindings`:
  ids). It forgets the connect codes the person had not used yet
  (`channel_bindings.connect_codes_ended`), so none can bind a chat account
  or turn a held binding back on. The initial refusal ends existing sessions
  in the same transaction. If `disable` is interrupted, the Gateway finishes
  what is running; run the command again to revoke the tokens and to see the result. Both forms of `enable` discard any remaining personal connection
  codes and receipts before lifting the refusal. Use a fresh code to link
  another account. What is held is recorded for the identity (migrations
  `0027_account_access` and `0083_held_while_off`) in the same transaction
  that turns it off, so a command interrupted at any point has lost nothing;
  `list` shows every record still held, under `holds`. Once the runs are over
  the command looks again and holds what a request it had let in still made;
  if that look fails, the two surfaces are unconfirmed and a re-run repeats it.
  The person's own connections (their mail account, say) that they had
  switched on for synths are switched off and recorded the same way.
  It also **ends the work waiting to run** for the person, so none of it
  runs once they are back: every queued scheduled occurrence, manual
  triggers included. A launch that reads the refusal ends the same way instead of
  being retried, and one that got in before it is a run `disable` cancels;
  either way a schedule's pause survives the launch, the cancellation of its
  run and the scheduler's own bookkeeping. After a plain `enable` the held schedules and
  bindings **stay off until their owner turns them on** -- resuming the
  schedule, or connecting the channel again -- and the record is discarded
  (the document lists it under `held`), so no later restore can revive it.
  **`enable --restore-held`** is for lifting a suspension of everyone: it
  turns back on exactly what the matching `disable` held and nothing the
  person had paused themselves, each schedule at its next occurrence from
  now (never the ones it missed), and reports `restored` and, under
  `stayed_off`, what it left: a `once` schedule whose time passed during
  the hold stays paused (`time_passed`), one the person changed or removed
  since is left as it is (`changed_since`, `gone`), and one that could not
  be turned back on (`restore_failed`) stays in the record, its surface
  named under `surfaces_unconfirmed` with exit **2**; a running Gateway tries it
  again every 15 seconds, as it finishes a restore that was interrupted, and so does a re-run.
  Turning a schedule on or off, once the person is back, takes it out
  of the record, so a restore that comes later never undoes it; changing its
  title or text does not. One whose account was turned off again meanwhile
  (`turned_off_again`) stays off and in the record, for the next restore.
  One whose account was deleted (`account_deleted`) stays off for good and leaves the record.
  `synth_connections.returned` counts the person's own connections switched
  on again for synths: only the very same connection, and only where the
  person may still use the synth. A plain `enable` discards that record too. A restore that finds no record says so in its `note`: the
  `disable` held nothing, or a plain `enable` discarded it. Sessions and tokens never come back,
  with or without the flag. A plain `enable` followed by another `disable`
  and a restore turns on only what that second `disable` held.
- **Telegram bots after an upgrade.** Before migration `0083_held_while_off` a
  Gateway could stop a person's bot a moment before `disable` recorded it, and
  nothing brought that bot back. For accounts that are off, the Gateway finds
  such bots when it starts and records them, so `enable --restore-held` turns
  them on. For accounts that were turned on before the upgrade it can't: a
  lost bot looks the same as one left off on purpose. Ask anybody whose
  account was off before the upgrade to look at their bots, and to connect
  again any that is still off.
- `end-sessions` signs one account out everywhere without turning it off and
  without touching its tokens: every open session is refused at its next
  request and the next sign-in re-reads the claim. Answers being streamed to
  such a session and its browser WebSocket end within seconds. A run already executing
  keeps going, because demoting someone is not removing them and their work
  is still theirs; `--end-running-work` cancels it too, reporting the same
  run counts `disable` does. Until the person signs in again, their stored
  role is still the one the last sign-in read; `limit-role` is the form that
  changes it at once and keeps it changed.
- `limit-role` holds a person below administrator (`--role user`, the
  default and today the only limit) until the deployer lifts it, **whatever
  the provider's claim says** -- including a provider restored from a backup
  taken before the demotion, whose claim says `admin` again. The limit is
  one row in `role_limits` (migration `0027_account_access`), keyed by issuer
  and subject, so it holds for a subject with no account yet and for every
  account the identity has here. Every read of an account takes its role
  from it, so at once: the stored role reads `user`; a session's next
  request, and what it may see of other people's runs, is a `user`'s; a run
  a personal access token starts carries `user`; a scheduled or channel
  launch runs as `user`; and a sign-in whose claim says `admin` stores
  `user`, applied in the same write that stores the role. The limit, its
  lift and every sign-in of that identity take turns (on PostgreSQL, one
  transaction lock per identity), so a sign-in that read `admin` just before
  the limit cannot store it after. It ends the sessions of every covered
  account the way `end-sessions` does, in the transaction that records the
  limit, so a command interrupted after that commit leaves none open, and
  leaves tokens working at the limited role. A run already executing keeps
  the role it started with, and is left alone unless `--end-running-work` is
  given, which cancels only the runs admitted with a role above the limit (or
  with none recorded): work the person starts afterwards runs as `user` and
  is theirs to finish. It looks once more when the wait is over, for a run
  that a request authenticated just before the limit committed inserted
  meanwhile; a later pass finds anything slower. That
  run's role matters only where something reads it -- `authorization.enabled`,
  or `guardrails` with a provider -- and this profile sets neither, so here
  it can do nothing a `user` could not; the document's `running_work` entry
  names what reads it (`role_read_by`, empty here). **Re-applying it on every
  pass is safe, with or without `--end-running-work`**: with nothing to lower
  it changes nothing (`"changed": false`) and signs nobody out, and the flag
  finds nothing above the limit to cancel. `lift-role-limit` withdraws the
  limit and changes nothing else: the stored role stays where the limit held
  it until a sign-in reads the role again from the claim or from `admin_emails`,
  or until somebody makes the person an administrator again. What an administrator
  decided before the limit does not come back. Personal access tokens never
  reach an administrator route, whether or not a limit holds. Restoring a
  database backup taken before a limit was set drops that limit with it;
  re-apply your record afterwards, as after any restore.
- **The last administrator stays.** `disable`, `limit-role` and
  `release-seat` refuse to leave the installation without an administrator
  who is turned on, past their set-up and able to sign in the way this
  deployment is configured: `"error": "last_administrator"`, a `note`, exit
  **1**, nothing changed. With `--subjects` only the entry that would take the
  last one is refused. While nobody is left who can administer, `limit-role`
  and `release-seat` also refuse for a turned-off administrator, whom you
  could still turn on again. Make someone else an administrator first
  (`make-administrator`, or on the page **People**), or pass
  `--allow-no-administrator` to do it all the same. Two commands at the same
  moment cannot take one administrator each. A sign-in whose claim no longer
  says `admin` does not take the role from the last administrator either: it
  is logged as a warning, and the first sign-in after somebody else has the
  role lowers it. While none of them is past their set-up, the last one who
  still has to finish it stays too. A Gateway of an earlier release that runs
  beside a new one on PostgreSQL knows nothing of this: it can turn off or
  lower the last administrator. Stop it first; if it happened, `enable` or
  `lift-role-limit` brings one back, and where roles follow the claim, a
  sign-in whose claim says `admin`.
- The `disable` and role-limit documents say **when each surface
  stopped**: `started_at` (UTC), `elapsed_ms` for the whole command, and
  under `surfaces` one entry per surface with its `action`, its `count`,
  `stopped_after_ms` on a monotonic clock from the command's start and
  `stopped_at`, that offset added to `started_at`; the role-limit documents
  add `changed` (whether this run changed anything). For `disable` the
  surfaces are `sign_in` and `internal_launches` (`refused_at_next_use`:
  covered accounts, active schedules), `sessions` (`ended`: covered
  accounts), `personal_access_tokens` (`revoked`), `running_work` (`ended`;
  `confirmed_by: run_status`, reported when the run rows went terminal),
  what it holds and the work it ends that was waiting to run (the bullet
  above): `schedules` and `channel_bindings` (`held`, counting the
  identity's whole hold record) and `scheduled_occurrences` (`ended`,
  counting what this command ended), each reported when the command's writes
  were done and looked at again once the runs are over, and
  `channel_ingress` (the person's live channel bindings when the refusal
  committed; `refused_at_next_use`: a message from them through a Telegram
  bot of their own is answered once with the words the web app gives the
  same refusal; through any other channel it is refused before any thread is
  created, with that channel's own connect or error sentence). Each held or ended surface carries `not_ended`: for a held
  surface, what could not be held; for the waiting work, what a Gateway
  still had in hand at the last look (a launch in flight), which its own
  path ends once it reads the refusal. Any `not_ended`, or a queue that
  could not be read, leaves the surface unconfirmed, and a re-run looks
  again.
  **What the document does not name was not examined.** This command does
  not look at what a Gateway process keeps for a person between requests (a
  parked sandbox, a pooled MCP server session, a headless browser, a queued
  memory update, an account export being prepared), at a background MCP
  task, at a subagent batch, or at a channel message waiting to be
  processed, and none of them appears under `surfaces`. The Gateway stops a
  parked sandbox where its provider can (`work`, above); a background MCP
  task the person started keeps running at its remote server until it
  finishes or is cancelled there.
  For an identity with no account every surface is named with a count of 0. A surface refused or limited at its next use, and
  a role limit's `sessions`, which end in the limit's own transaction,
  report the commit. A surface the
  command could not confirm (`running_work`, when a cancelled run did not
  stop within `--wait-seconds`, or a held or ended surface as above) is named
  under `surfaces_unconfirmed` and the exit status is **2**. For `limit-role` the surfaces and their counts
  are: `stored_role` (stored roles lowered; 0 when every covered account
  already sat at or below the limit), `sign_in` (covered accounts),
  `sessions` (covered accounts whose sessions were ended, or would have
  been), `personal_access_tokens` (live tokens), `internal_launches`
  (active schedules) and `running_work` (runs admitted above the limit,
  `role_above` naming the limit; `confirmed_by: run_status` when ended, since
  the stop time is read from the run rows reaching a terminal status). The
  actions so far are `lowered`, `ended`, `limited_at_next_use`,
  `already_limited`, `left_alone`, `refused_at_next_use`, `revoked`,
  `held`, `not_reached` and, for
  `lift-role-limit`'s one surface `role_limit`, `lifted`; a later form may add surfaces and actions, so a
  script should treat an unknown one as information, not failure.
- **Many people in one call.** `disable`, `enable`, `limit-role` and
  `lift-role-limit` take `--subjects` in place of `--subject`: several
  subjects at the one `--issuer`, each its own word (`--subjects A B C`, or
  `--subjects=A --subjects=B` -- the `=` form passes a subject that begins
  with a dash). Every other flag applies to all of them. Each step is taken
  for every identity before the next: every refusal or limit commits, and
  every run is asked to stop, before the command waits, and then it waits
  **once** for them all, so twenty people cost one wait, not twenty. The
  document carries `identities`, one entry per identity in the order given
  (a subject named twice is one), each the document the one-subject form
  prints. An identity the command refused or could not finish has `verdict`
  `refused` or `failed`, an `error` and `returncode` 1, and **does not stop
  the others**. `refused` -- a subject that names two accounts, the last
  administrator in local mode -- comes back the same on every call until
  that changes (address the account by `--email`, or fix it at the
  provider). `failed` -- a database fault -- may be part-done; re-run it. A
  fault in a step every identity shares, such as the wait, fails each
  identity it left unfinished, every one still with its entry. Those
  entries carry no `surfaces` or run counts, so read `verdict` first.
  `totals` counts the `identities` and their `verdicts`, names the
  `subjects_refused`, `subjects_failed` and `subjects_unconfirmed`, and sums
  the runs (`runs_found`, `runs_cancelled`, and the ids under
  `runs_finished_first` and `runs_unconfirmed`), with every surface some
  identity left unconfirmed (`surfaces_unconfirmed`) or not reached
  (`surfaces_not_reached`). One person's run that does not stop leaves that
  person unconfirmed, not the others. The exit status is the worst: **1** if
  some identity was refused or failed -- which here means *some*, not that
  nothing changed; the others were done -- else **2** if any was
  unconfirmed, else **0**. A re-run is safe, as always, and re-checks
  everyone. A document without `identities` means nothing was done: the
  call was refused as a whole (more than 100 subjects, a malformed command
  line, a lookup that failed before anything changed), or the release has no
  `--subjects` (see the upgrade note). **Limits:** at most 100 subjects a
  call (more is refused before anything changes; split them). Each subject
  is its own argv word, so the command line is the subjects' own length plus
  one byte each -- a hundred 255-byte subjects are 26 KB, inside Linux's
  128 KB per word and 2 MB in all; a runner's own limit may be lower. The
  `sh -c '…'` form above splices the words into a shell script, where a
  subject with a quote, a space or a `$` breaks or is interpreted; to keep
  each one a word, pass them after the script:
  `sh -c 'cd /app/backend && PYTHONPATH=. exec uv run --no-sync python -m app.gateway.auth.accounts "$@"' accounts disable --issuer … --subjects …`.
  The document is one line of about 5 KB an identity for `disable` and 1-2
  KB for the others (a hundred people's `disable` printed 500 KB), so size
  a batch to the runner's output limit too. The waits end `--wait-seconds`
  after the command starts, and the work done for each identity in turn
  comes on top: on SQLite on a development machine, under 100 ms an identity
  for `disable` and under 60 ms for the other three (a hundred people's
  `disable`, each with a token, a schedule and a chat binding, took 5 to 10
  s plus the wait); PostgreSQL was not measured. Size the runner's timeout
  at `--wait-seconds`, plus 0.25 s an identity, plus what a one-subject call
  with `--wait-seconds 0` takes through the runner; and give a large batch a
  longer wait, since the work before the wait comes out of it.
- A malformed command line -- an unknown flag, a missing value -- is refused
  like any other refusal: one document with `error`, exit **1**.
- **What `disable` reaches, and what it does not.** It reaches what the
  document names under `surfaces`, and nothing else: sign-in, sessions,
  personal access tokens, launches the process makes for the person, their
  running runs, their schedules and channel bindings, and their queued
  scheduled occurrences. It does not close a connection that is already
  open, and it does not look at a parked sandbox, a pooled MCP session, a
  headless browser, a queued memory update, a background MCP task, a
  subagent batch or a channel message waiting to be processed. A surface the
  document does not name is not covered, not confirmed.
- `release-email` gives up the address of an account that is **turned off**,
  so a person may hold it again. `users.email` is unique, so one address
  belongs to one account for good -- right while the account is someone's,
  wrong once it is nobody's. Two ordinary acts at the provider send a *new*
  subject carrying an address an old account still holds, and until this
  existed every sign-in of theirs was refused with no deployer command that
  could change it: **deleting a person and inviting them again** (the provider's own
  remedy for an invitation that reached the wrong person), and **giving a
  departed person's address to someone new**. The command refuses an account
  that is still on -- while a person can sign in, their address is theirs --
  so `disable` first. The account keeps its subject, its issuer, its role,
  its turned-off state and everything it holds; only the address changes, to
  one at `released.example`, a domain reserved by RFC 2606 that can never be
  registered and to which nothing can ever be delivered. What it held is
  recorded (`users.email_released_from`, migration
  `0027_account_access`), so `list` still says which address it was.
  **The returning person gets a new, empty account.** They sign in under a
  new subject at the provider, so the product gives them a new account;
  every thread, file and share stays on the old one, which is still there
  and still turned off. This frees an address, it does not hand work over.
  **There is no undo**: once a sign-in takes the address, it is that
  account's. An account that later holds a real address again -- turned back
  on, signing in with an address nobody holds -- is no longer released, and
  can be released again if the deployer turns it off again.
- Every form is addressed by issuer and subject, or by `--email`. One
  subject at one issuer is normally one account; the uniqueness the schema
  enforces is (provider, subject), so a deployment with **two providers
  configured at the same issuer** can have two accounts for one subject.
  The role-limit verbs act on both, since a limit is the person's. Every
  other form then refuses the pair, names both accounts and their provider,
  and asks for `--email` -- rather than acting on whichever it found first,
  which would release or sign out the wrong person. In that deployment the
  refusal `disable` records is still keyed by issuer and subject, because it
  is the *person at the provider* who is turned off: it covers both of their
  accounts. Ending sessions, revoking tokens and releasing an address act on
  the one account addressed, and the `disable` document lists the others the
  refusal reached under `identity_also_covers`.
- `list` shows every account -- issuer, subject, email, role, whether it is
  off and since when, whether its address was released and which one it held,
  and its last sign-in (`users.last_sign_in_at`, stamped before a session is
  given; `null` on an account from before the upgrade that began recording
  them means unknown. When the database can't be written, a person who has
  signed in before gets in after about a second all the same, and the Gateway
  log says `The time of a sign-in ... was not noted`; somebody's first sign-in
  is refused then and can be tried again), and its `role_limit` -- plus every identity
  turned off before it had an account (`disabled_without_account`) and
  every role limit held for one (`role_limits_without_account`), for the
  deployer to compare with the provider's list.
- The account's content stays where it is, owned by the account; nothing is
  exported, reassigned or deleted.

Sample output of `disable` on an account with two tokens and one schedule,
with no run in flight:

```json
{"account": {"disabled": true, "disabled_at": "2026-10-01T23:58:06.920848+00:00", "email": "pat@example.com", "id": "…", "issuer": "https://login.example.com/realms/tenant", "last_sign_in_at": "2026-10-01T23:58:06.848332+00:00", "provider": "sso", "released": false, "released_from": null, "role": "user", "role_limit": null, "subject": "sub-pat"}, "command": "disable", "elapsed_ms": 74, "held": {"channel_bindings": [], "schedules": ["…"]}, "identity": {"issuer": "https://login.example.com/realms/tenant", "subject": "sub-pat"}, "note": "sessions are refused at their next request; every run this identity had executing was cancelled and its stream ended with it; no new run starts", "returncode": 0, "runs_cancelled": 0, "runs_finished_first": [], "runs_found": 0, "runs_unconfirmed": [], "schedules_held": 1, "sessions_ended": true, "started_at": "2026-10-01T23:58:06.913819+00:00", "surfaces": {"channel_bindings": {"action": "held", "connect_codes_ended": 0, "count": 0, "not_ended": 0, "stopped_after_ms": 59, "stopped_at": "2026-10-01T23:58:06.972819+00:00", "telegram_bots": 0}, "channel_ingress": {"action": "refused_at_next_use", "count": 0, "stopped_after_ms": 8, "stopped_at": "2026-10-01T23:58:06.921819+00:00"}, "internal_launches": {"action": "refused_at_next_use", "count": 1, "stopped_after_ms": 8, "stopped_at": "2026-10-01T23:58:06.921819+00:00"}, "personal_access_tokens": {"action": "revoked", "count": 2, "stopped_after_ms": 8, "stopped_at": "2026-10-01T23:58:06.921819+00:00"}, "running_work": {"action": "ended", "confirmed_by": "run_status", "count": 0, "stopped_after_ms": 63, "stopped_at": "2026-10-01T23:58:06.976819+00:00"}, "scheduled_occurrences": {"action": "ended", "count": 0, "not_ended": 0, "stopped_after_ms": 59, "stopped_at": "2026-10-01T23:58:06.972819+00:00"}, "schedules": {"action": "held", "count": 1, "not_ended": 0, "stopped_after_ms": 59, "stopped_at": "2026-10-01T23:58:06.972819+00:00"}, "sessions": {"action": "ended", "count": 1, "stopped_after_ms": 8, "stopped_at": "2026-10-01T23:58:06.921819+00:00"}, "sign_in": {"action": "refused_at_next_use", "count": 1, "stopped_after_ms": 8, "stopped_at": "2026-10-01T23:58:06.921819+00:00"}}, "surfaces_not_reached": [], "surfaces_unconfirmed": [], "tokens_revoked": 2, "verdict": "disabled"}
```

and of `release-email` on that account, then of running it a second time:

```json
{"account": {"disabled": true, "disabled_at": "2026-09-21T10:00:00+00:00", "email": "released-0b5f…@released.example", "id": "0b5f…", "issuer": "https://login.example.com", "last_sign_in_at": "2026-09-21T09:12:00+00:00", "provider": "sso", "released": true, "released_from": "pat@example.com", "role": "user", "role_limit": null, "subject": "3141592"}, "command": "release-email", "identity": {"issuer": "https://login.example.com", "subject": "3141592"}, "note": "…", "released": "pat@example.com", "verdict": "released"}
{"account": {"…": "…"}, "command": "release-email", "identity": {"issuer": "https://login.example.com", "subject": "3141592"}, "note": "…", "released": "pat@example.com", "verdict": "already_released"}
```

and of `limit-role` on an administrator with a token, a recurring schedule
and a run in flight:

```json
{"accounts": [{"disabled": false, "disabled_at": null, "email": "pat@example.com", "id": "…", "issuer": "https://login.example.com", "last_sign_in_at": "2026-09-26T09:12:00+00:00", "provider": "sso", "released": false, "released_from": null, "role": "user", "role_limit": "user", "subject": "3141592"}], "changed": true, "command": "limit-role", "elapsed_ms": 64, "identity": {"issuer": "https://login.example.com", "subject": "3141592"}, "note": "…", "returncode": 0, "role": "user", "runs_cancelled": 0, "runs_finished_first": [], "runs_found": 0, "runs_unconfirmed": [], "started_at": "2026-09-26T10:00:00.004210+00:00", "surfaces": {"internal_launches": {"action": "limited_at_next_use", "count": 1, "stopped_after_ms": 21, "stopped_at": "2026-09-26T10:00:00.025210+00:00"}, "personal_access_tokens": {"action": "limited_at_next_use", "count": 1, "stopped_after_ms": 21, "stopped_at": "2026-09-26T10:00:00.025210+00:00"}, "running_work": {"action": "left_alone", "count": 1, "role_above": "user", "role_read_by": [], "stopped_after_ms": null, "stopped_at": null}, "sessions": {"action": "ended", "count": 1, "stopped_after_ms": 21, "stopped_at": "2026-09-26T10:00:00.025210+00:00"}, "sign_in": {"action": "limited_at_next_use", "count": 1, "stopped_after_ms": 21, "stopped_at": "2026-09-26T10:00:00.025210+00:00"}, "stored_role": {"action": "lowered", "count": 1, "stopped_after_ms": 21, "stopped_at": "2026-09-26T10:00:00.025210+00:00"}}, "surfaces_unconfirmed": [], "verdict": "limited"}
```

and of `enable --restore-held` on an account a suspension of everyone had
turned off, with a recurring schedule and a Slack binding held, once the
suspension is lifted:

```json
{"account": {"disabled": false, "…": "…"}, "command": "enable", "held": {"channel_bindings": ["…"], "schedules": ["…"]}, "identity": {"issuer": "https://login.example.com", "subject": "3141592"}, "note": "…", "restore_held": true, "restored": {"channel_bindings": ["…"], "schedules": ["…"], "telegram_bots": 0}, "returncode": 0, "stayed_off": [], "synth_connections": {"returned": 1}, "synths": {"owner_again": 0}, "verdict": "enabled"}
```

`telegram_bots` counts the held bindings that are Telegram bots; each stops
listening within 30 seconds and tells its chat once that access is off.

and of `disable --subjects` on three people -- one done, one whose run had
not stopped when the wait ran out, one whose subject names two accounts --
each entry being the document above, shortened here:

```json
{"command": "disable", "elapsed_ms": 116412, "identities": [{"command": "disable", "identity": {"issuer": "https://login.example.com", "subject": "3141592"}, "returncode": 0, "verdict": "disabled", "…": "…"}, {"command": "disable", "identity": {"issuer": "https://login.example.com", "subject": "2718281"}, "returncode": 2, "runs_unconfirmed": ["…"], "surfaces_unconfirmed": ["running_work"], "verdict": "disabled", "…": "…"}, {"command": "disable", "error": "2 accounts have subject '1414213' at this issuer, one per configured provider: sso (sam@example.com), sso-basic (sam.lee@example.com); address one of them by --email", "identity": {"issuer": "https://login.example.com", "subject": "1414213"}, "returncode": 1, "verdict": "refused"}], "issuer": "https://login.example.com", "note": "…", "returncode": 1, "started_at": "2026-09-27T10:00:00+00:00", "totals": {"identities": 3, "runs_cancelled": 1, "runs_finished_first": [], "runs_found": 2, "runs_unconfirmed": ["…"], "subjects_failed": [], "subjects_refused": ["1414213"], "subjects_unconfirmed": ["2718281"], "surfaces_not_reached": [], "surfaces_unconfirmed": ["running_work"], "verdicts": {"disabled": 2, "refused": 1}}}
```

An account that is still on, and a subject with no account, each answer with
an `error` and a non-zero exit instead:

```json
{"command": "release-email", "error": "the account of subject '3141592' at issuer 'https://login.example.com' is not turned off; releasing an address is for an account nobody can use any more, so turn it off first with `disable`"}
{"command": "release-email", "error": "no account exists for subject 'nobody' at issuer 'https://login.example.com'; there is no address to release"}
```

The account tables this section names (`disabled_identities`,
`role_limits`, `identity_holds`, and the `users` columns) are created by
migration `0027_account_access`, which runs at the first start.

### Local passwords (`HARTMESH_LOCAL_PASSWORDS=allowed`)

```
HARTMESH_LOCAL_PASSWORDS=allowed
HARTMESH_LOCAL_REGISTRATION=closed
```

People sign in with an email and a password this deployment keeps. The
rendered `auth` block is the template's lockout policy plus
`auth.local.enabled: true` and `auth.local.allow_registration` from the
second key, which is **required** in this mode and takes exactly one of two
values:

- `HARTMESH_LOCAL_REGISTRATION=closed`: nobody signs themselves up.
  `POST /api/v1/auth/register` answers `403` `registration_disabled`, the
  login page offers no create-account form (`setup-status` carries
  `"registration_enabled": false`), and an administrator adds each person
  (below). The value for a tenant published on the internet.
- `HARTMESH_LOCAL_REGISTRATION=open`: anyone who can reach the login page
  may create an ordinary (`user`) account, as every local-password
  deployment of this profile did before the key existed.

Absent, empty or any other value refuses to start and names the key --
nothing is assumed, for the reason this section opens with. Set beside the
three sign-on keys it refuses as a conflicting key, because in sign-on-only
mode nobody creates a local account. The template names neither
`auth.local.enabled` nor `auth.local.allow_registration`, in either mode,
and the renderer refuses one that does: the renderer owns both, so one
unmodified bundle serves a sign-on-only `.env` and a local-password one.

The first administrator is created on the first-admin page (or
`/api/v1/auth/initialize`) while there is none, whichever the key says --
anyone who reaches the tenant first can take that page, so create the first
administrator before the tenant is published. Once an administrator has
existed the page is closed for good, also when that account is turned off,
limited or deleted. No command makes somebody an administrator yet: without
one left, `enable` or `lift-role-limit` can bring one back, a deleted one
can't be brought back, so keep a second. `reset_admin` without `--email` takes the oldest
administrator who is not deleted, one whose account is on first, and its reset account is confined like an added one (below) until its person
completes setup. It takes one with a password before one of the company sign-in.
With `--email` it refuses an account of the company sign-in while that sign-in
is on and another administrator can sign in with a password; otherwise the
account gets one, and the command says when the company sign-in stays beside it. `/health` names the state (`"auth_mode":
"local"`, `"registration": "open"` or `"closed"`), and so does the start line
(`auth mode: local (local passwords on; registration closed)`).

#### Adding a person

With registration closed, an administrator adds each person; with it open
they can too. The new account has role `user` (an administrator is not created
this way). In the product it gets a link with which its person chooses the
password; the command gives a **one-time password**.

- **In the product**: Settings → People → _Add a person_, shown to an
  administrator in local-password mode. Behind it is
  `POST /api/v1/auth/users` with `{"email": "…", "name": "…", "today":
  "2026-12-23"}` (`name` may be left out; `today` is the date where the
  administrator is), which takes an administrator's interactive session only --
  a personal access token is refused -- and answers `201` with `{"id",
  "address", "key", "last_day"}` and `Cache-Control: no-store`. The link is
  `/start#` and the key. It sets no cookie: the administrator stays signed in as
  themselves.
- **In the deployment**, for a deployer with no browser session:

  ```bash
  docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env \
    exec --user 1000 gateway \
    sh -c 'cd /app/backend && PYTHONPATH=. uv run --no-sync python -m app.gateway.auth.add_user --email pat@example.com'
  ```

  prints one JSON document on stdout: on success (exit `0`)
  `{"command": "add-user", "id", "email", "system_role": "user",
  "needs_setup": true, "one_time_password"}`; on a refusal (exit `1`,
  nothing added) `{"command": "add-user", "error", "message"}`, where
  `error` is `email_already_exists`, `sign_on_required`, `email_invalid`,
  `usage` or `failed`. The document is the answer: a remote runner's own exit
  status may not carry the command's.

Both refuse an address any account already holds (`email_already_exists`,
what `/register` answers), and both refuse in sign-on-only mode
(`sign_on_required`), where the identity provider decides who has an
account.

**The one-time password** of the command is shown once, in that one document, and never
again: only its hash is kept, it is never logged, and nothing can show it
later. Hand it to the person yourself. They sign in with it and land on the
setup page, where they enter it once more and choose their own password.
Until they have, the account can do nothing else: its sessions are refused
everywhere but "who am I" and completing setup (`403` `setup_required`), and
it holds no token, channel or schedule and cannot create one. The moment they
choose their own, the one-time password opens nothing (`401
invalid_credentials`). It keeps opening the setup page until then -- a person
who signs in and closes the tab can come back to it. If it may have reached
anyone else, an administrator makes a new link for the person (Settings →
People), or the deployer runs `accounts new-link`: either ends the one-time
password at once. The deployer can also start over: `reset_admin
--email <address>` gives any local account a new one-time password (written
to `.deer-flow/admin_initial_credentials.txt`, mode `0600`), ends its
sessions, and returns it to setup.

The same confinement applies to an account `reset_admin` resets, and to
sessions only: the reset account's personal access tokens, channels and
scheduled tasks keep working, since the reset exposed none of them.

**The key is required.** A
local-password tenant whose `.env` lacks `HARTMESH_LOCAL_REGISTRATION` **stops at start**, with
`render_config: refusing to render: HARTMESH_LOCAL_PASSWORDS=allowed selects
local passwords, and HARTMESH_LOCAL_REGISTRATION must then say …` in the
Gateway's journal. Add `HARTMESH_LOCAL_REGISTRATION=open` to keep the
sign-up form open, or `=closed` to close it; check the render with the
bundle's renderer as in § "Sign-in" above. A bundle whose
template was edited to name `allow_registration` must drop that edit: the
renderer refuses it in both modes. Sign-on-only tenants
change nothing.

### Accounts: the page People and the commands

An administrator does most of this in **Settings → People**; the
[guide](../../docs/guide/people.md) says what it does to a person and their
work. The commands do the same from the server, also when no administrator can
sign in. The page works only with an administrator's own browser session, never
with an access token. What you do with a command, the people there see as done by the provider
(§ "Roles and the provider's name"), and an administrator can turn an account on again
that you turned off. A role limit is yours alone.

| Command | What it does |
| --- | --- |
| `accounts disable` | Like **Turn off account**. Waits until the work has ended, at most `--wait-seconds`. |
| `accounts enable --restore-held` | Like **Turn on again**. Without `--restore-held` everything held stays off and its record is discarded. |
| `accounts release-seat` | Like **Delete account**, for an account that is off. Final. |
| `accounts new-link` | Like **New link**. Local passwords only. |
| `accounts make-administrator` | Like **Make administrator**, and it works before a first sign-in too. |
| `add_user` | A new account with a one-time password (§ "Adding a person"). |
| `reset_admin` | A one-time password for an account whose person is locked out. |

An account is named by `--email` or `--id`, one of the company sign-in also by
`--issuer` and `--subject`. Use `--id` from `accounts list` in scripts: an address
can change and is free again after a deletion.

#### `new-link`

```bash
accounts new-link --email pat@example.com
```

```json
{"command": "new-link", "identity": {"kind": "local", "id": "…", "email": "pat@example.com"}, "path": "/start#…", "last_day": "2026-12-30", "instead_of_another": false, "note": "…", "returncode": 0}
```

Put the address of the installation before `path` and give the whole link to that
person only. This document is the only copy: the database keeps a hash. The link
works through `last_day` everywhere on earth, that is until noon UTC on the day
after, and once. `instead_of_another` says that an open link stopped working
because of this one.

The old password, the sessions and the access tokens end at once, before the
person chooses a new password. Schedules, chat apps and connections go on. It
also works for the only administrator. With an `error`, exit **1**, no link was made: for
an account of the company sign-in, one that is turned off or deleted, and on a
sign-on-only installation. When the error says that the link could not be stored,
run the command again; a second link ends the first.

#### `make-administrator`

It gives the role to an account you name, for instance when nobody is left who can
open **People**. Local and company accounts both work:

```bash
accounts make-administrator --email pat@example.com
```

```json
{"command": "make-administrator", "identity": {"kind": "local", "id": "…", "email": "pat@example.com"}, "verdict": "made", "changed": true, "link_ended": false, "account": {"…": "…"}, "note": "…", "returncode": 0}
```

The role holds at once, and open sessions go on. The page **People** names the
provider as the one who gave it. Administrators can end it there, but not while
`HARTMESH_SIGN_ON_ADMINS` has the address as well; `note` tells which case it is.
Removing the address from that setting does not end it. A repeated call changes
nothing and answers `already`.

An unused link is ended, because it was handed out for an ordinary account. Then
`link_ended` is `true`: run `accounts new-link` next, or the person can't get in.

An `error` with exit **1** means that nothing changed. The account is turned off,
deleted or under a role limit, it can't sign in here, or its role comes from the
claim. If the error says that the role could not be stored, run the command again.

In `accounts list`, `administrator_sources` tells where the role comes from:
`provider` (the list), `claim`, `here` (decided by an administrator or with this
command) or `start`. `by` says who decided, and `at` is `null` where the day was not
recorded. The list is empty for everybody else.

#### `reset_admin`

It writes a one-time password to `.deer-flow/admin_initial_credentials.txt`
(mode `0600`), ends the sessions of the account and sends its person to the setup
page. It also ends an open link. The person sees the reset in
**Settings → Account**, like a link you made.

- Without `--email` it takes an administrator who is not deleted: first one whose
  account is on; among those a password account before one of the company sign-in,
  and among the latter one that has a password as well; then the oldest.
- With `--email` it takes that account. It refuses one of the company sign-in as
  long as that sign-in works here and another administrator can sign in with a
  password, whom it names. Otherwise the account gets a password beside the
  company sign-in, and the command says so: that is the way back in when the
  provider is broken.
- On a sign-on-only installation it refuses, since a password opens nothing there.

Access tokens go on working after a reset. If a stranger may have got in, use
`new-link`, which ends them too. Prefer it also for somebody who only forgot a
password: no password passes through your hands.

#### Whether the work has really stopped

`disable` refuses everything new in its first transaction. That holds whatever the
rest of the document says. Two fields tell about work that had already begun:

- `work` is `null` when nothing is left. Otherwise `state` is `stopping`, or
  `unconfirmed` after two minutes. A running Gateway goes on by itself, also after
  a restart. Running the command again is always safe and shows how things stand;
  it can help the work to end only where `can_retry` is true.
- `execution_stop_confirmed` is about the parts of large jobs
  (`subagent_batches`). `false`, with exit **2**, means that a worker which had
  started a part has not been seen to stop and may still be running it. The part is
  cancelled and its result is not used. It turns `true` once the worker
  has said that it stopped, or its time is over: after 61 minutes at the latest for a part
  that an earlier release started or whose worker is gone. Run `disable` again to
  read it. Neither value says anything about what the part did elsewhere,
  such as a file it changed in another service.

#### What stands in the way of a deletion

With exit **1** `release-seat` changed nothing, whatever the `error` says. (If the
connection to the database broke, look at `released_at` in `accounts list`.) The
two you can meet in ordinary use:

| `error` | What to do |
| --- | --- |
| `not_disabled` | The account is on. Run `disable` first. |
| `last_administrator` | Nobody who can administer the installation would be left. Turn another administrator on, or pass `--allow-no-administrator`. |

With exit **0** and with exit **2** (`cleanup_pending: true`) the account is
deleted, for good; 2 only says that running work was not yet seen to end. The seat and the address are free, and
the Gateway removes what is left while it runs, also after a restart. An
account that is not finished has `removing` in `accounts list`: `since`, `left`
with how much of what the last look found, `because` with the reasons why
it waits, and `conversations` with the IDs of those that wait. It is
`null` when nothing is left. The usual reasons for one that stays:

- **Work that has not stopped.** Its conversation waits until it has; see the
  times above.
- **The Gateway is not running.** Start it.
- **An earlier content store, or a leftover sandbox** (§ "What a complete deletion
  of conversations cannot see").
- **Storage that can't be emptied.** The files wait for the maintenance of the
  Spaces (§ "Storage and agents").
- **An old conversation without a recorded owner.** It stays, and so does its entry.

§ "Seats, and the account of a person who has left" says what stays by design, what
each reason in `because` means, and what a repeat deletes of an account that an
earlier version released. Also out of reach are copies made with `ai export` and
the data that added extensions keep.

## Mount points

Two directories cross the container boundary:

- `/srv/hartmesh` (`HARTMESH_DATA_DIR`), created by the operator: `postgres/`
  is PGDATA, `redis/` holds the AOF, `home/` is the Gateway's home
  (`DEER_FLOW_HOME`) and is mounted into the Gateway **at the same path it has
  on the host**. Every sandbox bind-mount source the Gateway hands the host
  daemon resolves through `DEER_FLOW_HOST_BASE_DIR`; if the two paths
  differed, Docker would silently create the in-container path on the root
  disk and the sandbox would get an empty workspace while everything reported
  healthy. `config.yaml` cannot interpolate paths, so its literal
  `/srv/hartmesh/home/skills` fixes `HARTMESH_DATA_DIR` to `/srv/hartmesh`:
  changing it is a profile change, not a tenant setting. Its `public/` is
  mirrored from the Gateway image at every start and its `custom/` is the
  operator's (§ "Public skills"). The library must not run ahead of the
  pinned sandbox image: `data-analysis` imports `duckdb` and
  `business-report` imports `python-docx` from the image (both shipped from
  the first release with the skill-library layer, see RELEASING.md) and each
  exits with a message naming the image rather than installing anything.
  The profile mounts the tenant bundle (§ "Tenant bundle") read-only at
  `/mnt/tenant` in every sandbox, which is where `business-report` reads the
  company name, logo, colours and report profiles; without one, reports carry
  no company branding. The Gateway keeps
  uploads and artifacts under `home/users/<user>/threads/<thread>/user-data/`
  and each person's kept files under `home/users/<user>/files/` (mounted into
  every sandbox of theirs at `/mnt/user-data/files`; no quota, nothing reaps
  it, and it outlives the conversations it came from) and the company's
  Shared area under `home/shared/` (mounted read-only into every sandbox at
  `/mnt/user-data/shared`; written only by the Gateway's publish route, with
  the publication records in the database), so the pre-created
  `uploads/` and `artifacts/` directories are unused by this profile and stay
  empty.
- `/srv/hartmesh/operator`, mounted **read-only** into the Gateway at the same
  path: operator-owned deployment material that is not release content: the
  optional model file `HARTMESH_MODELS_FILE` names (§ "Operator-managed
  models") and the tenant bundle at `operator/tenant/` (§ "Tenant bundle").
  Its `agents-hold` file stops synth execution (§ "Storage and agents").
  It sits beside `home/` rather than inside it
  on purpose -- `home/` is `DEER_FLOW_HOME`, whose `threads/` and `skills/`
  subtrees are what sandboxes bind-mount -- so nothing a chat user or an agent
  can write chooses a model client class or a provider endpoint, and the
  Gateway itself has no write path to it either. An existing tenant's data disk
  has no such directory; create it with
  `install -d -o 1000 -g 1000 -m 0750 /srv/hartmesh/operator`, or let Docker
  create it (root-owned, `0755`) on the next `up`.
- `/opt/hartmesh`, this directory, mounted read-only into the Gateway
  (`gateway/`, `config.yaml`, `providers/`, `extensions_config.json`), into
  nginx (`nginx/`) and into the search service (`searxng/`, which its
  `run.sh` reads as uid 1000, so the files must stay world-readable). Two files the Gateway needs writable are seeded into
  `home/` at start: the rendered `config.yaml` (every start) and
  `extensions_config.json` (once, then the Gateway edits it at runtime).

Named volumes are deliberately absent: they would live on the root disk,
which is a linked clone of the golden image and is not backed up as tenant
data. Anonymous ones count: a service whose image declares a `VOLUME` gets
one at every `up` unless the profile mounts that path itself, which is why
the search service has a tmpfs on `/var/cache/searxng`.

`/srv/hartmesh/spaces`, created by `storage-init`, holds the inventory, images
and mounts. The Gateway binds it at the same host path with slave propagation;
`storage-init` binds only this directory (§ "Storage and agents").

### Directory ownership

`postgres/` and `redis/` are pre-created as `1000:1000 0750` while the
official `postgres:16` and `redis:7-alpine` images run as uid 999, which
cannot write there. Both services run as `user: "1000:1000"`: the postgres
entrypoint supports an arbitrary uid through nss_wrapper given a writable data
directory, and redis needs only a writable `/data`. No root init step chowns
anything, and no operator-side change is needed.

### Gateway user

The Gateway image ships no `USER` directive. The container starts as root
only long enough for `gateway/entrypoint.sh` to read the group id of
`/var/run/docker.sock` (it differs between hosts and is not a contract key),
then `setpriv` drops to uid/gid 1000 plus that one supplementary group with
`--no-new-privs` before any application code runs. uid 1000 is the sandbox
container's user and the data directory's owner, so a directory the Gateway
creates is writable by the sandbox and a file the sandbox writes is readable
by the Gateway, with no chown in either direction.

The service starts with `cap_drop: [ALL]` and `cap_add: [SETUID, SETGID]`,
the two capabilities the drop itself needs, so the root window can do nothing
else; the entrypoint refuses a socket owned by gid 0 rather than grant the
Gateway group root. Docker runs the healthcheck as the container's user, root
here, so the probe performs the same `setpriv` drop before its Python runs.
Proved on the published image: with those two capabilities the drop succeeds,
the process reports `CapEff 0` and `NoNewPrivs 1`, and the docker CLI reaches
the daemon from uid 1000.

The profile also has a privileged one-shot, `storage-init`, which runs as root
with no network and exits before the Gateway starts (§ "Storage and agents").

### About panel content

Set `ui.about_markdown` in the operator's Gateway configuration template to
supply the entire content of **Settings → About**. The template's Markdown
can name your product, list component versions, or link to support.
Omit the field or set it to `null` to keep the built-in panel. Restart the
Gateway after changing the template so it renders the new configuration.
See the [About configuration example](../../docs/RUNTIME_PRODUCT_IDENTITY.md#operator-authored-about).

### Tenant bundle

The operator places company branding and other tenant settings in
`/srv/hartmesh/operator/tenant/`. Every sandbox mounts the directory read-only
at `/mnt/tenant` (a `sandbox.mounts` entry in `config.yaml`). The
`business-report` skill reads the company name, logo and colours there for
reports. The Gateway reads the same directory (`tenant_bundle.path`) for agent
roles and provider support details. The workspace uses the product identity
after sign-in.

The layout is the skill's contract, and every file is optional:

```
/srv/hartmesh/operator/tenant/
├── brand.json          {"company_name": "Example Services Co.",
│                        "logo": "logo.png",
│                        "colors": {"primary": "#0a6b3d", "secondary": "#9ccdb4"}}
├── logo.png            PNG or JPEG, next to brand.json (an SVG is refused:
│                       it can carry a stylesheet or an image reference that
│                       reaches out)
├── provider.json       {"display_name": "Example Hosting",
│                        "support_url": "https://support.example.com/help"}
├── starters.json       optional rows of a new chat (the pack's `starters/` otherwise)
├── roles.json          optional jobs for new synths (the pack's `roles/`
│                       otherwise; § "Roles and the provider’s name")
└── report-profiles/    <name>.json, loaded by the skill by name ahead of its
                        own `profiles/` (a `services-generic.json` here replaces
                        the built-in one)
```

`provider.json` configures the **Contact support** link in **Settings and more → About**.
`display_name` is an optional plain line of at most 80 characters (invisible characters are taken out); it names the
service provider without changing the customer brand or product name.
`support_url` must be an absolute HTTPS URL of at most 2048 characters, without
credentials, whitespace or backslashes. Missing or invalid URLs hide the action;
invalid names leave a generic **Contact support** label. Validation problems
name only the field/rule in the Gateway log. The destination appears through
`/api/features` after sign-in. The app adds no conversation, account or credential data to the link and
suppresses the referrer. It does not submit a
support request automatically. Keep credentials out of the configured URL.

Create it before the first `up` that carries this profile, owned by the
Gateway and sandbox user:
`install -d -o 1000 -g 1000 -m 0750 /srv/hartmesh/operator/tenant`.
Left absent, Compose creates it root-owned (`0755`) at `up`, before the
Gateway starts, and the profile still works; the operator then needs root
to write into it. That Compose entry is what makes the directory safe to
bind: every sandbox mounts it with `--mount type=bind`, which refuses a
missing source rather than creating one. Every file in it must be
readable by uid 1000 (`install -o 1000 -g 1000 -m 0640 brand.json …`, or `chmod 0640`
after a `sudo cp`). A directory uid 1000 cannot traverse, or a picture it
cannot open, is one named problem: the workspace shows the product's name,
and the Gateway starts regardless. An SVG logo is refused (it can carry a
stylesheet or an image reference that reaches out); export it as PNG. Edits
are live: the Gateway reads the files on each request and the sandbox mount
is a bind, so a new `brand.json` reaches the next page load and the next
report, no restart.

A missing file is not a problem. A malformed one -- a logo that is not a PNG
or JPEG inside the directory, a colour that is not `#rrggbb`, a company name
that is blank, longer than 80 characters or spans lines -- degrades that field
alone (the name still shows without its picture) and is named in the Gateway log as `tenant bundle: <file>: <rule>`,
never with the value. `gateway/render_config.py --check` (§ "Operator-managed
models" gives the invocation: an `exec` into the running Gateway, which reads
the bundle through its own read-only mount, so what it sees is what the
workspace sees) prints the same problems and one summary line -- whether a
name and a logo are set, and how many rows its starter list has; faults
in that list and in the pack's are named too -- and still renders.
Report profiles remain owned by the skill, which loads and validates them itself;
generic Gateway diagnostics do not enumerate that directory.

The profile explicitly enables the installed `hartmesh-legacy-report`
compatibility plugin through `plugins:`. Historical cards, projection and filing
use that package; disabling its entry and restarting leaves ordinary file access.
A new chat's rows come from the tenant's `starters.json`, else the pack's, else
the built-in defaults. An empty list means no rows; entries with a fault are
skipped and logged. `ui.starters` in a configuration is no longer read.

### Technical screens

Some screens help whoever runs an installation, not the people who work in it:
token counts, Subagents, Spaces and the row "Custom agents" in Settings. They
are off unless `.env` says `HARTMESH_TECHNICAL_SCREENS=on`, and then only
administrators see them. The Gateway reads the setting when it starts. The
renderer writes it as `ui.profile`. A `config.yaml` you kept from an earlier
release may still carry that key; it is ignored, and the start says so.

**After the upgrade nobody sees them, administrators included,** until the
variable is set. Nothing that was set up there changes: tokens are counted and
limited as before, and subagents and custom agents go on working. Skills stay
with administrators. An earlier release ignores the variable.

Hiding closes no route and undoes nothing. So the Gateway writes one line at
every start, and `ts status` says the same as JSON:

```text
technical screens: off; subagents added here: analyst (in use), drafter (switched off); skills added here: none; skills switched off here: data-analysis; Lark's skills: none; people with custom agents: 2
```

```bash
hm() { docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env "$@"; }
ts() { hm exec -T --user 1000:1000 --workdir /app/backend -e PYTHONPATH=. gateway /app/backend/.venv/bin/python -m app.gateway.technical_screens "$@"; }
```

| Command | Effect |
| --- | --- |
| `ts status` | Changes nothing. Says whether the screens are on and names the added subagents, each with whether it is in use, the skills for everybody that were added or switched off here, and Lark's skills if they are installed. Counts the people with custom agents. A part of which even one file can't be read is null and named under `unread`, with exit 1; the Gateway's log names a subagent's or agent's file. |
| `ts subagents-off --all`, `ts subagents-off <name> ...` | Switches off subagents that were added here; new chats stop using them within a second. Deletes nothing. `switched_off` names what it changed, `can_be_switched_on_again` every added subagent that is off now. An unknown name refuses the whole call. `still_on` names those that are in use all the same, because a second file in `home/managed-subagents` holds the same subagent: move that file away and run it again. |

Both work whether the screens are on or off, print names only, and answer with
one JSON document. Exit 0 is success, 1 a refusal or failure, 2 means that only
some of the work was done. To switch a subagent on again, set the variable, run
`hm up -d --wait` (`restart` doesn't read the new `.env`) and use Settings,
Subagents. With the Gateway stopped, replace `ts` with:

```bash
hm run --rm --no-deps -T --entrypoint sh gateway /opt/hartmesh/gateway/as-user.sh \
  /app/backend/.venv/bin/python -m app.gateway.technical_screens status
```

### Chats without an owner

A chat from before there were accounts, or one whose entry in the database was
lost, can have contents and no owner. Nobody can open it by its address. If the
records prove that everything in it came with the replies to one person alone,
that person becomes the owner with their next visit. A title or a goal set
between two replies has no record of who set it, so such a chat is left to you.
So is every chat that was written while sign-in was off, or in the terminal
program: it belongs to no account, and nobody gets it by visiting it. For all of
these you decide:

```bash
chats() { hm exec -T --user 1000:1000 --workdir /app/backend -e PYTHONPATH=. gateway /app/backend/.venv/bin/python -m app.gateway.ownerless_chats "$@"; }
```

| Command | Effect |
| --- | --- |
| `chats list` | Changes nothing. `without_owner` has each such chat with its dates, the number of replies, the accounts the records name, and `author` (proved) or `why` (nobody is). `changed_hands` has the chats whose owner is not the person they were begun by, as far as the records tell. Such a chat may have been taken over by its address, or given away on purpose; look at each. |
| `chats assign <chat> <account>` | Makes the account, named by its id or email address, the owner of a chat without one. Refused for a chat that has an owner, for a synth's conversation, for one that is still being answered, and for one that names only a person whose account was deleted. |

Before you assign a chat, know what its new owner can read: the whole
conversation. What stays hidden from them is counted in the answer:
`files_elsewhere`, files in another person's folder or in nobody's, and
`replies_of_others`, replies the message history keeps for somebody else.
Nothing is moved. Both commands print ids, dates and numbers, never words or
titles.

### Public skills

The Gateway image carries the repository's public skill library at
`/app/skills/public` (`backend/Dockerfile`, its last layer). At every start
`gateway/run.sh` runs `gateway/seed_skills.sh`, which replaces
`home/skills/public` on the data disk with that library: the copy is staged
beside `public/` and swapped in by two renames, so a copy that fails leaves
the previous set in place and stops the start before uvicorn runs. `public/`
is therefore release material. A skill an earlier image shipped, a file
dropped in by hand or an edit made in place is gone after the next start;
until that start an edited public skill is live, so the seed is a restore,
not a tamper guard. A skill the operator adds goes in `home/skills/custom/`,
which the seed never touches. A chat's sandbox mounts the library read-only
at `/mnt/skills/public`. The Gateway's own projection, `home/skills_view/`,
is rebuilt from `public/` at startup.
Because the library travels in the image, a change to a public skill reaches
a tenant only through a release (RELEASING.md). A Gateway image older than this
feature carries no library; the seed says so in the log and leaves `public/`
as it is, so a profile checked out ahead of its pinned image still starts.
A library directory that holds no skill, or that carries a symlink, is the
wrong image and is refused.

The seeded set is the repository's public library minus the exclusions
below, not a set chosen for business use; it includes authoring- and
developer-facing skills. `run.sh` names the exclusions in
`EXCLUDED_PUBLIC_SKILLS`, 11 at this release, by reason:

- `chart-visualization` posts the data it charts to an external service, and
  `podcast-generation` posts the script it narrates to a third-party
  text-to-speech service; a tenant's content does not leave the VM for
  that. The sandbox network is allowlisted, but `approval: prompt` lets a
  user grant a host for a session, so the fence alone is not the guarantee.
- `web-design-guidelines` fetches its own rules from a third-party URL and
  tells the agent that the fetched text carries the instructions to follow.
  `web_fetch` runs from the Gateway, so the sandbox allowlist does not govern
  that fetch; the profile does not ship a skill whose instructions come from
  outside the release.
- `find-skills` and `claude-to-deerflow` describe flows that cannot work
  here: a skill install into a read-only mount that the next start replaces,
  and a DeerFlow at `localhost:2026` that a sandbox cannot reach.
- `github-deep-research`, `image-generation`, `music-generation` and
  `video-generation` assign a credential read from the environment to a
  variable the review's `secret-env-assignment` rule treats as blocking;
  `skill-creator` uses `subprocess`; and `vercel-deploy` declares a
  sensitive capability. The skill review refuses each, so the profile does
  not ship them. `backend/tests/test_compose_public_skills.py` pins that each
  is still refused and that the policy exclusions are not review refusals; an
  exclusion the review no longer requires fails the suite, and the skill goes
  to tenants at the next release.

The list can only subtract: it names skills the image carries, and there is
no entry that adds one. It lives in `run.sh`, so changing it is a profile
change, not a tenant setting. A skill the operator wants goes in
`home/skills/custom/`. 13 skills are seeded at this release; the seed's line
in the Gateway log says how many and which names were excluded.

**A tenant that predates this release** needs nothing: its first start on
this release seeds the library into the empty `home/skills/` earlier releases
created, and an `extensions_config.json` seeded earlier is kept as it is (no
public skill is disabled by default, so it needs no entry).

## Ports

nginx publishes `${HARTMESH_LISTEN}:2026`, which renders as `0.0.0.0:2026:2026`
under the contract because the value carries its own bind address. Upstream
pins its own compose publishes to `${BIND_HOST:-127.0.0.1}`; this profile
differs on purpose because the VM's host firewall is the front door and admits
only the platform's front-door proxies. No other compose service publishes a
port (`docker compose ps` shows one `PORTS` entry).

From the guest, ask `http://localhost:2026`, not `http://127.0.0.1:2026`.
nginx answers a `GET` or `HEAD` whose host is `127.0.0.1` or `[::1]` with a
301 to `localhost` on the same port, so a browser session stays in one cookie
jar. `curl -fsS` does not follow it and prints the redirect page. The front
door forwards the public host name, so it never meets the redirect.

An AI agent sandbox and its relay publish no host port: the Gateway reaches
them through `docker exec`. Each ordinary chat sandbox does publish one host port by design: its proxy's under
`allowlist`, its own under `open`. Those bind the daemon's host-gateway
address (`host.docker.internal` from the Gateway's side; resolved by
`_resolve_docker_bind_host()`), never `0.0.0.0`, so `ss -ltnp` on the guest
shows more listeners than nginx while sandboxes run, all on the bridge address.

## Network model

The profile uses three networks.

- `embeddings` (`10.201.27.0/29`) connects the Gateway at `10.201.27.3`
  to the local model at `10.201.27.2`. This internal bridge has no route
  to the internet. Keep it separate from the application and sandbox subnets.

- `app` (`${HARTMESH_APP_SUBNET:-10.201.26.0/24}`, pinned): the six services.
  PostgreSQL, Redis and SearXNG are reachable only here and are never
  published. The
  pinned subnet is also `AUTH_TRUSTED_PROXIES` on the Gateway, whose login path
  honours `X-Real-IP` only from a TCP peer in that list and ignores
  `X-Forwarded-For` entirely; without it every login attempt would carry
  nginx's container address, and the spray guard would then see the whole world
  as one source. It no longer decides whether the tenant can log in: the
  lockout is keyed on the account (§ "Login lockout"), so one office behind one
  address cannot lock itself out. Both places are the same interpolation, so
  the network and the Gateway's trust of it move together or not at all --
  including under an override, which is what makes the override safe to offer.
- `sandbox` (`hartmesh_sandbox`): joined by **no** compose service. Compose
  only creates networks a service uses, so `gateway/run.sh` creates it
  idempotently before the first sandbox can exist, unlabelled so `compose
  down` never has to remove a network live sandboxes are attached to.

### DNS under gVisor

Docker places its custom-bridge DNS service on loopback. gVisor's isolated
netstack cannot reach that host loopback service, so an open sandbox can
pass API readiness and still fail every public hostname lookup. See
[Docker DNS services](https://docs.docker.com/engine/network/#dns-services)
and [gVisor's explanation](https://gvisor.dev/docs/user_guide/faq/#my-container-cannot-resolve-another-containers-name-when-using-docker-user-defined-bridge).

For `SANDBOX_EGRESS=open` with runtime `runsc`, the profile validates a
read-only view of the VM's upstream resolver file and adds it to the
sandbox's configured mounts. The default is systemd-resolved's uplink file,
`/run/systemd/resolve/resolv.conf`; `/etc/resolv.conf` on the Debian VM points
to the loopback stub and is unsuitable. Missing files, missing nameservers,
invalid or loopback/link-local/multicast nameservers and conflicting resolver
mounts refuse the render before a new sandbox can be created. This is a
configuration check; the generation gate must still prove DNS reachability.

The bridge, disabled peer communication and runsc's `--network=sandbox`
remain in force. This gives public DNS through the VM's configured upstreams;
it does not provide Docker container-name discovery. Allowlist sandboxes
continue using their policy proxy and its pinned hosts entry. Recreate the
Gateway and its owned sandboxes after changing the host resolver: a running
bind mount can retain the old file when the host replaces it atomically.

### Choosing the `app` subnet

A bridge is a **connected route inside the guest**. Every address in `app`'s
range stops being reachable through the VM's real default gateway, because the
kernel prefers the on-link route. The range therefore has to clear everything
the guest must still reach, and that is a property of the surroundings, not of
this profile.

An overlap can go unnoticed: public ingress keeps working when a NAT hop in
front of the guest rewrites the source address, so the reply never depends on
the guest's view of the overlapping range. It surfaces the first time anything
in the guest addresses that range directly. Check the address space, not
reachability.

The default is `10.201.26.0/24`, chosen to clear:

| Range | What it is |
| --- | --- |
| `100.64.0.0/10` | shared address space for carrier-grade NAT and overlay networks |
| `172.17.0.0/16` | the `docker0` bridge inside the guest |
| `172.17.0.0/12` in `/16`s, `192.168.0.0/16` in `/20`s | Docker's built-in default address pools |

The last row matters twice over. Every network the profile does **not** pin is
allocated from those pools: the per-sandbox internal and egress bridges under
`allowlist`, and `hartmesh_sandbox` under `open`. Keeping `app` outside them
means it can never collide with a sandbox network, and never costs the daemon a
whole `/16` of pool it would otherwise skip as overlapping.

But the pools themselves can still reach networks your site uses, such as a
VPN, VPC or Kubernetes range inside `172.16.0.0/12` or `192.168.0.0/16`, on a guest
that has allocated enough networks to get there. The profile cannot pin those
subnets -- the backend and the daemon allocate them -- so this is the golden
image's job, in `/etc/docker/daemon.json`:

```json
{ "default-address-pool": [ { "base": "10.202.0.0/16", "size": 24 } ] }
```

with a `base` chosen the same way as `app`'s. `backend/tests/test_compose_profile.py`
pins the shipped default against every range in the table above; nothing in the
profile can check the daemon's pools, so that setting is verified by looking.

**No private range is universally free.** The default cannot know your site's
networks. Before onboarding a tenant, check the guest's own view rather than
trusting this default, and set `HARTMESH_APP_SUBNET` to a free range if it
collides:

```bash
# 1. Everything the guest already routes. An `app` range that appears here,
#    or inside one of these prefixes, is the defect this section describes.
ip -4 route show
ip -4 route get 10.201.26.1        # must say "via <default gateway>", not "dev br-*"

# 2. Everything Docker has already allocated on this guest.
docker network inspect -f '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}' $(docker network ls -q)

# 3. Whether the guest narrows the pool everything unpinned comes from.
#    `null` means it does not, and the built-in defaults in the table apply.
docker info --format '{{json .DefaultAddressPools}}'
```

If `app`'s range collides, put a free one in that tenant's `.env` as
`HARTMESH_APP_SUBNET=` and follow § "Moving the `app` subnet on a running
tenant". A `/24` is the shape the profile assumes; six services and the bridge
address need seven.

### `SANDBOX_EGRESS=allowlist` (the default)

The backend stops being a plain `docker run` wrapper and builds a small
topology per sandbox, verified on `main`:

- a per-sandbox `--internal` bridge (`deer-flow-sandbox-net-<digest>`, both
  IPv4 and IPv6 gateway modes `isolated`) holding the sandbox and its proxy
  and nothing else;
- a per-sandbox egress bridge (`deer-flow-sandbox-egress-<digest>`) with
  inter-container communication disabled, holding only the proxy;
- a network-policy sidecar (`deer-flow-netproxy-<digest>`) created
  `--cap-drop=ALL --security-opt no-new-privileges --read-only --user
  65532:65532 --cpus 1 --pids-limit 128` with a 16 MiB `/tmp`, into which the
  Gateway installs `network_proxy.py` over `docker exec` (so the Gateway needs
  `docker exec`, not only `docker run`);
- the sandbox publishes **no** host port. The proxy publishes it, relays to
  `<sandbox>:8080`, and the Gateway authenticates with a per-sandbox relay
  token. The sandbox's own HTTP API has no authentication, so this is what
  closes the sandbox-to-sandbox reach: each sandbox sits alone on an internal
  network, reachable only through a relay that holds a token;
- the sandbox is told to use the proxy by container name, and that name is
  also pinned in its `/etc/hosts` with the address Docker assigned on the
  internal bridge. Docker's embedded DNS at `127.0.0.11` is a NAT rule in the
  host network namespace; a sandbox under gVisor runs its own network stack
  and never sees it, so without the hosts entry every proxied request fails
  with "could not resolve proxy" (observed live, fixed in the backend).

`DEER_FLOW_SANDBOX_NETWORK` is inert here: the backend passes its own
per-sandbox network as an override and never reads it. The proxy allows HTTP on
port 80 and HTTPS `CONNECT` on 443 to the standing `allow_domains` (the
package-installation set: `pypi.org`, `files.pythonhosted.org`,
`registry.npmjs.org`, `github.com`) plus per-session grants from the approval
card (`approval: prompt`, temporary grants 300 s); private, loopback,
link-local, multicast and cloud-metadata destinations are denied, and name
resolution is the proxy's, so a bare `dig` inside the sandbox failing is by
design. `web_search` (through the profile's own SearXNG, § "Web search") and
`web_fetch` run from the Gateway, not the sandbox, so the list governs only
what the model's own shell and code reach.

Considered for the standing list and left out, each reachable through the
approval card when a session needs it: `raw.githubusercontent.com` and
`objects.githubusercontent.com` (raw files and release assets; `github.com`
already covers `git clone` and `pip install git+https`); `api.github.com`
(token-bearing calls belong in a per-session grant); `huggingface.co` (model
weights are gigabytes into a 1 GiB sandbox, a per-session decision);
`deb.debian.org` and `security.debian.org` (the sandbox runs as uid 1000 and
cannot `apt install`); `crates.io`, `rubygems.org` and `proxy.golang.org`
(no toolchain in the image); `registry.yarnpkg.com` (a mirror of the npm
registry already listed). Widening the standing list is the operator's
decision, not a session's.

Restricted modes hard-require **Docker Engine 28 or newer**, checked when the
backend is constructed with a `RuntimeError`: a too-old daemon is a Gateway
that will not start, not a sandbox that degrades. The operator asserts no Docker
version, so this is the only guard.

The sidecar runs under the daemon's default runtime (runc), not `runsc`, by
decision: it is the trusted policy enforcement point, runs no model-authored
code, is already `--cap-drop=ALL --read-only` as uid 65532, and gVisor's
netstack under a policy proxy is unproven here.

An AI agent sandbox uses the same restricted network pieces, keyed by its
attachment ID. Its relay runs under the daemon default runtime; the configured
sandbox runtime applies to the sandbox itself.

### `SANDBOX_EGRESS=open`

All of the above is replaced by the shared `hartmesh_sandbox` bridge: every
sandbox is started on it (which keeps sandboxes off the daemon's default
bridge and away from `app`), egress is direct, there is no proxy, and each
sandbox publishes its own port on the host-gateway address. Consequences the
operator accepts for a tenant that chooses `open`:

- a sandbox **can reach a peer sandbox's published port** on the host-gateway
  address, and the sandbox API behind it has no authentication. The bridge
  path is closed: `run.sh` creates `hartmesh_sandbox` with inter-container
  communication disabled, so peers cannot reach each other on their bridge
  addresses; the published-port path goes through the daemon's proxy on the
  host, which no network option closes. Both sandboxes belong to the same
  customer inside one VM, which is why it is that tenant's accepted residual
  and not the profile's, and why it would not be acceptable on a shared
  cluster. The operator writes `SANDBOX_EGRESS` for every tenant from a
  per-tenant field of its own, validated against the same two values before
  any VM exists, so the profile's refusal of any other value is that
  operator's second guard and every other consumer's only one; no tenant is
  in this mode today because there are no tenants yet;
- nothing in the profile denies `169.254.169.254` or other private ranges;
  the VM's firewall is the only guard.

PostgreSQL and Redis remain unreachable from the `sandbox` network in both
modes: they live only on `app`, and Docker isolates user-defined bridges from
each other.

The Gateway opens outgoing HTTPS connections to `api.telegram.org`, one
long-lived request per connected bot. Sandboxes do not: a bot's traffic never
passes through a sandbox or its relay.

## Sandbox hardening

Per-sandbox flags are configuration on the Gateway (`compose.yaml`) plus two
seams added to the backend for this profile:

| Setting | Value | Why |
| --- | --- | --- |
| `DEER_FLOW_SANDBOX_RUNTIME` | `${SANDBOX_RUNTIME}` | `--runtime runsc` on the sandbox's `docker run`; the daemon sets no `default-runtime`, so anything under gVisor must say so per container. |
| `DEER_FLOW_SANDBOX_CONTAINER_USER` | `1000:1000` | The fork's sandbox image ends in `USER 1000:1000`. |
| `DEER_FLOW_SANDBOX_IMAGE_STARTUP_CAPS` | `0` | `--cap-drop=ALL --security-opt no-new-privileges` with no compatibility capabilities: the image is pre-initialised non-root, so it needs neither `FOWNER` nor `DAC_OVERRIDE`. |
| `DEER_FLOW_SANDBOX_SECCOMP_UNCONFINED` | `0` | Emits `--security-opt seccomp=builtin` explicitly (omitting the option would inherit the daemon default). Under gVisor the host filter applies to the Sentry's own syscalls; the sandbox and its browser were proved to start with it (see below). |
| `DEER_FLOW_SANDBOX_MEMORY` | `1024m` | The limit the slim profile is measured to need on the real chat path (§ "Two 1 GiB slots"): a slim sandbox holds 436 to 484 MiB right after boot before any command runs, and a 5,000-row report peaks at 713 MiB inside it; at the 512 MiB of 2026-09-15 that report took 289 s on the tenant class with 32.9 million page refaults, at 1 GiB 86 s with none. Root-filesystem writes still stay in gVisor's memory (about 280 MiB of them fit beside the runtime at 512 MiB; the ceiling scales with the limit). `--memory-swap` is pinned equal (the guest has no swap, so this is explicitness, not a measurable change). |
| `DEER_FLOW_SANDBOX_CPUS` | `2` | A report render wants about 1.6 CPUs: at one CPU the sandbox spent 6.05 of its 10.3 s build throttled (§ "Two 1 GiB slots"), and the slim cold boot halves at two (10.2 to 5.7 s on the development host). Two sandboxes at two plus two relays at one are six quotas on the guest's four vCPUs, against the eight the four-slot profile had; oversubscription while both render at once is what the Gateway's and frontend's two-CPU caps leave room for (§ "Process and CPU limits"). |
| `DEER_FLOW_SANDBOX_PIDS_LIMIT` | `256` | The limit bounds the host-side task count, gVisor's own threads included, not the eleven processes the slim profile shows inside. Measured (§ "Slim services profile"): 54 to 58 host tasks idle, 58 to 62 through a report render, 134 under a forty-way process fan-out inside the sandbox, which a 128 limit (the first candidate) capped exactly. 256 leaves that fan-out room while still bounding a fork bomb; the full profile idled at 198 processes inside (Chromium, Jupyter, node, supervisord), peaked at 232 in a bash-plus-browser turn and needed 384. |
| `DEER_FLOW_SANDBOX_PROXY_MEMORY` | `96m` | The sidecar's cgroup peaked at 48 MiB (process high-water mark 33 MiB) during the same turn; 96 MiB is twice that peak, with `--memory-swap` equal. |

### Slim services profile

Every sandbox this profile creates runs the image's own service switches
off, set as `sandbox.environment` in `config.yaml` and passed to `docker run`
as `-e` by the local backend (the render copies the mapping through
unchanged):

```yaml
sandbox:
  environment:
    DISABLE_BROWSER: "true"
    DISABLE_JUPYTER: "true"
    JUPYTER_POOL_SIZE: "0"
    DISABLE_CODE_SERVER: "true"
    DISABLE_VNC: "true"
    DISABLE_MCP_BROWSER: "true"
    DISABLE_NODEJS_REPL: "true"
```

The memory figure that goes with this profile, `DEER_FLOW_SANDBOX_MEMORY:
1024m` since 2026-09-17 (512 MiB from 2026-09-15 to then; § "Two 1 GiB
slots" for why), is deliberately not a `.env` key: it is one term of the
budget equality, so an operator who meets OOM kills in a sandbox does not
edit the bundle, which the next upgrade replaces; the remedies are the 8 GiB
VM class or the full-profile set below, both operator decisions recorded
here.

The harness reads these values as strings. `DISABLE_JUPYTER` turns off
JupyterLab. The Python API server reads `JUPYTER_POOL_SIZE`, so `"0"` skips
kernel prewarming at boot. The mapping is injected verbatim into a container
that runs model-authored code, and a value of the form `$NAME` is resolved
from the Gateway's own environment, which carries the tenant `.env`; never
put a credential reference here. Off: Chromium and its MCP server, VNC (with the
window manager and the CJK input method that depend on it), Jupyter,
code-server and the Node REPL, whose switch also stops its on-demand start.
Left running in the container: the sandbox API server and its nginx; the
relay is unchanged and stays where it always was, in its own sidecar. The
switches stop services, not runtimes: `node`, `npx` and `python3` with the document
libraries, which `bash` and the public skills invoke, were checked in a slim
container (`node --version && npx --version && python3 -c "import weasyprint,
matplotlib, pandas, docx, duckdb"` exits 0), and the shipped tool list is
`bash` and the file tools. A tenant returning to the full profile removes
these environment settings and raises `DEER_FLOW_SANDBOX_PIDS_LIMIT` to `"384"`;
the slot count, memory and Gateway limit are the full profile's already
(§ "Memory budget" keeps that history).

**Measured on a development host, not the tenant class.** Virtualized host,
Intel Xeon Gold 6138 at 2.0 GHz, eight vCPUs, `runsc` (systrap), the pinned
tenant image, the profile's hardening, no network, readiness polled from
inside the container against `/v1/sandbox`, memory and processes read five
seconds after readiness, every container at a 1 GiB limit and 384 pids (the
full profile's released figures; the memory a gVisor sandbox shows depends on
the limit it is given, § "Memory budget"). `scripts/measure-sandbox-boot.sh`,
below, is the script: the second slim one-CPU figure in each cell is its
first run, the rest are the same measurement by its predecessor on the same
day, 2026-09-15, when the slim profile still prewarmed one kernel:

| profile | cpus | `--memory` | ready | processes in the sandbox | idle memory |
| --- | --- | --- | --- | --- | --- |
| full | 1 | 1 GiB | 20.2 s | 31 at +5 s (198 once every service is up) | 1,209 MiB |
| slim | 1 | 1 GiB | 10.2 s, 10.8 s | 11 | 238 MiB, 226 MiB |
| full | 2 | 1 GiB | 10.8 s | 34 at +5 s | 1,363 MiB |
| slim | 2 | 1 GiB | 5.7 s | 11 | 239 MiB |

Slim at its own 512 MiB limit, same script after its clock moved to each
container's own `docker run`: ready in 12.1 and 12.5 s, 212 and 264 MiB idle,
54 host-side tasks. This host is roughly four times faster than the tenant
class at the same settings (the full profile at one CPU took 80 to 91 s
there, § "Sandbox readiness budget", on an earlier image, `runsc` release and
Docker); the slim boot on the tenant class measured about 15 s at one CPU
in the `.18` run (create 4.2 s, readiness 10.8 s) and should halve at the two
CPUs the profile gives since 2026-09-17 (§ "Two 1 GiB slots"); the readiness
budget stays at 120 as the conservative bound. The measurement to run there, from the bundle directory on
the guest, ten serial starts per cell (the script measures full containers
at 1 GiB and slim ones at the profile's limit unless `MEMORY` says
otherwise):

```sh
RUNS=10 bash scripts/measure-sandbox-boot.sh          # full and slim, one and two CPUs
PROFILES=slim CPUS=1 CONCURRENT=4 RUNS=10 bash scripts/measure-sandbox-boot.sh
```

Run it with the stack down (`docker compose --project-directory /opt/hartmesh
--env-file /srv/hartmesh/.env down`) or on a scratch guest: four measurement
containers beside a live stack and its own warm sandboxes do not fit the
6 GiB, and the figures are only comparable to the ones here without the
stack's own load.

The script reads the image and the limits from this directory's
`config.yaml` and `compose.yaml`; its knobs are `IMAGE`, `RUNTIME`,
`PROFILES`, `CPUS`, `MEMORY`, `PIDS`, `RUNS`, `CONCURRENT`, `EXEC`, `MOUNTS`,
`TIMEOUT`, `SETTLE` and `OUT` (its header documents each). It starts every
container with the profile's hardening after any `MOUNTS`, so those cannot
undo it, refuses a profile name it does not know, keeps each container until
its row is written so an OOM kill is recorded as `oom_killed` rather than as
blank figures, removes its containers on interrupt, and writes one TSV row
per container: the memory limit, time to ready from that container's own
`docker run`, processes and idle memory read `SETTLE` seconds after
readiness and before `EXEC`, the host cgroup's memory and pid peaks and OOM
kills read after `EXEC`, and `EXEC`'s duration and exit code. The bundle's
compose-run scripts are invoked with `sh`; this operator tool needs `bash`.

**Four sandboxes rendering at once, on the same development host
(2026-09-15).** History: the four-slot budget of 2026-09-15 to 2026-09-17
was only true if four slim sandboxes doing real work stayed under 512 MiB
each, and on the direct-execution path measured here they did; what the
measurement missed is under "Two 1 GiB slots". Measured with the script above at
the profile's limits (`--cpus 1`, 512 MiB, 128 pids, `runsc`), the sandbox
image built from `docker/sandbox/` at the current tree (the pinned tenant
image predates the document libraries; the next release cut moves the pin),
`CONCURRENT=4 RUNS=2`, and `EXEC` running the public `business-report` skill
end to end in every container: build from the skill's 5,000-row test workbook
(`backend/tests/skills/business_report/fixtures/example_services_export.xlsx`,
generated by the `make_example_services_export.py` beside it), then render
PDF, Word and Excel. Host cgroup figures, so gVisor's own memory and threads
are counted. The ready times in this table were taken from a clock started
after the fourth `docker run` returned (the script has since moved to one
clock per container), so they understate readiness by up to the
`docker run` latency and the spread across indices is partly probe order:

| run | ready (four at once) | render, build + three formats | `memory.peak` | `pids.peak` | OOM kills |
| --- | --- | --- | --- | --- | --- |
| 1 | 7.5, 8.1, 8.8, 10.7 s | 13.2, 13.4, 13.4, 13.4 s | 334 to 338 MiB | 58 to 62 | 0 |
| 2 | 7.6, 8.2, 10.1, 10.7 s | 12.2, 12.4, 12.6, 12.9 s | 335 to 355 MiB | 58 to 60 | 0 |

Memory after the renders was 221 to 242 MiB. The peak leaves 157 MiB of the
512 under a render heavier than the skill's small fixture (300 rows), and the
pid peak sits at a quarter of the 256 limit. This host gave each of the four
sandboxes two vCPUs where the tenant class gives one, so the concurrency
figures are the least transferable in this section. The invocation, from
the bundle directory on a guest whose skills directory carries the skill and
a workbook to build from (the recorded figures predate the `public/` seed
and were taken with `/mnt/skills/business-report/...`):

```sh
PROFILES=slim CPUS=1 CONCURRENT=4 RUNS=2 \
  MOUNTS="-v /srv/hartmesh/home/skills:/mnt/skills:ro -v /srv/hartmesh/operator/measure:/mnt/measure:ro" \
  EXEC='set -e; R=/mnt/skills/public/business-report/scripts/report.py; python3 "$R" build /mnt/measure/export.xlsx --period 2026-08 --out /tmp/r --draft 1 --bundle-id initial >/dev/null; python3 "$R" render /tmp/r/drafts/initial/r.report.json --draft 1 --bundle-id exports --to pdf,docx,xlsx >/dev/null' \
  bash scripts/measure-sandbox-boot.sh
```

Three more single-container probes at 512 MiB, slim, one CPU, same host and
script, for the two ways a sandbox has died before (§ "Memory budget"):

| probe (`EXEC`) | `memory.peak` | `pids.peak` | outcome |
| --- | --- | --- | --- |
| forty processes at once (`seq 1 40 \| xargs -P 40 -I{} python3 -c "import time; time.sleep(5)"`) | 412 MiB | 134 (at a 384 limit); at the first candidate of 128 the peak was 128, the limit itself | held; the limit is now 256 |
| a 600 MiB file written with `dd` then read, on a bind mount (`/mnt/user-data/outputs`) | 512 MiB, the limit | 54 | held, no OOM kill: file pages on a bind mount are reclaimed under pressure |
| a 200 MiB file written then read on the container's own root filesystem (`/tmp`) | 479 MiB | 50 | held; the same at 600 MiB was OOM-killed (`exit 128`), because root-filesystem writes stay in gVisor's memory. About 280 MiB is the ceiling for files a sandbox keeps outside its bind mounts |

Package installation through the proxy, the load that killed the full profile
below 1 GiB, was not re-run here (the script runs without a network); with
the slim profile idling at 226 MiB rather than the full profile's 760 MiB it is
a different case, and it is the first item for the tenant-class gate. This is
the development-host stand-in for that gate, not the gate itself: the same
invocations on the tenant VM class, with the skill at its data-disk path and
the pinned image once the next cut carries the document libraries, are what
close it.

### Two 1 GiB slots at two CPUs (2026-09-17)

The four 512 MiB slots of 2026-09-15 were sized from direct-execution
measurements (the table above: a report render peaks at 334 to 355 MiB in a
fresh container). A run on the tenant VM class (release `2.1.0+hartmesh.18`) measured the same report on the
real chat path and it did not fit: **288.8 s** at 512 MiB against **86.3 s**
at 1 GiB, with 32,856,411 file-page refaults and 125.4 GiB of block reads
in the 512 MiB run (182.7 sandbox CPU-seconds, 93 of them throttled, no OOM
kill) against 20,634 refaults and 81 MiB at 1 GiB, where the cgroup peaked at
713 MiB with no reclaim event. Standalone trials on the same guest still
rendered in 6.4 to 9.5 s at either limit, so the difference was looked for in
the chat path and found in two places, the shell session the Gateway opens
and the sandbox's own idle footprint, on the development host with this image, `runsc`, one CPU and the six switches
(`scratchpad/memx` in the session that made this change; three runs):

| measurement | value |
| --- | --- |
| `memory.current` right after readiness, before any command | 436 to 484 MiB (317 MiB when an earlier container's page cache was still charged elsewhere) |
| of which gVisor's memfd (`shmem`) | 162 MiB |
| of which the image's page cache (`active_file` + `inactive_file`) | 200 to 260 MiB |
| of which host anon (the Sentry and gofer) | 41 to 45 MiB |
| processes inside, by RSS (worst of three runs unless a range is given) | `python-server` 167 MiB, `ipykernel_launcher` 85 to 95 MiB (started by the API server regardless of `DISABLE_JUPYTER`; no sandbox provider in this harness calls it), supervisord 35, nginx 20, tmux 11, bash 12 |
| first `/v1/shell/exec` call | +100 to 114 MiB host anon over 2 to 2.7 s wall (2.0 to 2.2 CPU-seconds), never paid by `docker exec` |
| `build --render pdf,docx,xlsx` via the API at 512 MiB | 13.7 s, 25,692 refaults, 273 MB re-read, cap reached 1,717 times |
| the same at 1 GiB | 10.3 s, 928 refaults, 3.8 MB, no cap event; 6.05 of the 10.3 s throttled at one CPU |

So at 512 MiB roughly 330 to 340 MiB is unreclaimable once the shell session
is open, and the report's mapped libraries stream through what is left. On
this host that cost 1.33× against the same container at 1 GiB (13.7 s against
10.3 s) and 1.46× against `docker exec` at the same limit (13.7 s against
9.4 s). On the tenant class the same 512-against-1 GiB comparison was 3.3×
(288.8 s against 86.3 s), far more reclaim than anything reproduced here; why
it degrades that much further is not measured, and a slower disk and a guest
already near its own memory line are the untested hypotheses. The budget
follows the measured peak: 1 GiB holds 713 MiB with room. A 768 MiB limit
with a zero kernel pool still needs tenant-class measurement. Two slots at 1 GiB with their
relays put the profile back on the 5.0 GiB line exactly (§ "Memory budget"),
so **concurrency halves**: two warm sandboxes, a third acquisition evicting
the idler of the two, and with both active a third created beyond the cap
(§ "Memory budget" says what that costs). `DEER_FLOW_SANDBOX_CPUS` goes to 2
because the render is throttled at one and the slim cold boot halves.

One of the two slots is spent ahead of demand on purpose. A new chat's
sandbox is built the moment the chat opens, before the first message
(`sandbox.prewarm_claim_timeout` in `config.yaml`; § "Reading a turn's timing"
says what a prewarmed first turn looks like), because the tenant-class runs
measured the container -- 4 to 19 s to create and 5 to 10 s to answer its
readiness probe -- as the whole of the first turn's pre-model wait, paid while
the person waited for the sandbox to start. The prewarm takes a free slot or
nothing: it never evicts a parked sandbox some thread will reclaim, and one no
sandbox-backed tool call claims within about 300 s is stopped rather than
holding the slot for the 1800 s idle timeout. Only a sandbox-backed
tool call claims it, so a chat that only talks for five minutes loses its
prewarm and pays the cold start at its first tool call. So with one thread active and one chat freshly
opened, both slots are in use, and a third thread pays the same eviction it
paid before; what changes is who pays the cold start -- nobody, when the
prewarm lands -- not how many containers fit.

The measurements above included the API server's prewarmed kernel (85 to 95
MiB of RSS). A density change requires fresh tenant-class measurements with
the zero kernel pool. A third 1 GiB slot does not fit this class, and three 768 MiB
slots do not fit the 5.0 GiB line either (2880 + 3 × 864 = 5472 MiB) without
352 MiB paid elsewhere in `compose.yaml`.

### Sandbox readiness budget

A cold start is `docker run` (the two networks, the relay sidecar, then the
sandbox container) followed by the Gateway polling the new sandbox's
`/v1/sandbox` through the authenticated relay. The polling has a budget,
`sandbox.ready_timeout`, and a sandbox that has not answered `200` by the end
of it is destroyed under the ownership fences and the acquisition fails: the
turn gets an error, never a hang. Every acquisition path, synchronous or
asynchronous, enforces the same value. The harness default is 60 seconds and, until 2026-09-12, it was a
constant. This profile sets **120** in `config.yaml`.

**Why.** On the four-vCPU tenant VM class, with the released image
(`sha256:60c696...`), `runsc` release-20260831.0 (systrap) and Docker 29.8.0,
the sandbox at the released limits (`--cpus 1`, 1 GiB, 384 pids, uid 1000,
`--cap-drop=ALL`, no-new-privileges, built-in seccomp) answered `200` after
80.119 s and 91.139 s, measured from the moment `create` returned with a
three-second request timeout; changing only the CPU quota to two brought that
to 33.631 s and 37.324 s. One-CPU runs showed CPU throttling in 98 to 99 % of
sampled periods and no memory pressure, memory-limit, OOM or OOM-kill event:
the service simply progresses through its imports and session initialisation
at one CPU's pace, and the inner nginx serves once it is ready. So at the
fixed 60 every one-CPU cold start on that class was destroyed at 60 s, by
design, while a two-CPU sandbox created for the test and returned to one CPU
at readiness completed a public hello (streamed output, one model call, a
stored answer) in 46.963 s. Nothing about the model, keys, egress, runtime or
Gateway configuration was involved. These figures compared CPU quotas on one
installed runtime; they say nothing about any particular `runsc` release.
A sandbox is acquired by a turn's first
sandbox-backed tool call. A turn that calls none answers without one; a new
chat's first tool call waits out the whole cold start (80 to 91 s measured on
one CPU, 9.0 to 11.7 s on the slim profile), unless the thread's prewarm has
already started it, and a chat whose sandbox was evicted pays it again; a
reused sandbox does not.

**The setting.** `SANDBOX_READY_TIMEOUT` in the tenant `.env` overrides the
template: whole seconds, 60 to 600 inclusive, absent means 120. The floor is
the harness default (a smaller budget has never been useful on any host); the
ceiling keeps one cold start inside a single nginx `proxy_read_timeout` window
(600 s in the shipped `nginx.conf`) so the front door cannot cut off a turn
that is still waiting for its sandbox. Any other value, including `0`, refuses
to render: the Gateway does not start, the last rendered `config.yaml` stays,
and the refusal names the key and the rule. The backend validates the rendered
value again (`sandbox.ready_timeout`: finite, greater than 0, at most 3600;
zero, negative, `.inf`, `.nan`, booleans and text refuse to load). There is no
value on either side that disables the deadline. `render_config.py --check`
prints the effective value (`sandbox ready_timeout=...s`).

**What the deadline means.** It runs on a monotonic clock, so a wall-clock
step or a suspended guest neither extends nor shortens it. Every probe and
every sleep is clamped to what is left of it; on the asynchronous path each
probe is additionally bounded as a whole (httpx timeouts are per phase, and a
reply that dripped a byte at a time would never trip them). A `200` that lands
after the deadline has passed is not a success: the container is destroyed as
if it had never answered. A cancelled asynchronous acquisition (the run
middleware's lease manager shields the acquire from client disconnects and
drains it, so this is the direct-provider path) tears its container down under
the same fences before the cancellation propagates.

**A slow start before the sandbox exists.** The networks and the relay sidecar
come first, and most of their Docker commands may take 10 to 15 seconds each. On
a busy or fresh host one of them can run out of time before the sandbox container
is requested. If the Gateway can prove that attempt gone, it makes the start once
more, as long as fewer than `ready_timeout` seconds have passed since the first
attempt began. The new container then gets the whole readiness budget. A second
slow start fails the acquisition, and so does a container that was requested but
not confirmed: that request is never sent again. The Gateway log says
`was slow to start and its attempt was withdrawn; trying once more`, and the
warning before it names the step.

**Ownership during startup.** The provider used to publish ownership only
after readiness, so a starting container ran unowned for the whole budget.
On this profile ownership is in Redis (inferred from the stream bridge), and
a peer's or this instance's own reconciliation adopts an unowned container
once it has stayed unowned for one lease TTL: 30 s renewal × 4 = **120 s**,
the same as the new budget, so a longer wait would have made a starting
container adoptable mid-start (a dead warm entry when the wait then timed
out, or a container stopped underneath its own registration). Now the lease
is taken before the wait starts and renewed during it, and the container is
marked as starting in-process before `docker run`, so reconciliation defers
it and the lease renewal thread keeps it. A creator that dies mid-wait stops
renewing, its lease lapses, and after the grace a peer adopts the container
exactly as before. Every teardown on the timeout, cancellation and
registration-failure paths still claims the teardown lease first and fails
closed when a peer owns the container or the store cannot answer; where the
fences refuse, the container is left for reconciliation and the refusal is
logged (`Not destroying unready sandbox ...`), never reported as a clean stop.

**Cleanup allowance.** After the budget the fenced teardown stops the sandbox
and the sidecar (Docker's 10 s SIGKILL escalation each), removes the sidecar
and both networks; the documented allowance is **60 s** on top of the budget,
and the never-ready control in the live regression asserts it. The hard
bounds behind it are the backend's per-stop timeout (120 s, for a wedged
daemon) and 15 s per removal.

**Related deadlines, checked.** nginx proxies `/api/*` with 600 s connect,
send and read timeouts; the adoption probe `discover()` runs on a
warm container and keeps its 5 s; `idle_timeout`, the tool command timeouts
and the shutdown phases are unaffected.

**What 120 is and is not.** It is the initial candidate under evaluation,
chosen as roughly a third above the slower of the two observed one-CPU starts.
One 91-second success on one VM does not establish a fleet-wide bound.
Acceptance needs repeated cold starts on representative Intel and AMD VM
hosts, serially and with a full ceiling of sandboxes (two since 2026-09-17)
starting concurrently, each at the profile's CPU quota (two since the same
date; the one-CPU figures above are the history the budget was set against
and the budget stays until two-CPU starts are measured on the class),
recording the `create` duration
separately from the readiness poll, the sample count, every observed latency
and the margin against the effective
deadline; if the margin is inadequate the evidence is what to report, and the
budget (or the fleet's CPU allocation, a separate capacity decision) is what
changes. The live regression prints exactly those records:

```sh
cd backend && PYTHONPATH=. HARTMESH_READINESS_SAMPLES=5 \
  uv run pytest -m live tests/test_restricted_runsc_readiness_live.py -s -v
```

It needs a Docker 28+ daemon with a registered `runsc` runtime and skips
anywhere else (a skip is an unpassed gate, not a pass). It builds the released
topology from this directory's `config.yaml` and `compose.yaml` (image and
proxy digests, allowlist, limits, hardening, the slim service switches)
through the real provider, on both acquisition paths and with as many
concurrent starts as `sandbox.replicas`; it requires readiness
within the profile's own budget, resolved by the same function the Gateway
uses; on failure it prints the inner listener state and the python-server and
nginx program logs with the relay token redacted; it checks that a missing
and a wrong relay token are refused; and a never-ready control (the image with
its service port set to 1, which uid 1000 cannot bind) must fail within the
budget plus the cleanup allowance with the sandbox, sidecar and both networks
gone. A warm diagnostic sandbox or a temporary CPU increase satisfies none of
this. Changing the fleet's CPU allocation or adding a startup burst is a
separate capacity decision. Slimming is the tool-surface decision the profile
has since taken (§ "Slim services profile"), and the 80 to 91 s that set this
budget were the full profile's; the slim boot on the tenant class is the
measurement that decides whether 120 can come down.

## Memory budget

The guest has 7 GiB and no swap. The target is at least 512 MiB
`MemAvailable` during a burst of sandbox starts and a 1 GiB file operation.
The six existing services and two sandbox slots retain their 5 GiB budget.
Of the additional GiB, 832 MiB goes to local embeddings and 192 MiB stays
outside the container limits.

| Service | `mem_limit` = `memswap_limit` |
| --- | --- |
| gateway | 1088 MiB |
| frontend | 384 MiB |
| nginx | 128 MiB |
| postgres | 768 MiB |
| redis | 256 MiB (`maxmemory 128mb`, `volatile-lru`) |
| searxng | 256 MiB |
| **services on the app network** | **2880 MiB** |
| embeddings | 832 MiB |
| **all running services** | **3712 MiB** |

Equal `memswap_limit` is an assertion of intent: with no swap device it
changes nothing measurable. The services were 3072 MiB (exactly 3.0 GiB) with
the Gateway at 1536 MiB until 2026-09-06; the Gateway gave up 192 MiB so the
sandbox could go from 768 MiB to 1 GiB without moving the 5.0 GiB line (the
measurement that chose the Gateway is under "Settling the sandbox figure").
On 2026-09-15 the sandbox went from two 1 GiB full-profile slots to four
512 MiB slim ones and the Gateway paid the two extra 96 MiB relays, 1344 to
1152 MiB. On 2026-09-17 the profile returned to two slots at 1 GiB, slim
(§ "Two 1 GiB slots"), and the Gateway took those 192 MiB back. Later that
day it gave them up again, to the search service (§ "Web search"), and on
2026-09-18 a further 64 MiB to the same service after the tenant class found
it at its ceiling: 1088 MiB is 1.86 times the 586 MiB the Gateway peaked at
under the 2026-09-06 two-turn tenant-load runs and 1.90 times the 572 MiB it
peaked at on the tenant class, and leaves 502 MiB for MCP servers a tenant
adds; the datastores were left alone for the reason recorded below. The
Gateway is the donor each time because it is the one service whose limit is
set as a multiple of a measured peak rather than against an observed failure,
so what it gives up is stated headroom rather than margin of unknown size.
Moving the 5.0 GiB line instead is the operator's call, not this profile's.

An installed artifact projector, including the business report, uses one worker
per Gateway. Its wall deadline is 10 seconds, CPU allowance 8 seconds and Linux
address-space limit 256 MiB. Eight other requests can wait up to 8 seconds.
The host budgets 20 worker-seconds per rolling minute, reads up to 16 MiB of
source, accepts up to 1 MiB of output, and retains up to 64 results within
16 MiB. During a preview, allowing 288 MiB for the child, one source and the
cache leaves 214 MiB above the historical 586 MiB baseline for other processes.
These figures describe limits and a historical baseline. The release image's
actual workload peak is a separate measurement.

The original six services (2880 MiB), two 1024 MiB sandbox slots and
their two 96 MiB relays use 5120 MiB of limits. With embeddings the total
is 5952 MiB. The remaining 1216 MiB covers the guest operating system
and free memory. The slot count stays at two.
`storage-init`'s 256 MiB is outside that sum: the one-shot exits before the
Gateway starts. Its separate startup `mount-all` helper retains 128 MiB and uses
the remaining VM headroom.
`backend/tests/test_compose_profile.py` adds them up, so a limit cannot move
without a counterpart moving with it.

**Before snapshotting the data disk.** A turn's memory extraction runs behind
the turn: the conversation is handed to a buffer, a worker picks it up later,
calls a model and writes the document. So "nobody is using it" does not mean
the files have stopped moving, and a snapshot or byte-exact comparison taken
in that window catches a document mid-write. Ask first, from the guest:

```sh
curl -fsS http://localhost:2026/api/memory/writers
```

Take the snapshot when `idle` is `true`. Anything else — buffered work, a
worker still running, or a backend that cannot account for its own writers —
answers `false`, and the honest reading of `false` is "not yet", not "never".
Stopping the stack settles it too: the Gateway drains those writers inside its
shutdown budget, which is why a baseline taken *before* `docker compose down`
and compared *after* it can differ on `memory.json` with nobody having touched
it by hand.

Memory writer idleness alone does not quiesce an agent’s filesystem or a Work
attempt. Use `ai list`/`ai status` to identify current work before the maintenance
window. For a quiesced snapshot, follow § "Backup and restore": stop the stack,
confirm/remove actual container holders and run `si quiesce` before snapshotting.

**Upgrading a guest that already runs sandboxes.** `docker compose up -d`
stops the Gateway with SIGTERM and its shutdown destroys every sandbox it
owns, so the new limits and switches apply from the next acquisition. A
Gateway that was killed rather than stopped leaves its sandboxes running, and
the provider adopts survivors on restart by their labels and networks alone,
with whatever environment and cgroup they were created with: four adopted
512 MiB sandboxes from the 2026-09-15 profile, of which the two-slot ceiling
evicts one per new acquisition, leave two of them and their relays beside
the two 1 GiB slots this profile creates. The limits then add up to
**6336 MiB** before embeddings and **7168 MiB** with embeddings, leaving
no room for the operating system on a 7 GiB guest. Before bringing
up a new bundle on a guest whose Gateway did not stop cleanly, list and
remove them:

```sh
docker ps --filter name=hartmesh-space- --filter name=deer-flow-sandbox- --filter name=deer-flow-netproxy-
docker rm -f $(docker ps -q --filter name=hartmesh-space- --filter name=deer-flow-sandbox- --filter name=deer-flow-netproxy-)
```

Redis's `maxmemory` is half its cgroup on purpose: a background AOF rewrite
forks, and the parent plus the copy-on-write child must fit under the limit,
or the cgroup OOM-kills Redis (it restarts and replays the AOF, but every SSE
stream in flight drops). `volatile-lru` evicts only keys that carry a TTL; the
stream bridge's keys all do, so a key written without one is never evicted
to make room.

### Conversation title search in v2.2.0+hartmesh.65

A signed-in user searched 2,000 synthetic conversation titles through nginx.
The fixture included one additional title owned by a second user. The warm
workload alternated between an older hit, a full page of matches, a specific
title, and an empty result. The browser also opened the older conversation
from the Chats page.

| Docker run | Requests | Measured p95 | Requests over 300 ms |
| --- | ---: | ---: | ---: |
| [PR source](https://github.com/altakleos/hartmesh/actions/runs/44738777884) | 60 | 160.1 ms | 2 |
| [Release candidate](https://github.com/altakleos/hartmesh/actions/runs/44769183389) | 60 | 164.5 ms | 2 |

The acceptance limit was 300 ms at the 95th percentile of all 60 requests.
On the candidate, the two requests over 300 ms were lookups for a specific
title. They took 389.6 and 406.2 ms.
The release measurement used Gateway and frontend images built from
`edc9db0107804aae0fe418946ab036a9f3e7de19`. The Gateway had two CPUs and 1,088 MiB of memory.
PostgreSQL had 768 MiB, with synchronous commits off and a 200 ms WAL
writer delay. Both containers had zero swap allowance. Timings describe
the hosted Docker runner. Tenant hardware and workloads can differ.

### Conversation message search in v2.2.0+hartmesh.75

This release’s Compose template leaves message search off. Chats searches conversation titles. The hosted measurement exceeded chat duration during catch-up, index size, PostgreSQL memory.

The qualification loaded 800,000 visible messages across 20 accounts. The busiest account could search 2,000 conversations containing 400,000 messages. Each search p95 covers 60 warm requests through nginx. The baseline, enabled run and disabled replay used the same two images. Timings describe the hosted runner. Tenant storage, CPU contention and concurrent sandboxes can differ.

| Measurement | Limit | Observed |
| --- | ---: | ---: |
| Message search p95 | 1,000 ms | 594.963323 ms |
| Title search p95 | 300 ms | 159.102666 ms |
| Busiest account’s initial catch-up | 300 s | 118.335531 s |
| Median chat duration during catch-up / baseline | 1.10× | 1.536289× |
| Added median time to delete a 500-message conversation | 50 ms | 11.845433 ms |
| Index and table bytes / visible UTF-8 bytes | 1.30× | 1.352325× |
| Longest attempt to install either foreign key | 2.00 s | 1.757211 s |
| Peak PostgreSQL cgroup memory | 805,306,368 bytes, zero OOM events and zero restarts | 806,334,464 bytes, 0 OOM events, 0 OOM kills and 0 PostgreSQL restarts observed in the service log |

With writers holding the source tables, the event foreign-key attempt returned in 1.757211 s and the thread foreign-key attempt in 1.756937 s. On restart after each writer released its lock, installation took 0.387188 s and 0.010521 s respectively. The browser opened an older matching message with the provider enabled and returned to title search after the provider was disabled.

Measurement source `b7bc72c640a0d52bc35a8cc6dbbbed3d1b23bf66`. Running Gateway `sha256:e27eec943d62fc9c568068b323f33eb8d5c58714d88be708339c9c374feab816` from `ghcr.io/altakleos/hartmesh-backend@sha256:e27eec943d62fc9c568068b323f33eb8d5c58714d88be708339c9c374feab816`. Running frontend `sha256:cd92dd7021e38114ed3a6991df19c986d1bc4a6c7a3b06e1a2cdd8c226add6f5` from `ghcr.io/altakleos/hartmesh-frontend@sha256:cd92dd7021e38114ed3a6991df19c986d1bc4a6c7a3b06e1a2cdd8c226add6f5`. Archive SHA-256 `e25c1cdb5cad2228fe214feaf8325047449991afd29fc17222ccf4a63206c38a`. [Hosted measurement, attempt 1](https://github.com/altakleos/hartmesh/actions/runs/45080166618/attempts/1)

**Startup.** The optional provider creates its tables outside Alembic. It uses a 1.75-second PostgreSQL lock timeout and a 1.90-second deadline for each missing foreign key, with a two-second measured budget per attempt. One key references `run_events`, the other `threads_meta`. Installing either can delay Gateway startup and competing writes to its parent. Later restarts retry missing keys. Once both keys and the invalidation trigger are installed, normal startup checks the catalog. Title search stays available if the provider cannot start.

**Rollback.** Restore the previous bundle and images together. If message search was enabled, remove its plugin entry and restart every Gateway before cleanup. Version .74 returns to title search. PostgreSQL continues to cascade source-message deletions, but releasing a seat on the older Gateway leaves that person’s existing indexed words and completion markers behind. Run these statements in order against the application database during a quiet interval with conversation traffic paused. Dropping the tables takes `ACCESS EXCLUSIVE` locks on `run_events` and `threads_meta` until commit. The startup timeout does not apply to manual cleanup. The original conversations remain intact and a later enabled Gateway can rebuild the index.

```sql
DROP TABLE IF EXISTS hm_message_search_words;
DROP TABLE IF EXISTS hm_message_search_threads;
DROP FUNCTION IF EXISTS hm_message_search_forget_coverage();
```

### Preview measurements for v2.2.0+hartmesh.112

Office previews are opt-in. Two initial signed-image measurements on 2026-12-09
passed the rendering, download and recovery checks. Both exceeded the 10%
latency allowance. The table lists medians from five signed-in requests per
operation on hosted Linux.

| Attempt | Operation | Baseline | During preview work | Change |
| --- | --- | ---: | ---: | ---: |
| 1 | Chat turn | 195.507 ms | 220.974 ms | 13.03% |
| 1 | File listing | 6.687 ms | 9.551 ms | 42.84% |
| 2 | Chat turn | 186.975 ms | 232.164 ms | 24.17% |
| 2 | File listing | 6.252 ms | 8.191 ms | 31.01% |

The workbook, document and slide deck projected in 243–268 ms across the two
runs. All original downloads matched their source hashes. Each overlapping
burst completed three previews and returned nine busy responses. Browser Retry
succeeded. Peak memory went from 321.0 to 343.9 MiB in attempt 1 and from 319.1
to 345.1 MiB in attempt 2. Both increases stayed below 288 MiB. The Gateway ran
with 2 CPUs, 1088 MiB of memory, 0 MiB of swap and a 2048-process limit. The
worker deadline returned HTTP 503 after 10.04 seconds in each run and readiness
returned HTTP 200. Container-wide memory exhaustion and unbounded or
adversarial projector inputs remain outside these measurements.

Both runs used source `de318178ecd862eecb0aa8956983e148d4110970`.
The backend digest was `sha256:9d7841c56963a7687338cac75c5856806aa3346aa993e2b0e575a8fe8b294282`.
The frontend digest was `sha256:c73dd2930dded3c72843d5af1716fbefbc42a5e8fcd03e92f0a7c8bf954a2d92`.
The archive SHA-256 values were
`83bdc634da0557a8f4a2f7a80c9ba29f187d9cd5ecc3527319c55a530050e76a` for attempt 1
and `40053c145598f096f2a750005730581dfac428e3c34a9577a3b67125030974fd` for attempt 2.
[Candidate build](https://github.com/altakleos/hartmesh/actions/runs/48274213005) ·
[Attempt 1](https://github.com/altakleos/hartmesh/actions/runs/48275055680/attempts/1) ·
[Attempt 2](https://github.com/altakleos/hartmesh/actions/runs/48275055680/attempts/2)

#### Rebuilt v2.2.0+hartmesh.112 candidate

Both measurements on the rebuilt candidate passed the same rendering, original
download, worker and recovery checks. Attempt 1 exceeded both latency
allowances. Attempt 2 passed the full measurement.

| Attempt | Operation | Baseline | During preview work | Change |
| --- | --- | ---: | ---: | ---: |
| 1 | Chat turn | 239.721 ms | 269.855 ms | 12.57% |
| 1 | File listing | 7.982 ms | 8.898 ms | 11.48% |
| 2 | Chat turn | 302.672 ms | 322.468 ms | 6.54% |
| 2 | File listing | 10.031 ms | 10.507 ms | 4.75% |

The three Office files projected in 306–404 ms. The burst completed three
previews and returned nine busy responses in each attempt. Peak memory went
from 317.9 to 345.0 MiB in attempt 1 and from 316.7 to 343.5 MiB in attempt 2.
The Gateway used the same resource limits. Retry succeeded, the worker deadline
returned HTTP 503 in 10.04–10.05 seconds, and readiness returned HTTP 200.
Container-wide memory exhaustion and unbounded or adversarial projector inputs
were outside the measurement.

Both attempts used source `cb8e2be6e56cc89430604f6257d230ee9aec31cf`.
The backend digest was `sha256:da042babf64ad3cb46435cff9989f8ed64bcd560ed7f3f0bc4955e471d0a0683`.
The frontend digest was `sha256:36ed488eae475bb0d5af349b213b391381557092d5c0c270ed444e4f8a687cdd`.
The archive SHA-256 values were
`349987d305802b028c3bb483022c666890180d2387c7ce1d4f63c1dec8c3c661` for attempt 1
and `bf39c728bd29b4a8727f31097ed3120d980838dba32a38afa80df50ed0d576c4` for attempt 2.
[Candidate build](https://github.com/altakleos/hartmesh/actions/runs/48277952243) ·
[Attempt 1](https://github.com/altakleos/hartmesh/actions/runs/48281901485/attempts/1) ·
[Attempt 2](https://github.com/altakleos/hartmesh/actions/runs/48281901485/attempts/2)

### Preview measurements for v2.2.0+hartmesh.79

Office previews are opt-in. The signed-image run took place on 2026-11-24.
The signed-image measurement exceeded the 10% latency allowance for file listing.
Each row shows the median of five signed-in requests on hosted Linux.

| Operation | Baseline | During preview work | Change |
| --- | ---: | ---: | ---: |
| Chat turn | 321.910 ms | 351.523 ms | 9.20% |
| File listing | 8.433 ms | 10.874 ms | 28.94% |

The workbook, document and slide deck projected in 358, 399 and 393 ms.
All three original downloads matched their source hashes. Of 12
overlapping previews, 3 completed and 9 returned the busy response.
Browser Retry succeeded. Gateway memory peaked at 303.36 MiB before previews and
329.39 MiB after the burst, a 26.03 MiB increase against a 288 MiB allowance.
The Gateway ran with 2 CPUs, 1088 MiB of memory,
0 MiB of swap and a 2048-process limit. The worker
deadline returned HTTP 503 after 10.05 seconds while readiness
returned HTTP 200. Container-wide memory exhaustion and adversarial documents or
projectors remain outside the measured cases.

Both running images came from source `c9b1506ad7d603ad78708b66dd71da6638398802`.
The backend digest was `sha256:d78468efdc7b67aa612765654b3b6fc8c2fdf59b69ffd4216c630787dfc72bf5`.
The frontend digest was `sha256:95f91a914e99bf1d1b40d59d16b2b92bda9ce62b582009df0184143c4fb1b55a`.
The measurement archive SHA-256 was
`9d54d24d7c86a3677d99e0f3df8cd115a15e7881da9857d2497842241ec463ec`.
[Candidate build](https://github.com/altakleos/hartmesh/actions/runs/45302134786) ·
[Preview measurement, attempt 1](https://github.com/altakleos/hartmesh/actions/runs/45303897739/attempts/1)

### Preview measurements for v2.2.0+hartmesh.78

Office previews are opt-in. The signed-image measurement exceeded the 10% latency
allowance for both chat turns and file listing. Each row shows the median of five
signed-in requests on hosted Linux.

| Operation | Baseline | During preview work | Increase |
| --- | ---: | ---: | ---: |
| Chat turn | 195.494 ms | 215.389 ms | 10.18% |
| File listing | 5.745 ms | 6.686 ms | 16.37% |

The workbook, document and slide deck projected in 262, 279 and 307 ms. All three
original downloads matched their source hashes. Of 12 overlapping previews,
three completed and nine returned the busy response. Browser Retry succeeded.
Gateway memory peaked at 296.41 MiB before previews and 331.20 MiB after the
burst, a 34.79 MiB increase against a 288 MiB allowance. The Gateway ran with
two CPUs, 1088 MiB of memory, zero swap and a 2048-process limit. The ten-second
worker deadline returned HTTP 503 after 10.04 seconds while readiness returned
HTTP 200. Container-wide memory exhaustion and adversarial documents or
projectors remain outside the measured cases.

The worker startup self-test recorded the time to load each Office projector
and the worker process’s peak resident memory at that point.

| Projector | Load time | Peak resident memory |
| --- | ---: | ---: |
| Workbook | 0.263 s | 26,272 KiB |
| Document | 0.266 s | 26,280 KiB |
| Slide deck | 0.255 s | 25,800 KiB |

The signed backend image also passed a separate shared-formula workbook check.
The installed Office preview package reported version 0.1.1 and rendered the
adjusted formulas, saved zero and saved empty text. The workbook fixture SHA-256
was `f585c585be97e95c145f1935f12a7b293e979bd37b833f10154776620299d7cc`.

Both running images came from source `b72c678e4f1d68cc1b3ab60a91ad153ea032ec82`.
The backend digest was `sha256:b9c5ec09c8818f33e92147b783e1500358d5c3d360bc1b3d3e91e30cde9f9b4e`.
The frontend digest was `sha256:5764720e4dbba0bfcaec19ae36de24884d84debf16d0b70ec527c2792d3aea54`.
The measurement archive SHA-256 was
`c91ebd1e7a7394ef2f5d2662c546fb0c404484779c7dd5c233e2f4a5e642d880`.
[Candidate build](https://github.com/altakleos/hartmesh/actions/runs/45159862748) ·
[Preview measurement, attempt 1](https://github.com/altakleos/hartmesh/actions/runs/45161922982/attempts/1)

### Preview measurements for v2.2.0+hartmesh.64

Office previews stay off in this profile. On the release images, file listing
exceeded the 10% latency allowance while preview work was running.
Each row gives the median of five signed-in requests on hosted Linux.

| Operation | Baseline | During preview work | Increase |
| --- | ---: | ---: | ---: |
| Chat turn | 220.975 ms | 240.498 ms | 8.83% |
| File listing | 6.618 ms | 8.401 ms | 26.96% |

The Gateway ran with two CPUs, 1088 MiB, zero swap and a 2048-process limit.
Its cgroup memory peak was 294.70 MiB after warmup and before the first
preview, and 321.34 MiB after the burst. The baseline plus the 288 MiB
allowance was 582.70 MiB. The worker loaded all five tested projectors,
including the source-only business report. The report rendered successfully.
The root-launched worker also processed a report after dropping privileges.

With the optional Office package active in the measurement, the workbook,
document and slide deck projected in 290, 312 and 303 ms, respectively. Each
rendered its expected content and omission notice. All three original downloads
matched their source hashes. Of twelve overlapping previews, three completed
and nine received the typed busy response. File listing overlapped a live
worker in each trial. Readiness returned 200, and Retry opened the report.

The child refused a single zero-access address-space reservation at its
256 MiB limit. A finite 11-second callback hit the ten-second deadline and
returned 503 after 10.04 seconds while the Gateway stayed ready. The run
did not establish kernel victim selection during container-wide memory
exhaustion or behavior across adversarial documents and projectors.

The [five-image build](https://github.com/altakleos/hartmesh/actions/runs/44724278939)
and [measurement, attempt 1](https://github.com/altakleos/hartmesh/actions/runs/44724994042)
used commit `155e356a2bd81b87de86ab995a2ae97b19002337`. The workflow
verified signed candidate provenance and checked the running image IDs.
The backend digest was
`sha256:72fb0ce658aa4e044a2658f9b3b91cd17c7133ba552435834c74711ed593b365`
and the frontend digest was
`sha256:f3fba9ebdb75f0d0e716d38d2c234c61e8df038941525fbc3e125179400258b7`.
The run artifact retains each timing, process observations, source and download
hashes, and screenshots.

### Process and CPU limits

| Service | `pids_limit` | `cpus` |
| --- | --- | --- |
| gateway | 2048 | 2 |
| frontend | 512 | 2 |
| nginx | 256 | scheduler |
| postgres | 512 | scheduler |
| redis | 128 | scheduler |
| searxng | 128 | scheduler |

Memory is what the budget bounds; these bound availability. Without them a
runaway MCP server the Gateway spawns in its own container (`npx`, `uvx`) or
a Next.js fault could take every pid and every core of the four-vCPU guest
from the sandboxes, which are the only other bounded processes. The Gateway
and frontend caps of two vCPUs keep the sandboxes' `--cpus 2` shares under
contention; nginx and the datastores are small enough to leave to the
scheduler. Two sandboxes at two CPUs and two relays at one are six quotas on
four vCPUs (the four-slot profile had eight), with the Gateway's and the
frontend's two each on top: while both sandboxes render or boot at once the
guest is oversubscribed for seconds, which is what the readiness budget is
for; at steady state a sandbox that is rendering wants about 1.6 CPUs for
seconds (§ "Two 1 GiB slots") and an idle one needs none.

Under `allowlist` each concurrent sandbox costs its 1 GiB plus its proxy's
limit (96 MiB, from the measurement above; the backend's own default is
256 MiB). The concurrent-sandbox ceiling is therefore **2**
(`sandbox.replicas: 2` in both modes, one budget, one gate, one behaviour):
2880 + 2 × (1024 + 96) = 5120 MiB, **exactly** the 5.0 GiB line with nothing
to spare, against 6240 MiB for three. `open` mode carries no proxy and still
does not fit three (2880 + 3 × 1024 = 5952 MiB > 5120), so the ceiling is 2
in both modes. A third concurrent sandbox is the 8 GiB VM class, or the
3 × 768 MiB candidate named under "Two 1 GiB slots" once it is qualified: an
operator change, not a profile change. Because the total sits on the line,
the next increase to any limit in `compose.yaml` has to be paid for by a
decrease somewhere else in it; `backend/tests/test_compose_profile.py`
asserts the equality, not just the bound.

`replicas` is a **hard budget** with **LRU eviction of warm sandboxes** in
front of it: a third acquisition first evicts the least-recently-used sandbox
that no thread is using, which is what keeps the count at two while at least
one slot is idle and is what every saturation event in operator qualification
has taken so far. With both slots in active use there is nothing to evict,
and the acquisition then waits up to `SANDBOX_CAPACITY_WAIT_TIMEOUT` seconds
(default 5, the overlap at the edges of two turns) and is otherwise refused
with a retryable capacity outcome. The slot is reserved before any container
work and released only once the container, its sidecar and its networks are
confirmed absent, so concurrent acquisitions cannot each take the last slot.

A synth sandbox and its relay take one of these same two slots. To change how
many runs can share that sandbox, set `SANDBOX_MAX_RUNS_PER_SYNTH_SANDBOX` in
the installation's `.env`, then run `hm up -d --wait gateway` to recreate the Gateway
with the new environment. Removing the key restores the default of two.
An invalid value stops startup. The bundle reserves nine persistent shell
sessions per run with a minimum of ten per sandbox and a maximum of
2,147,483,647. A higher count gives each run less headroom within the same
memory and CPU limits. Check peak usage under representative load.
Startup keeps an otherwise compatible sandbox with enough sessions and
retires an undersized one when idle. A lower run limit applies immediately
after restart even when the existing sandbox has more sessions.

Work attempts are globally limited to one while replies may share a sandbox.
Scheduled tasks share these two slots and add no container and no limit to the
budget: `scheduler.max_concurrent_runs` is 1, so unattended work holds at most
one of them (§ "Scheduled tasks" says what that does and does not leave a
person). A scheduled run is one more run in the Gateway process, at most one
at a time; the Gateway's own limit was measured under interactive load and has
not been measured separately under scheduled work.

That is a change of kind, and the reason for it is the arithmetic above: a
third container (1024 + 96 MiB of limit) already exceeds the 1024 MiB the line
leaves unallocated, so three concurrently active people would put 6240 MiB of
limits against 6144 MiB of RAM (the four-slot profile reached that point at
five to six). Nothing then bounds them but the guest's own memory, and the
victim of an OOM kill is whatever the kernel scores highest rather than the
sandbox that overshot. Until 2026-09-22 `replicas` was a soft maximum: the
provider logged `All 2 replica slots are in active use; creating sandbox ...
beyond the soft limit` and created the third anyway, and nothing refused a
fourth.

A refusal is customer-visible and deliberately so. On this profile a turn
asks for its sandbox at its first sandbox-backed tool call, so the refusal is
raised from inside that call and reaches the model, which is told the
workspace is running as much sandboxed work as it has room for and to finish
with what it has rather than call the tool again. The turn still ends
`success`, and its run records `sandbox_capacity_exceeded` as its stop reason
when the lead agent's tool call was refused and none of the lead agent's later
calls in the turn got a sandbox. A delegated task is apart both ways: a refusal
inside it is reported in that task's result (§ "Reading a turn's timing"), and
a sandbox it gets later does not clear the lead agent's refusal. Nothing retries that turn. A message queued during
it is not sent on its own; it waits to be sent again. A scheduled task's
occurrence with that stop reason is recorded as failed, since nobody reads an
unattended answer. A turn that calls no sandbox-backed tool (a plain chat, or one that
only asks a clarifying question) never acquires, waits for or evicts a
sandbox, and answers while both slots are busy. Stop during the wait ends it
at once and the turn is recorded as cancelled, holding no slot. Stop while a
container the turn started is still booting ends the turn within seconds too:
it is torn down at its next readiness probe instead of after `ready_timeout`
(the `docker run` and the teardown still take their few seconds), and its slot
is free when the turn ends. A turn waiting on the chat's prewarm build is the
exception: Stop waits for that build, which the chat keeps. The control UI
is unaffected; nothing queues behind the budget. Eviction is
customer-visible too: a thread whose sandbox was evicted
gets a fresh one at its next sandbox-backed tool call (its files persist under
`home/`, and that call waits a cold start; a plain reply does not).
`idle_timeout: 1800` keeps an idle sandbox warm for thirty minutes (only a
sandbox-backed tool call refreshes that clock, so a long stretch of plain chat
can let it lapse): the budget
reserves every slot whether or not it is used, and a cold start of the
sandbox image under gVisor takes tens of seconds, so idle slots are kept
rather than freed; eviction still reclaims one when a third thread needs it.

**History: the full services profile.** Everything from here to the end of
"Settling the sandbox figure" was measured with every service in the image
running (Chromium, Jupyter, VNC, code-server, the Node REPL), which the
profile no longer does by default (§ "Slim services profile"). The figures
stay because they are the ones a tenant that turns the browser back on
returns to, and because the Gateway and frontend measurements below are
still the basis of those two limits.

The design's 640 MiB was already tight for the fork's sandbox image under
`runc`, where the idle container sat at about 600 MiB of its 640 MiB cgroup
limit with reclaim active (`memory.events` `max` counting up) and no OOM kill
through the measured turn. Neither figure is the backend's default (`2g`), so
every per-sandbox limit is set explicitly; inheriting the backend defaults
would give a tenant 2 GiB sandboxes and an OOM-killed guest.

**Under gVisor the design's 640 MiB does not hold.** The Sentry keeps the
guest's file cache in its own memory, which the host cannot reclaim, so the
cgroup fills to whatever limit it is given and the excess is an OOM kill of the
whole sandbox rather than a slow page cache. Measured with the profile's exact
flags on `runsc` (systrap): at 640 MiB the sandbox reached its API and a
working browser but was OOM-killed (`exit 137`, `OOMKilled=true`) during its
first load round (a shell session plus one package download); at 768 MiB and
at 1 GiB the same load ran twice with no OOM kill. The operator therefore
chose 768 MiB for `compose.yaml`: the smallest measured value that holds, and
the largest the budget allows, since 1 GiB with two sandboxes and two proxies
would be 3072 + 2 × (1024 + 96) = 5312 MiB, over the 5.0 GiB line. gVisor
start-up is also slower: the API answered after 53 to 59
seconds and the image's browser supervisor, which restarts Chromium when its
CDP port is not up within 30 seconds, needed one or two restarts before
reporting `Chromium ready`; expect 75 to 80 seconds to a working browser.

**Re-measured through the provider path on 2026-09-06, the 768 MiB figure does
not hold.** The standalone runs above created the sandbox with a bare `docker
run`; the re-measurement used the real `create` (per-sandbox networks, proxy
sidecar, relay, hosts entry) with the `2.1.0+hartmesh.6` images and the
profile's exact flags, the same two load rounds (a package download through
the proxy, allowed and denied fetches, a browser screenshot), sampling the
cgroup every three seconds:

| `--memory` | idle after readiness | outcome |
| --- | --- | --- |
| 768 MiB | 762 MiB (at the ceiling) | OOM-killed within 30 s of the first package download, **2 of 2 runs** |
| 896 MiB | 829 to 839 MiB | survived both rounds once; OOM-killed in the second round once (**1 of 2**) |
| 1 GiB | 859 MiB | survived both rounds (1 of 1 here, plus the earlier run; then 20 of 20 created by the Gateway itself under "Settling the sandbox figure") |

The Sentry fills whatever limit it is given (`memory.peak` equals the limit at
every size) and reclaims under pressure (`memory.events max` counted 2433
reclaims in the 896 MiB run that survived, 293 at 1 GiB); below about 1 GiB
that reclaim loses to a package download often enough to kill the sandbox.
The only value that held in every provider-driven run is 1 GiB, which the
budget does not fit at two sandboxes: 3072 + 2 × (1024 + 96) = 5312 MiB,
192 MiB over the 5.0 GiB line. The choices were the operator's: trim 192 MiB
from the five services, run one sandbox at 1 GiB, or move the class to
8 GiB. The operator chose the trim, keeping the ceiling at 2 and the class at
6 GiB; which service pays is settled by the measurement that follows.

### Settling the sandbox figure (2026-09-06, P-s)

`compose.yaml` then said 1 GiB for the sandbox and **1344 MiB for the Gateway**
(1536 less the 192 MiB; from 2026-09-15 it said 512 MiB and 1152 MiB, and since
2026-09-17 it says 1024 MiB and, with the search service added the same day,
1152 MiB, § "Memory budget"). Which limit gave up the memory was decided by
measuring the trimmed services the way the sandbox should have been measured
the first time: the whole profile running under Compose on a host with
`runsc` (release-20260817.0, systrap; Docker Engine 28.4.0, Compose v2.39.4),
the `2.1.0+hartmesh.6` images, a tenant `.env` and data disk laid out as the
golden image does, and agent turns driven through nginx exactly as a browser
drives them. The model was a stub OpenAI-compatible server reached through
`OPENAI_BASE_URL` in the tenant `.env` (a provider variable the Gateway
already passes through; nothing in the profile changed for it), scripted so
that every turn makes two `bash` calls in the sandbox (a `pip download`
through the proxy, then a CPU-bound Python one-liner) and a `present_files`
call before its answer, so each run passes the fork's delivery verification.
Each load run was 3 or 4 rounds of 2 concurrent turns on fresh threads (with
`replicas: 2` every round after the first evicts both sandboxes and creates
two more), two 16 MiB uploads between rounds, and 12 or 24 web workers
fetching the frontend's pages and the Gateway's thread search and message
endpoints without pause. Every service cgroup was sampled every three
seconds; the figures below are `memory.peak`, and "reclaims" is the `max`
counter of `memory.events`.

| trim tried | service | idle | peak | reclaims / OOM kills | outcome |
| --- | --- | --- | --- | --- | --- |
| gateway 1408, frontend 320 (the aside above) | gateway | 509 MiB | 532 MiB | 0 / 0 | held, 2.6× headroom |
| | frontend | 202 MiB | 272 MiB | 0 / 0 | held, but 1.18× headroom: **put back** |
| gateway 1344, frontend 384, run 1 (fresh containers, 3 rounds, 12 workers) | gateway | 256 MiB at start | 416 MiB | 0 / 0 | held |
| | frontend | 85 MiB at start | 156 MiB | 0 / 0 | held |
| gateway 1344, frontend 384, run 2 (same containers warm, 4 rounds, 24 workers) | gateway | | 586 MiB | 0 / 0 | held, 2.3× headroom |
| | frontend | | 178 MiB | 0 / 0 | held, 2.2× headroom |
| | nginx | 11 MiB | 19 MiB | 0 / 0 | untouched |
| | postgres | 195 MiB | 257 MiB | 0 / 0 | untouched |
| | redis | 34 MiB | 39 MiB | 0 / 0 | untouched |

The frontend trim was rejected by its own measurement, not by the arithmetic:
under 12 concurrent page loads its cgroup reached 272 MiB, and Node 22 in the
image sizes its default V8 heap limit at 259 MiB whether the cgroup is 320 or
384 MiB, so a 320 MiB limit would leave about 60 MiB for everything the
process holds outside that heap. At 384 MiB the same load peaked at 178 MiB.
The Gateway carried the whole 192 MiB because it was then the only service
with more than twice its measured peak after the trim: 586 MiB at the
end of the second, heavier run (14 of 14 turns succeeded, 14 uploads, 11.5
thousand page loads, 23 thousand API reads; one upload during the final
eviction answered `504` from nginx and the upload after it succeeded, a
latency observation, not a memory one). Its earlier 1536 MiB was headroom for MCP
servers the Gateway spawns in its own container (`npx`, `uvx`); none is
configured by default, and 758 MiB of spare remained at the time for those a
tenant adds (566 MiB since 2026-09-15, briefly 758 MiB on 2026-09-17 before
the search service took the difference, § "Memory budget").
The datastores were not touched: the brief's own reasoning, that a Redis or
PostgreSQL OOM loses work in flight and drags derived figures with it, holds,
and neither was near its limit. The proxy sidecar keeps 96 MiB: one of the 20
sidecars in these runs peaked at 57 MiB, above the 48 MiB the earlier turn
measured, so 96 is now 1.7× rather than 2×.

The sandbox figure is confirmed from the Gateway's side as well: the same runs
created 20 sandboxes at 1 GiB through the real acquisition path (`docker
inspect`: `Runtime=runsc`, `Memory=MemorySwap=1 GiB`, `NanoCpus=1`,
`PidsLimit=384`, `User=1000:1000`, `CapDrop=[ALL]`), each ran the package
download and the Python step, and **20 of 20 survived**: `memory.peak` between
907 MiB and 1024 MiB, reclaims from 0 to 9134, no OOM kill in any of them
(`memory.events` `oom_kill 0`). The allowlist proxy also refused one
`CONNECT redirector.gvt1.com:443` per sandbox, Chromium's component updater
inside the image reaching for Google, recorded on each run as an
`egress.blocked` diagnostic; that is the standing list doing its job.

Every Telegram bot is polled inside the Gateway's own limit; the default of 100
bots fits it, and raising `HARTMESH_TELEGRAM_MAX_BOTS` spends the Gateway's
margin. Files that bots receive and send pass through the Gateway's memory, at
most 200 MB at once over every bot (`telegram_bots.files.in_memory_max_bytes` in
the bundle's `config.yaml`); a file that does not fit waits.



## Download all my data

Any signed-in person can download all of their own work from the web app's
account menu, _Settings and more_ → _Download all my data_
(`POST /api/account/export`). The dialog follows it while it is prepared and
links each part. The download covers every conversation as the
page shows it, every file in its uploads, outputs and workspace, their own
files and skills, their memory, their schedules and their custom agents, and
their Telegram settings, their bots without tokens and what they did from
Telegram (`telegram.json`).

A correction keeps up to five previous versions of a fact in the database,
with the source of each, the editor and the time of the change. The archive separates
the main chat, custom agents and personal memories with synths. Deleting a
fact removes its texts and origins. Only the request and deletion times remain
for this purpose. The chat keeps the messages and replies. Earlier checkpoints
can still contain the memory the model received at the time.

Nobody can export someone else's: the routes act only for the session that
calls them, so neither an administrator nor a personal access token can reach
another person's.

It is prepared on the data disk, under the Gateway's `exports/` directory,
before it is downloaded. The profile runs the defaults below, and no `.env`
key changes them:
- **Free space.** It is refused, with nothing written, when it would leave the
  disk less than 1 GiB (`account_export.min_free_bytes`) after what other
  exports still have to write. If the disk fills while it runs, it stops and
  is removed.
- **Parts.** Past 2 GiB (`account_export.part_bytes`), the download comes as
  numbered parts. A single file larger than that is a part of its own.
- **Deletion.** The export is deleted ten minutes after every part has been
  downloaded (a part can be downloaded again until then), or once an hour
  passes with no part downloading (`account_export.expires_after_seconds`).
  Anything left there is deleted when the Gateway stops or next starts, and a
  person turned off loses theirs.
- **Load.** One export per person at a time, and at most two
  (`account_export.max_concurrent`) being prepared at once.

An export needs as much free space as the person's data until it is
downloaded or expires, so an account larger than the free space minus 1 GiB
cannot be exported until the data disk grows. The logs say when one starts and
finishes, with its counts and size, and never a title or a file name.

## Scheduled tasks

Set `HARTMESH_ACTIVE_SCHEDULED_TASKS_PER_USER` in the tenant `.env` to limit
how many enabled and running tasks one person can have. It defaults to 20 and
accepts whole numbers from 1 to 100. The rendered setting is
`scheduler.max_active_tasks_per_user`. Existing tasks keep running when you
lower the limit. The new value applies when the Gateway starts.

The profile ships with the scheduler on. It was off only because the template
declared no `scheduler:` block, so `scheduler.enabled` took its `false`
default. The Gateway re-renders the tenant's own `config.yaml` from the bundle
at every start, so the bundle is the only place the setting is turned on or off:
a change in the tenant's copy has no effect, and there is no `.env` key for it.
The scheduled-tasks page shows a notice when no scheduler is running (turned
off in configuration, turned on but stopped, or none at all) and tells the
person that saved times will not arrive on their own; while one is running it
shows nothing (`GET /api/scheduler` names the state). The levers a person or
the deployer has beside the bundle are pausing or deleting a schedule and
`accounts disable`, which holds a person's schedules.

Nobody watches a scheduled run, and the two 1 GiB sandbox slots are the
tenant's whole hard budget, so each value is a choice:

| Setting | Value | Why |
| --- | --- | --- |
| `scheduler.max_concurrent_runs` | 1 | `sandbox.replicas` minus one: the scheduler never holds both slots. |
| `scheduler.max_run_seconds` | 900 | Longer than a cold sandbox (80 to 91 s measured) and a report build, which has not been measured under a scheduled run; short enough that a run that never finishes frees the slot. |
| `scheduler.synth_max_run_seconds` | 3600 | The same bound for work a scheduled task starts on a synth, which does more than answer one question. It holds the one place for scheduled runs meanwhile. Work a person starts or resumes has no bound. Without this setting, work of a synth that a scheduled task starts has no limit either; `max_run_seconds` does not apply to it. |
| `scheduler.queue_timeout_seconds` | 14400 | Four full-length pieces of synth work: how long an occurrence may wait behind the run ahead of it, counted from when it was admitted. One value for every scheduled task, so a task without a synth waits up to four hours, too. |
| `scheduler.recursion_limit` | 1000 (unchanged) | A scheduled run does the work a person would ask for. The lead-agent graph spends about 11 steps a model turn (counted with a scripted model), so a run ends near 90 turns, before the 500-turn execution budget. A run of a synth's task has the same limit, with or without a scheduler; a synth's task that reaches it stays open and its page says so. |

`backend/tests/test_compose_profile.py` pins these, and derives the first from
the replicas. `recursion_limit` reaches the run through the launch intent; a run
launched through the API without one gets the Gateway default of 100 steps, about
nine turns.

**Two occurrences due together.** Each 5 s poll admits at most one due task
(oldest first), and only one scheduled run executes at a time. A scheduled run
takes a sandbox slot at its first sandbox call and keeps it until the run ends,
so the second occurrence waits, durably, as `queued`, and launches on a later
poll once the first has ended. If it is still waiting when `queue_timeout_seconds`
have passed since it was admitted, it ends `failed` with
`scheduled task queue wait timeout exceeded`.

**A person's turn while a scheduled run holds a slot.** The scheduler never holds
both slots, so a person's turn finds one it can take. That is all the profile
promises. Two slots are two slots: while a scheduled run and one person's turn
hold both, a second person's sandbox turn waits `SANDBOX_CAPACITY_WAIT_TIMEOUT`
and is refused, as it is between two people, and it is refused for as long as
the scheduled run lasts (up to `max_run_seconds`, or `synth_max_run_seconds` for
work of a synth). A scheduled run's new sandbox
can also evict a person's idle warm sandbox, so that person's next turn pays a
cold start (80 to 91 s measured). Scheduled work at round times (a Monday 09:00
review) overlaps with people opening the app. With room for two scheduled runs
at once (`max_concurrent_runs` 2), two runs hold both slots and a person's turn
is refused after the wait.

**A scheduled occurrence that cannot get a slot.** With both slots held by
people, its first sandbox call waits and is refused. The occurrence ends `failed`
and says `no sandbox was free when the task ran, so its tools did not run`, on
the task's *Last error* and on the run's row. It starts no third container, and
it is not retried: the next occurrence is the next attempt. An occurrence
finished after a Gateway restart, or after its completion was missed, reads
its run the same way.
`backend/tests/test_scheduled_capacity_admission.py` shows this, and a
guard-capped run, through the provider's admission, the worker and the scheduler.

The task owner sees failures and automatic pauses in the open web workspace.
The notice links to the task, and opening it or dismissing it clears the notice
on other browsers. The task's *Last error* and run history explain what happened.

| Bound | Ends as | The page says |
| --- | --- | --- |
| Wall time, `max_run_seconds` | occurrence `failed`; the run is asked to stop and ends `interrupted` when the Stop lands | The task exceeded its time limit. Try a shorter task. |
| Wall time of a synth's work, `synth_max_run_seconds` | the work is asked to stop; the occurrence ends `failed` when it has | It took too long, with the longest time a scheduled task may take. |
| Step limit, `recursion_limit` | occurrence `failed`; run `error`, `stop_reason: recursion_capped` | `the task used up the number of steps it is allowed, so it stopped before it finished` |
| A guard (`loop_capped`, `token_capped`, and the like) | occurrence `failed`; run `success` with that `stop_reason` | words about the limit, never the code |
| No sandbox free | occurrence `failed`; run `success`, `stop_reason: sandbox_capacity_exceeded` | `no sandbox was free when the task ran, so its tools did not run` |
| Waiting behind the run ahead, `queue_timeout_seconds` | occurrence `failed`, no run | The task waited too long to start. Try again later. |

For a task without a synth, the wall-time bound ends the occurrence first and
then asks the run to stop, once; the occurrence is `failed` whether or not the run stops. The bound is
measured from when the run started, so a poll can end it up to 5 s late. After a
Stop the scheduler launches nothing until the stopped run's worker has finished,
for up to two minutes, because the run keeps its sandbox until then. A person's
own Stop still ends the occurrence `interrupted`.

**When the scheduler starts.** There is no misfire grace. On the first poll after
a start, every enabled schedule whose next time has already passed runs once,
oldest due first, one at a time: a recurring schedule runs once however many
times it missed, and a one-time schedule whose time has passed runs then, late.
Schedules saved while scheduling was off, and any that came due while the
Gateway was restarting, are in that set. An occurrence still waiting after
`queue_timeout_seconds` fails as above, and a one-time task then ends `failed`.
A paused schedule does not run. Each run uses the task's current prompt, as the
person who saved it, and spends the tenant's model budget; a schedule a person
does not want to run is paused or deleted before the start.

**Disable, enable and role limits with the scheduler running.** They are
exercised against the running scheduler
(`backend/tests/test_scheduler_on_disable_and_role_limit.py`):

- `disable` holds the person's active schedules; a held schedule is not
  claimed at its next due time, and it stays held after `enable`. `enable
  --restore-held` turns back on exactly what the last `disable` held, and it
  runs at its next due time.
- An occurrence the scheduler claimed just before the disable is refused at
  launch: it ends `failed`, creates no run (no model call, no sandbox) and is
  not retried. One waiting in the queue behind a running occurrence is ended
  `interrupted` by the disable and never launches.
- A demoted administrator's scheduled task runs as `user`: `limit-role` holds
  the identity at `user` and the scheduled launch resolves the owner's role at
  the launch.

**What is controlled, and what still depends on the model or provider.**
Controlled: how many scheduled runs execute at once, that they never hold both
slots, the wall-clock and step bounds, and how each ends. Not controlled:
whether a run finishes its task inside those bounds, how many model turns a real
task takes, the answer, or a person's turn being refused while a scheduled run
and another person hold the slots. The single slot is workspace-wide (no
per-person cap or minimum interval), and *Trigger now* is subject to the same
one-at-a-time budget and shows `queued` while it waits. Not measured: an
unattended run against the tenant's own model route on a leased guest, and the
Gateway's memory under scheduled work.

A synth's task without a set time is separate from the scheduled queue. A scheduled run and a Work
attempt can occupy both sandbox slots; scheduler concurrency does not count Work.

## Storage and agents

An absent key means its default. With all six storage keys absent, Compose
prepares 21 slots of 1 GiB: ten user slots, ten synth slots and one company
slot. This reserves 21 GiB plus the disk headroom below. The company may have
up to ten synths, and each person may own up to five. Preparing slots creates
no synth. There is no key that turns storage off. To offer no synths, set
`HARTMESH_SYNTHS=0`; personal and company files remain enabled. Complete the
shared-mount and disk preflight before the first start or upgrade.

A **Space** is a fixed-capacity ext4 filesystem inside a fully allocated image
on the data disk. A **slot** is a prepared filesystem, assigned or free, with
kind `user`, `synth` or `company`. The **pool** holds the slots at
`/srv/hartmesh/spaces`. A **synth** is a persistent AI agent with a name,
instructions, one memory and a Space of its own. Anybody at the customer can create
one and becomes its owner. When creating it, the person chooses between a
private synth, which only they can ever use, and a shared synth, which they
share with colleagues; the choice cannot be changed later. Its Space holds its
library, which everyone it is shared with can read, and one working folder for
each conversation, which only the people in that conversation can open.

**Qualification and operator hold.** With managed storage enabled, the Gateway
keeps execution closed until it has reconciled durable run ownership, retained
sandbox attachments and the complete Docker resource census. A proxy or
network with no sandbox does not keep it closed: the census at Gateway start
removes it and logs what it found, unless a pending record or a sandbox
claim still names it. A pending record refuses only its account. Other
unknown containers or paired networks do keep it closed, as does a set that
could hold storage. Recovery of
original resident resources uses retained immutable identities and preserves
live foreign leases; other unknown resources and unconfirmed cleanup remain charged.
The existing maintenance task retries qualification every 60 seconds, and sooner
while a sandbox it left pending is keeping execution closed: after 5 seconds,
then 10, 20 and 40.
Creating `/srv/hartmesh/operator/agents-hold` refuses new synth execution and
causes maintenance to contain locally owned sandboxes. A foreign Gateway's
live lease remains protected. Remove the file to lift the hold; qualification
must still succeed before execution resumes. The directory can be overridden
with `HARTMESH_OPERATOR_DIR` in deployments that configure another operator
path.

Examples use these shell functions, defined in the operator's shell:

```bash
hm() { docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env "$@"; }
si() { hm run --rm -T storage-init "$@"; }
ai() { hm exec -T gateway sh -c 'cd /app/backend && exec setpriv --reuid=1000 --regid=1000 --groups="$(stat -c %g /var/run/docker.sock)" --inh-caps=-all --no-new-privs env HOME=/tmp/gateway-home DOCKER_CONFIG=/tmp/gateway-home/.docker PYTHONPATH=. uv run --no-sync python -m app.gateway.agent_instances "$@"' agent_instances "$@"; }
accounts() { hm exec -T --user 1000:1000 --workdir /app/backend -e PYTHONPATH=. gateway /app/backend/.venv/bin/python -m app.gateway.auth.accounts "$@"; }
```

`ai` enters through the container’s root only to perform the entrypoint’s
privilege drop: uid 1000, gid 1000, the Docker socket’s actual group, no inherited
capabilities and `no_new_privs`. The account helper does not need Docker access;
its explicit uid/gid and image environment remain as shown. `-T` keeps JSON output
usable through pipes. `uv run --no-sync` uses the image environment without an
installation.

Supply `HARTMESH_PROVIDER_KEYS_SECRET` in the command environment for `hm up`
when provider keys have been stored through the product (§ "Provider keys in
the product").

### What the profile prepares

The data disk must be a shared mount before starting this profile, including
when the storage keys are absent. Both the one-shot and Gateway use an `rslave`
bind so mounts made in the host namespace become visible inside the containers.
Check before `up`:

```bash
findmnt -no TARGET,PROPAGATION --target /srv/hartmesh
findmnt -no PROPAGATION --target /srv/hartmesh
```

The propagation must be `shared`. If it is not, an administrator runs
`mount --make-shared /srv/hartmesh` on the VM and adds `shared` to the data disk's
mount options in `/etc/fstab` so the setting survives a reboot. If `findmnt`
names a different mount target, use that target for the remedy. An unshared
mount causes Docker to refuse the bind before the Gateway starts; skipping the
one-shot does not bypass the Gateway's identical requirement.

Storage preparation also needs these host checks:

```bash
findmnt -no FSTYPE --target /srv/hartmesh  # ext4
ls -l /dev/loop-control                  # character device
uname -r                                # Linux 6.0 or later
command -v mkfs.ext4 e2fsck resize2fs losetup mount umount findmnt fallocate
```

The final line must find eight tools from `util-linux` and `e2fsprogs`.
The slot verifier requires filesystem identity support from Linux 6.0 or later.
Missing storage prerequisites leave storage unavailable; they do not replace
the configured backing with an ordinary directory.

The one-shot checks the complete missing plan, prepares slots
one at a time in company/user/synth order, mounts existing slots,
and updates its fstab block. The Gateway verifies the inventory and backing,
then probes whether Docker sees the same bytes. It creates the company Space
and assigns one User Space per eligible account. Startup and each 60-second
maintenance pass attempt released-account reclamation, missing assignments and
company grants, then interrupted-operation settlement. A failed or uncertain
operation remains pending; the interval is not a completion guarantee.

My Files and Projects are `data/files` and `data/projects` of that person's
Space. Every chat uses `data/conversations/<thread>` for its working directory,
uploads, outputs and ACP workspace. Shared is `data/shared` of the company
Space; its `data/projects` is reserved and empty. Each member has READ/EXPORT
on Shared, while the Gateway writes publications and removals in that member's
name. Company custody itself grants no access.

An ordinary chat binds its own workspace/uploads/outputs and My Files read-write,
the company Shared folder read-only, and its ACP workspace read-only. The Gateway
verifies the backing and current roles before creation and reuse; labels
`hartmesh.storage.space.<slot>` record each mounted Space. These chat binds have
no storage attachment row. An unavailable User Space permits mountless text chat
with no personal or Shared bind and no legacy-folder fallback. An unavailable
company Space omits Shared while personal files remain usable. First-party file
routes return a structured refusal when their own role is unavailable.

**When a synth cannot reach a site.** A sandbox reaches the sites of the standing list, `sandbox.network.allow_domains` of this profile's `config.yaml`, and no other (§ "`SANDBOX_EGRESS=allowlist` (the default)"). That list is the provider's, and nobody at the customer changes it. A person is asked about a blocked site in one case only: in a conversation of the synth's owner's own. The card "A site is blocked" then offers "Allow for 5 minutes" and "Keep blocked", and an allowance holds for every conversation and task of that synth for those minutes. Nobody is asked while a synth works on a task, nor in a conversation of anybody but its owner: the connection stays blocked, the work goes on, and the conversation shows one line that names the site. The owner reads "{name} tried to reach {host}, which is not on the list of sites allowed here. Allow {host} for {minutes} minutes for all of {name}'s conversations and tasks, or keep {host} blocked. The permanent list is set by {provider}." Every other reader reads a line that says "which is not on the list of sites allowed here" and whom to ask. A request to add a site therefore reaches the provider, and widening the standing list remains the operator's decision, as for every sandbox. Web search and web fetch are not governed by the list: they run from the Gateway, as they do for an ordinary chat.

### Fixed-image trim policy

Each Space image must stay fully allocated on the data disk. Trimming an unprotected
ext4 filesystem inside a loop image punches holes in that image, releasing its reserved
capacity. The verifier then refuses the Space, even if its files remain readable.

Storage preparation mounts images with `nodiscard` and writes `X-fstrim.notrim`
in their managed `/etc/fstab` entries. The standard util-linux scheduled service
uses `fstrim --listed-in /etc/fstab:/proc/self/mountinfo` and skips these entries.
It can still trim the underlying data disk and other eligible filesystems.

Preparation also disables deallocation on each qualified loop device, by setting
its `queue/discard_max_bytes` to zero and verifying the result while retaining
the exact mounted root and image. This blocks loop zeroout from punching holes
when the inner ext4 filesystem runs out of space. Startup `mount-all` protects
already mounted pools too; each admission requires a fresh zero readback. The
underlying data-disk queue is unchanged. An unsupported control refuses the Space.

For an existing pool, update only the managed entries with `si fstab-sync` or run
normal preparation using the updated image. This preserves the inventory and files.
`mount-all` does not rewrite fstab or remount an already mounted filesystem; new
mount options take effect at the next normal unmount/mount maintenance window.

Custom host trim automation must also exclude these loop filesystems. `fstrim -a`,
the QEMU guest agent's `guest-fstrim` and direct `fstrim <Space mountpoint>` read the
mount table rather than fstab, so they bypass the exclusion. `nodiscard` prevents
online discard when blocks are freed; the additional loop queue protection
refuses explicit FITRIM deallocation too.

Normal preparation, which runs at `hm up`, and `si verify --repair` restore a trimmed
image. They fill its holes in place, on a mounted image and with its files intact,
within the same data-disk headroom as any growth, and report the spaces and bytes as
`restored` in their document. A slot the disk cannot restore stays refused, and says
why in `problems` from preparation or in the slot's `detail` from `verify`. A reboot
or a Gateway restart does not run preparation. `fstab-sync` repairs nothing, the
Gateway cannot write the images, and qualification never silently refills one, so an
image trimmed after `hm up` stays refused until the next one or a `verify --repair`.

Until then `/health` reads `"storage": "incomplete"`, which refuses a rollout that
waits for `ready`, and someone with no file space yet is told of a storage fault
rather than a shortage of seats. The Gateway re-verifies every image each minute, so
both clear without a restart once the images pass.

### The keys

All six keys are validated. Values are decimal whole numbers with surrounding
blanks trimmed; empty means absent. A change takes `hm up -d --wait`. The
template contains neither `storage_spaces` nor `agents_api`; the renderer
writes both sections, with `agents_api.synths` and `agents_api.synths_per_user`.

| Key | Range | When absent | Meaning |
| --- | --- | --- | --- |
| `HARTMESH_USERS` | 1–100 | 10 | User slots; choose at least the number of accounts, including disabled accounts. |
| `HARTMESH_USER_STORAGE_GIB` | 1–1024 | 1 | Whole GiB per user slot. |
| `HARTMESH_SYNTHS` | 0–100 | 10 | Synths the company may have, and the synth slots prepared. 0 turns synths off. |
| `HARTMESH_SYNTHS_PER_USER` | 0–100 | 5 | Synths one person may own, administrators included. |
| `HARTMESH_SYNTH_STORAGE_GIB` | 1–1024 | 1 | Whole GiB of each new synth slot. |
| `HARTMESH_COMPANY_STORAGE_GIB` | 1–1024 | 1 | Whole GiB for the company slot. |

Each refusal follows `render_config: refusing to render: `:

| Refusal text |
| --- |
| `HARTMESH_USERS must be a whole number from 1 to 100 (or absent)` |
| `HARTMESH_USER_STORAGE_GIB must be a whole number of GiB from 1 to 1024 (or absent)` |
| `HARTMESH_SYNTHS must be a whole number from 0 to 100 (or absent); on and off are not values of this key` |
| `HARTMESH_SYNTHS_PER_USER must be a whole number from 0 to 100 (or absent)` |
| `HARTMESH_SYNTH_STORAGE_GIB must be a whole number of GiB from 1 to 1024 (or absent)` |
| `HARTMESH_COMPANY_STORAGE_GIB must be a whole number of GiB from 1 to 1024 (or absent)` |
| ``template `agents_api` must be absent; HARTMESH_SYNTHS and HARTMESH_SYNTHS_PER_USER select it`` |
| ``template `storage_spaces` must be absent; HARTMESH_USERS and the capacity keys select it`` |

In the allocation check, `required_bytes = users × U + synths × S + C` and
`spaces = users + synths + 1`; the fit rule is unchanged:

```text
required_bytes = users × U + synths × S + C
spaces         = users + synths + 1
fits           = free_bytes − missing_bytes ≥ max(4 GiB, 0.10 × disk_bytes)
                 and free_inodes − 4 × missing_count ≥ 1,024
max_inodes     = max_bytes // 8192  per Space
```

`U`, `S` and `C` are the capacities in bytes. The defaults reserve 21 GiB, and
on a 50 GiB data disk they need at least 26 GiB free.
`HARTMESH_AI_ASSISTANTS_PER_USER`, `HARTMESH_AI_EMPLOYEES`,
`HARTMESH_AI_ASSISTANT_STORAGE_GIB` and `HARTMESH_AI_EMPLOYEE_STORAGE_GIB` are
no longer read. The renderer names any that remain in `.env`; remove them:

```text
render_config: warning: HARTMESH_AI_ASSISTANTS_PER_USER, HARTMESH_AI_EMPLOYEES are no longer read and are ignored; synths follow HARTMESH_SYNTHS (10), HARTMESH_SYNTHS_PER_USER (5) and HARTMESH_SYNTH_STORAGE_GIB (1); remove the old keys from /srv/hartmesh/.env
```

Missing bytes/counts include only slots still to prepare. Writing the defaults
explicitly has the same effect as leaving them absent:

```dotenv
HARTMESH_USERS=10
HARTMESH_USER_STORAGE_GIB=1
HARTMESH_SYNTHS=10
HARTMESH_SYNTHS_PER_USER=5
HARTMESH_SYNTH_STORAGE_GIB=1
HARTMESH_COMPANY_STORAGE_GIB=1
```

This prepares ten user, ten synth and one company slot. On a 50 GiB data disk
it also requires 5 GiB left free. This is arithmetic, not a measured workload.
Setting only `HARTMESH_USERS=10` has the same 21-slot plan. `HARTMESH_SYNTHS=0`
plans eleven 1 GiB slots, with personal and company files still enabled.

People's files, Shared and Projects live in Spaces and ordinary chats mount
them. Missing or unverified assignments remain visible without preventing text
chat. Creation respects the company's allowance and each person's limit,
including administrators' (§ "Changing the counts and capacities"). Unfinished
and paused synths count; exact creation retries preserve their identity and
files. Each synth's files use a synth slot. Files and conversation uploads
write directly while the sandbox runs or is closed, and deletion reclaims the
slot after verified cleanup. A qualified nonzero `HARTMESH_SYNTHS` permits
execution; holds and unavailable storage refuse new replies, activations and
lifecycle changes. A successful qualification writes `storage: ready (…)` and
`agents: ready (…)`, or `agents: none (HARTMESH_SYNTHS=0)` when the key is
zero. The bytes and inodes per conversation are unmeasured; the allocation
example is not a workload-sizing recommendation.

### The pool

`storage-init` owns this layout; the Gateway runs as uid/gid 1000:

| Path under `/srv/hartmesh/spaces` | Owner | Mode | Purpose |
| --- | --- | --- | --- |
| Pool directory | root:1000 | 0750 | Pool boundary. |
| `inventory.v2.json` | 1000:1000 | 0440 | Slot identities, kinds and bounds. |
| `.storage-init.lock` | root:root | 0600 | Exclusive operator lock. |
| `.gateway-owner.lock` | 1000:1000 | 0600 | Stable empty runtime ownership file. |
| `.probe/` | 1000:1000 | 0700 | Temporary Docker nonce probes. |
| `<slot>.img` | root:1000 | 0640 | Fully allocated ext4 image. |
| `<slot>.volume` mount point | root:1000 | 0750 | Mount point beneath the mounted root. |
| `<slot>.volume/data/` | 1000:1000 | 0770 | Visible files. |
| `<slot>.volume/control/` | 1000:1000 | 0700 | Private staging, receipts and restore points. |

Slot IDs have 32 hexadecimal characters. The mounted filesystem parent is
root:1000 0770; its unmounted mount point stays root:1000 0750. Visible and private bytes consume the same fixed capacity;
an empty 1 GiB slot already occupies 1 GiB of the data disk. Inventory schema 2
adds a kind to every slot; the standalone helper still writes schema 1.
Never edit the inventory by hand.

One participating native Gateway runtime may own a managed pool. `prepare` and
`mount-all` create or qualify the stable `.gateway-owner.lock`; a valid file held
by a live Gateway is untouched. Do not delete or replace this file. The Gateway
acquires it before native provider construction and holds it through sandbox,
storage and database shutdown. Docker commands inherit ownership, so an in-flight
child can retain it after its launcher exits. A missing, busy or unverifiable
file leaves native storage unavailable; the Gateway keeps history and mountless
text chats available and retries qualification every minute. Stop the existing
Gateway before starting a replacement against the same pool. This is runtime
exclusion, not evidence that every storage container has been removed.

Assignment creates kind-specific folders at 0700: user `files/`, `projects/`,
`conversations/`; company `shared/`, `projects/`; synth `library/`,
`conversations/`, `assignments/`, `uploads/`, `outputs/` and the hidden
`.agent-skill-packages/`. A
synth that existed before the upgrade to synths also has `before-upgrade/`
while it holds something (§ "Upgrading to synths"). Feature plugins only look
up assigned roles and folders.
The Gateway assigns the company and eligible accounts, retaining failed assignments
for maintenance repair.

The fstab block, derived only from inventory, lies between
`# hartmesh-storage begin` and `# hartmesh-storage end`. Entries use
`loop,nodev,nosuid,nofail,x-systemd.requires-mounts-for=/srv/hartmesh,x-systemd.before=docker.service`.
`nofail` permits boot with a damaged slot; it does not prove that slot usable.
If fstab cannot be written, the result records a problem and Gateway `mount-all`
can still mount existing slots at start.

### storage-init

This is the profile's only privileged service: the same backend image digest
as the Gateway, `pid: host`, no network, 256 MiB, 64 processes, and no restart.
The mount-only Gateway helper retains its separate 128 MiB budget. The preparation
limit includes initial formatting and mount-cache charges as well as Python;
the Docker qualification gate requires its peak to stay below 75% of this limit.
It binds only the pool and enters the host mount namespace with `nsenter -m -t 1`.
It reads the data-directory and planning environment, never app configuration
or the database. It knows slots and kinds, not accounts or synths. Every run
first relabels each slot an earlier release prepared with the kind `assistant`
or `employee` as `synth`, keeping its identity, size and files, in one atomic
replacement of the inventory, and stderr says so:
`storage-init: relabelled 20 spaces as synth (10 assistant, 10 employee)`.
Until it has, the Gateway serves such a slot as a synth slot.

The service enters through `python -m app.storage_init`. Its standard-library-only
parent supervises the existing `app.gateway.storage_init prepare` child, without
loading Gateway or application configuration in both processes. Bytecode writes
are disabled for this service. New images are formatted with direct I/O to avoid
filling the startup memory budget with buffer cache; eager inode/journal
initialization, full allocation and fsync remain required. After fsync, preparation
requests clean-cache release for that exact new image before mounting it; this
is advisory and never targets existing mounted spaces. Formatting can take longer. Other operator verbs retain their implementation and return codes.

After child cleanup, stderr records `storage-init: memory peak … MiB of … MiB`
with the raw byte values. Unlimited limits are explicit; unreadable counters say
`memory unavailable` and do not change the preparation result. An OOM kill can
prevent a process from writing its last line; inspect Docker's OOM state and
cgroup events as well. The peak covers the container's whole current lifetime.

At every `up`, `prepare --at-start` has a 600-second limit and exits zero so a
storage failure does not prevent Gateway startup. Its JSON `returncode`,
`verdict` and `problems` retain the actual outcome. An interrupted plan continues
at the next `up` or `si prepare`. Docker restart alone does not rerun the one-shot;
the fstab block and Gateway helper mount existing slots instead.

Gateway startup may run only `mount-all`, through its pinned
`HARTMESH_STORAGE_INIT_IMAGE`, with a 60-second deadline. Unconfirmed helper
creation/removal blocks another call until its exact owned helper is resolved;
an empty container listing alone is not proof that creation finished.

Each operator verb holds the pool lock, waiting at most 30 seconds. The lock
remains held by inherited host-tool descriptors through offline repair/growth.
Unlisted images are retained and reported; only explicit `forget` removes them.
When Docker cannot start the one-shot itself, `hm up -d --wait --scale storage-init=0`
can start the rest, provided the shared-mount preflight passed. It prepares no
missing slots and does not cure a Gateway helper failure.

### Reading the start-up lines

| Output | Meaning |
| --- | --- |
| `storage: storage-init mount-all exit …` | Helper outcome for existing mounts. |
| `storage: ready (…)` | Pool admitted, with prepared/verified counts and bounds. |
| `storage: ready, … spaces short (…)` | Incomplete plan; inspect whether the missing allocation fits. |
| `storage: unavailable (…)` | Inventory, data-disk, mount helper or Docker admission failed. |
| `storage: space … unverified (…)` | One slot could not be verified; its existing identity is retained. |
| `storage: company space created (<slot>)` | The exact company role was committed. |
| `storage: user space of <account id> assigned (<slot>)` | That account's User role was committed. |
| `storage: company grant written for <account id>` | That member's READ/EXPORT grant was committed. |
| `storage: file operations settled <n>` | Interrupted file intents given a terminal outcome. An unconfirmed direct write requires inspection of the target. |
| `storage: user space reclaimed (<slot>)` | Verified cleanup freed a released account's binding. |
| `storage: HARTMESH_SYNTHS=10 is below the 14 synths in use; no synth can be added until the key is raised or 5 are deleted` | More synths than the key allows. Every synth is kept; creation is refused with `synth-limit` until fewer than the key are in use (the number to delete is the number in use, less the key, plus one). |
| `storage: 6 free synth spaces beyond the larger of HARTMESH_SYNTHS=10 and the 14 synths in use are kept; remove one with forget <slot> when it is free` | Surplus synth slots (§ "Changing the counts and capacities"). |
| `agents: upgrade to synths applied (0059_synths): 18 synths, 10 private and 8 shared; …` | Written once, at the start that applied the upgrade to synths, with its counts (§ "Upgrading to synths"). |
| `agents: files of synth <id> moved into its before-upgrade folder (<n> entries)` | That synth's earlier files are now in the folder only its owner opens. A synth with nothing to move writes no line. |
| `agents: file move of synth <id> waits (…)` | Why that synth's earlier files have not moved yet; written once per start and again when the reason changes (§ "Upgrading to synths", step 5). |
| `agents: file move of synth <id> could not be carried on (<error class>)` | One pass of the move failed unexpectedly; the next pass, within a minute, tries again. |
| `agents: account <id> owns 7 synths, above HARTMESH_SYNTHS_PER_USER=5; they keep them all and can create one or receive one by hand-over only once they own fewer than 5` | One line per person over the per-person key, at every start. |
| `agents: 3 synths have no owner; an administrator assigns their owners in the product, or the provider runs ai assign-owner when no administrator can sign in` | At every start while any synth has no owner. |
| `agents: synth <id> deleted by the operator; space <slot> released` | The Gateway reclaimed the storage of a synth `ai delete` deleted. |
| `agents: none (…)` | `HARTMESH_SYNTHS` is zero. |
| `agents: ready (<n> attachments fenced at start; <n> work attempts settled)` | Resident restoration and containment completed. |
| `agents: unavailable (…)` | Qualification remains closed; maintenance retries. |
| `agents: attachment <id> of <id> contained (<reason>)` | Exact sandbox containment confirmed. |
| `agents: sandbox <id> was started with settings this service no longer uses (…); closed it, …` | A sandbox still running from before an upgrade or a settings change was closed (recorded as `container-absent`); a later run starts a fresh one if needed. |
| `agents: sandbox <id> remains pending, so AI agents stay unavailable (…)` | Why a sandbox blocks readiness, repeated on every retry. |
| `agents: work attempt <id> of <id> settled failed (…)` | Interrupted attempt failed without promoting its candidate. |
| `agents: held (…)` / `agents: hold lifted` | Operator hold found / removed. |

The renderer reports the planned counts/capacities, including defaults for absent
keys, as `spaces: users 10 x 1 GiB, synths 10 x 1 GiB, 5 per person, company 1 GiB; agents=on;`,
with `agents=none` when `HARTMESH_SYNTHS=0`, and warns once about any of the
four old agent keys still in `.env` (§ "The keys"). It reads no disk. `/health` reports
state words only; `/api/features` adds authenticated readiness and counts,
without paths or byte capacities. See [Storage Spaces](../../docs/STORAGE_SPACES.md).

### Fresh install

Complete the shared-mount, Linux/tool and disk preflight. With all keys absent,
`si status` computes the 21 GiB plan and required headroom before preparation.
Start with `hm up -d --wait` and read
`hm logs --no-log-prefix storage-init gateway`. Expect 21 prepared/mounted slots,
21 fstab entries, `storage: ready (…)` and `agents: ready (…)`, with
`"storage": "ready"` and `"agents": "ready"` in `/health` after qualification.
The renderer reports ten users, ten synths and five per person.
The first administrator takes the first account seat and assigned User Space.
The first allocation can take minutes; read the actual preparation outcome and
readiness. Insufficient disk, missing prerequisites or incomplete preparation
remain visible and do not fall back to the earlier directories.

### Upgrading from release 45

Before replacing a bundle:

```bash
findmnt -no TARGET,PROPAGATION --target /srv/hartmesh
findmnt -no FSTYPE --target /srv/hartmesh
uname -r
df -B1 --output=size,avail /srv/hartmesh | tail -n 1
du -sh /srv/hartmesh/home/users /srv/hartmesh/home/shared /srv/hartmesh/postgres
accounts list
```

Read these while the old Gateway still runs. Count accounts, including disabled
ones, before choosing `HARTMESH_USERS`; disabling an account keeps its seat.
Free bytes less the missing allocation must leave the larger
of 4 GiB and 10% of the disk size. The explicit 31 GiB example needs at least
36 GiB free on a 50 GiB disk. If existing accounts exceed the configured seats,
the Gateway still starts; excess accounts work without personal files until the
key is raised and assignment succeeds.

1. Agree the maintenance window and snapshot the data disk at the platform.
   Keep the snapshot: it is the supported way back to release 45.
2. Stop the stack with `hm down`. Inspect and remove the old Gateway's exact
   orphaned sandbox/relay/bridge containers using the existing upgrade procedure
   (§ "Upgrading a guest that already runs sandboxes").
3. Replace `/opt/hartmesh` with the new pinned bundle. Complete its shared-mount,
   Linux/tool and disk preflight; set `HARTMESH_USERS` at or above the account
   count. With the stack down, `si status` must report that the plan fits.
4. Run `hm up -d --wait`, supplying the provider-key wrapping secret if needed.
   Absent keys now prepare the default 31 GiB plan, plus required headroom.
5. Inspect storage-init/Gateway logs and `/health`; expect prepared/verified
   storage and qualified agent readiness as on a fresh installation. Normal
   bootstrap applies revision `0043_telegram_inbox_chat_scope` on SQLite or PostgreSQL.

The snapshot is taken before the database upgrade. No user-file transfer is
performed by this upgrade. For the additive table/columns and guarded
technical downgrade, see the [schema notes](../../CHANGELOG.md#schema-changes).

The new storage layout applies to every upgrade, including when all six keys
are absent. Give the administrator the [member upgrade notes](../../CHANGELOG.md#member-upgrade-notes)
before the maintenance window. The following directories are not migrated into Spaces.

**The directories of release 45 stay on the disk, and nothing reads them.** After this upgrade My Files, Shared and Projects are folders inside each person's Space and the company's, and they start empty. What people kept before the upgrade is still on the data disk, untouched, at `/srv/hartmesh/home/users/<id>/files/` (each person's earlier My Files), `/srv/hartmesh/home/shared/` (the earlier Shared) and `/srv/hartmesh/home/users/<id>/projects/` (each person's earlier project documents). The product does not read them and does not copy them: a person who had files in My Files opens an empty My Files. Tell the customer's administrator before the upgrade. Once the snapshot taken before the upgrade is kept, you may remove the three directories; `du -sh` on each says what returns to the data disk. The conversations' own directories of release 45, `/srv/hartmesh/home/users/<id>/threads/<thread>/` with everything under them, are likewise left unread: a conversation that existed before the upgrade opens with an empty working directory, and its earlier uploads, produced files, skills projection and ACP workspace stay on the data disk until you remove `threads/` as a whole. Removing the directories is the only action this release offers for them; there is no copy into a Space.

First-party file and chat paths resolve through verified roles rather than those
legacy directories. Account, conversation and schedule
metadata remain. Snapshot restore is the way back.

**How long it takes.** The first start allocates, formats and mounts the plan one
slot at a time. The 31-slot example's 94 seconds is illustrative, not a measurement
on the supported tenant VM class. A later start mounts existing images.
Preparation has a 600-second limit; a partial plan continues at the next `up` or
`si prepare`, with missing allocation reported. Inspect actual `seconds` and
Gateway readiness instead of promising a fixed outage.

### Paths under `/mnt/user-data`

From release 88 the sandbox of a synth has no `/mnt/user-data/workspace`, `/mnt/user-data/uploads` or `/mnt/user-data/outputs` links. The synth's file tools and commands translate these names to the folders the links pointed to, so every file is where it was. A path written inside a file, such as a script with a fixed path, is not translated and fails with "No such file or directory"; such a script names its paths explicitly. A Python virtual environment made under one of these names by an earlier release holds the old path in its `activate` and `pip` scripts: have the synth recreate it. A sandbox that keeps running through the upgrade keeps its links, which lead where the translation leads. The previous release creates the links again when it is put back.

### Upgrading to synths

This release replaces AI assistants and AI employees with the synth. A synth is either a private synth, which only its owner can ever use, or a shared synth, which its owner shares with colleagues. Every AI employee becomes a shared synth owned by its supervisor, also one that only its supervisor could reach. Every AI assistant becomes a private synth owned by its owner, or a shared synth when a colleague has access to it, so that the colleague keeps it. If the owner's account is turned off, a shared synth has no owner and a private synth stays that person's. If the owner's seat was released, the synth becomes a shared synth without an owner. Everyone who could talk to an agent keeps access to it. Nothing is deleted, and no brief is changed.

Before the window, check with the customer's administrator who supervises each AI employee; `ai list` shows it. That person becomes the owner, whatever access they have today, and as owner opens all the agent's earlier files and reads what it remembers. Where another person should own it, a person who can manage the agent changes the supervisor in the product before the upgrade. Only when no manager of an AI employee can sign in, run on release 89 `ai supervise <id> --email ADDRESS` (or `--issuer URL --subject SUB`); it refuses otherwise, and it refuses every AI assistant.

Before the window, tell the customer's administrator what people will notice:

- Each AI employee becomes a shared synth. Each AI assistant becomes a private synth, or a shared synth when a colleague has access to it. A private synth can never be shared afterwards, and a shared synth can never be made private. A person who wants colleagues to use what a private synth does creates a new shared synth.
- A shared synth remembers what it learns in every conversation and may use it with everyone it is shared with. Its owner writes in its brief what it must keep to itself. The upgrade writes nothing there: an owner who wants a shared synth to keep things to itself writes that in its brief.
- Each agent's existing files move into a folder that only its owner opens, shown to the owner as "Before the upgrade". The owner saves to the library what everyone the synth is shared with should have. People who had "Can see all work" and are not the owner cannot open those files until the owner saves them to the library.
- Files an agent showed in an old conversation open for the people in that conversation, until the owner deletes them. A person who could only chat with the agent opens them for the first time.
- Everyone a synth is shared with can read its brief and see who else it is shared with.
- A conversation can be read only by the people in it. Nobody reads colleagues' conversations any more.
- A person who can chat with an agent is in every conversation they started or wrote in, also one they cannot read today because their access was lowered since. They read it again, with what was written in it since.
- Only the owner changes or deletes a synth.
- A shared synth whose owner has left appears in the administrator's list of synths without an owner, also when nobody else has access to it. A private synth follows its owner: it waits while the owner's account is off, and is deleted when the seat is released.

Ask the customer's administrator to pass this on to everyone before the window, while it can still be changed:

> Before the upgrade, each person decides for each AI assistant: add a colleague if it should be shared afterwards, remove everyone else if it should stay private. After the upgrade this cannot be changed, and an administrator can see and take over a shared one.

While the old Gateway still runs, keep your own record and read the counts: `ai list > /srv/hartmesh/home/agents-before-synths.json`, then `ai status`. That file names every agent and its owner, including those that become private synths, which an administrator must not see. It is the provider's record: keep it with the snapshot and do not hand it to the customer's administrator. What you tell the customer is the text above, with counts only. Every agent that is not deleted becomes a synth and counts toward `HARTMESH_SYNTHS`. Write `HARTMESH_SYNTHS`, `HARTMESH_SYNTHS_PER_USER` and `HARTMESH_SYNTH_STORAGE_GIB` in `.env` now, from what the customer's contract allows. An installation above the new limits keeps every synth and cannot add one until it is below them. An installation that set both old agent counts to zero gets synths unless you write `HARTMESH_SYNTHS=0`.

The installation must already run the release before this one, which every customer receives first. Do not upgrade to this release from an earlier one.

1. Stop the stack with `hm down`, remove the old Gateway's exact holders with the existing upgrade procedure (§ "Upgrading a guest that already runs sandboxes"), then run `si quiesce`. Go on only when it exits 0 and `busy` is empty.
2. Snapshot the data disk at the platform, before `hm up`. Keep it: it is the only way back, because the first start relabels the storage and changes the database. Nothing may write to the disk until `hm up`.
3. Move the old bundle aside with `mv /opt/hartmesh /opt/hartmesh-89`, keep it, and unpack the new bundle at `/opt/hartmesh`. With the stack down, `si status` must report that the plan fits.
4. Run `hm up -d --wait`, with `HARTMESH_PROVIDER_KEYS_SECRET` in the command's environment when the tenant stores provider keys or Telegram bots in the product (§ "Provider keys in the product"). Without it the Gateway is recreated and the stored keys are not applied.
5. Read `hm logs --no-log-prefix storage-init gateway`. Expect `storage-init: relabelled … spaces as synth`, the line `agents: upgrade to synths applied (0059_synths)` with its counts of private and shared synths, one `agents: files of synth … moved into its before-upgrade folder` line for each synth that had files, `storage: ready (…)` and `agents: ready (…)`. `ai status` must show `upgrade_moves_pending` 0. A move that waits says why, and the Gateway retries it every minute. A move that waits because its space is full does not finish on its own: grow the synth slots offline: `hm stop gateway`, remove the sandbox containers as in § "Upgrading a guest that already runs sandboxes" (`si resize` refuses while any container holds a slot, and a Gateway-only restart leaves idle sandboxes running), then `si resize --kind synth <GiB>` (§ "Changing the counts and capacities") and `hm up -d --wait`, with the secret as in step 4. The Gateway then moves that synth's files. A move that waits because a file change is pending, left unfinished before the upgrade, does not finish on its own either: the synth's owner accepts the change on the synth's Files tab, or, for a synth without an owner or when the owner cannot, you inspect it and settle it with `ai pending` and `ai settle --space <id> --operation <id>` (§ "`settle`"); when `ai settle` answers that it cannot be settled, as it does for an interrupted copy, inspect the files and run it again with `--discard`. The Gateway then moves the files within a minute. A move that waits because an operation that is not a file change is pending, such as a backup or a restore, is settled only by you: nobody in the product sees or accepts it. Inspect it and settle it with the same two commands; when `ai settle` answers that it cannot be settled, inspect the files and run it again with `--discard`. The Gateway then moves the files within a minute.
6. Read any over-limit lines. Surplus synth slots are kept; § "Changing the counts and capacities" says how to remove free ones.
7. Remove the old keys from `.env`. They are `HARTMESH_AI_ASSISTANTS_PER_USER`, `HARTMESH_AI_EMPLOYEES`, `HARTMESH_AI_ASSISTANT_STORAGE_GIB` and `HARTMESH_AI_EMPLOYEE_STORAGE_GIB`; the renderer warns while any remains.

The first start writes these lines, beside those of § "Reading the start-up lines":

```text
storage-init: relabelled 20 spaces as synth (10 assistant, 10 employee)
agents: upgrade to synths applied (0059_synths): 18 synths, 10 private and 8 shared; 15 with an owner, 3 without; 1 synth without an owner is shared with nobody (give it an owner with ai assign-owner, or remove it with ai delete); 22 people kept access; 214 conversations given participants, 6 of them Telegram; pending changes: 2 completed, 1 abandoned, 1 kept
agents: files of synth 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f moved into its before-upgrade folder (6 entries)
agents: file move of synth 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f waits (its sandbox is still open)
agents: file move of synth 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f waits (its space is unverified)
agents: file move of synth 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f waits (another operation holds its files; the move goes on when it ends)
agents: file move of synth 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f waits (its space is full; grow it with si resize --kind synth <GiB>)
agents: file move of synth 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f waits (a file change is pending; its owner accepts it on the synth's Files tab, or run ai settle)
agents: file move of synth 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f waits (an operation that is not a file change is pending; only ai settle settles it)
```

The migration's line appears at the start that applied it only, and not after a start whose migration failed. It counts the synths that are not deleted. "Shared with nobody" counts the synths without an owner that nobody has access to, and the line names the two commands only when there is at least one. "People kept access" counts the people each synth is shared with. "Pending changes" counts the pending changes of the old release that the migration completed, gave up, and left for the synth's owner. While another database session holds a table the migration needs, such as an operator command started just before the Gateway, it writes `0059_synths: waiting for other database sessions to finish` once and tries again; an interrupted migration changed nothing, and the next start runs it again.

After the upgrade `ai list` shows each synth's `sharing` (`private` or `shared`) and its owner, or, for a synth without an owner, `owner_id` null with `previous_owner_id` and `ownerless_reason`. A synth still being set up at the upgrade does not finish; the Gateway removes it 24 hours after it was created. A file move waits while the synth's sandbox is open; the Gateway closes an idle sandbox itself for it. Nobody opens that synth's files until its move is complete, and its runs are refused as busy meanwhile.

A synth's sandbox has no `/mnt/user-data/workspace`, `/mnt/user-data/uploads` or `/mnt/user-data/outputs` links, as since the release named in § "Paths under `/mnt/user-data`". From this release the synth's file tools and commands translate these names to the folder of the conversation or task it is working on, and no longer to the top of the synth's files. A path written inside a file, such as a script with a fixed path, is not translated and fails with "No such file or directory"; such a script names its paths explicitly.

The configuration format moves up by one version, which the bundle's template carries and the Gateway renders by itself.

### Rolling back

Before reusing current data on release 60 or 61, check for interrupted operations
on Homes that still have retained sandboxes. An older Gateway can hold up
unrelated synths when it encounters that combination during start-up. These
steps apply between releases that both carry `0059_synths` and have the same
database head. The `ai check-rollback` command checks synth operations.
Migration `0061_synth_connection_grants` follows `0060_connection_sign_in` and starts with every personal connection switch off. Keep the deployment snapshot from before this upgrade for rollback.

When upgrading from `0059_synths` to `0060_connection_sign_in`, take a
pre-upgrade snapshot. Restore that snapshot and the matching provider-keys
secret to return to the earlier bundle.

1. Take and verify a restorable pre-upgrade snapshot of the data disk and retain
   the matching bundle and environment. Enter a maintenance window. Pause public
   ingress, Telegram deliveries, scheduled submissions, integrations, and any
   external workers or operator jobs that could write or start a sandbox.
   Inhibit automatic service restarts and deployment automation through the swap.
   The agent hold alone still permits file operations. Once admitted work has
   drained and these producer fences are in force, lift any supplemental agent
   hold before checking execution readiness. Keep every producer fence in place
   through verification on the older build.
2. On the current build, read `ai status`, then `ai pending`. Pass each non-null
   `next_after` to `ai pending --after "$cursor"` until it returns null.
   For a pending Home with a retained attachment, wait for admitted runs to finish,
   then use `ai close-sandbox <instance_id>` and confirm closure. The command
   removes the sandbox and fences its database record. The current Gateway
   retires the matching native journal entry. If you closed any sandboxes,
   keep producers paused, finish draining the admitted work, gracefully stop
   the current Gateway and start it again on the **current** bundle. Through
   the maintenance connection, wait for its authenticated `GET /api/features`
   to report `agent_instances.execution` as `ready` before the final shutdown
   in step 3.
   This lets the Gateway reconcile closures even if its maintenance pass had
   not yet run when it stopped.
   `ai settle --space SPACE --operation OPERATION` can also resolve an individual
   row. Inspect the files before any deliberate discard. Multiple pages of a
   changing online inventory are a guide for repairs.
3. Finish all one-shot commands and gracefully stop **every** Gateway and other
   writer sharing this database or pool. Confirm normal shutdown and process
   exit. A deadline, forced kill or missing shutdown evidence leaves drainage
   uncertain. Keep PostgreSQL, Docker and the pool mounts available. From the
   **current** bundle run the offline check with the same mounts and identity:

   ```bash
   hm stop -t 120 gateway
   hm logs --tail=50 gateway
   hm run --rm --no-deps -T --entrypoint sh gateway /opt/hartmesh/gateway/as-user.sh \
     /app/backend/.venv/bin/python -m app.gateway.agent_instances check-rollback
   ```

   The check excludes current Gateway starts, operator mutations and database
   writers while it verifies workflow locks and scans every pending operation.
   It correlates SQL attachments, native records and the Docker census by exact
   sandbox and mounted Space. Exit 0 requires a complete inventory with zero
   pending Homes attached. Exit 2 names confirmed blockers. Exit 1 means the
   check could not prove drainage or inventory. Keep the maintenance window in
   force while resolving either outcome. If the current build must restart for
   a repair, repeat shutdown and the complete offline check afterward.
4. Keep writers and automatic restarts disabled after the check exits. Start
   the selected older bundle with the same environment and data, read its
   readiness, then complete a turn of an unrelated synth before reopening access.
   If the required exclusion, inventory or old-build check cannot be established,
   use the verified pre-upgrade snapshot and matching bundle to roll back.

Returning to a release before tasks of synths needs the data-disk snapshot taken
before that upgrade; there is no other way. An earlier Gateway refuses to start
on the database head `0101_memory_numbers`. Restore the snapshot with
the stack stopped (§ "Backup and restore") and start the matching bundle.
Everything done since the snapshot is lost. A scheduled task whose next time has
passed by then runs once at that start, even if it already ran after the
snapshot was taken (§ "Scheduled tasks").

Returning to a release before synths requires restoring the data-disk snapshot taken before the upgrade to synths. Replacing the bundle cannot undo it: an earlier Gateway refuses to start on the database head `0059_synths`, and earlier bundles do not know the relabelled slots or the moved files. `ai check-rollback` says so in its note. Everything done since the upgrade is lost. To restore:

1. Stop the stack with `hm down` and remove the holders (§ "Upgrading a guest that already runs sandboxes"). Run `si quiesce` from the new bundle, still at `/opt/hartmesh`, because the earlier bundle's inventory loader rejects the slot kind `synth`. Go on only when it exits 0 and reports no holders and no busy loop devices.
2. Restore the data disk from the snapshot as § "Backup and restore" says, with the data-disk filesystem unmounted; use a stopped guest if the platform requires it. The `.env` comes back with it, with the synth keys written for the upgrade, which release 89 does not read.
3. Move the new bundle aside with `mv /opt/hartmesh /opt/hartmesh-synths`, then put the old one back with `mv /opt/hartmesh-89 /opt/hartmesh`.
4. Run `hm up -d --wait`, with `HARTMESH_PROVIDER_KEYS_SECRET` in the command's environment when the tenant stores provider keys or Telegram bots in the product, and read readiness and the logs.

Returning to release 45 requires restoring the data-disk snapshot taken before
the upgrade. Replacing only the bundle cannot roll back revision 0041.
Stop the stack and any containers holding pool filesystems, use `si quiesce`,
and confirm it reports no holders or busy loop devices. The data disk must be
unmounted while restored; use a stopped guest if required by the platform.
Restore the disk, restore the release-45 bundle at `/opt/hartmesh`, then start
that bundle with its original environment and read readiness/logs.

Synths can be stopped or their sandbox containers removed without changing
storage. Files remain in their Space. Before a bundle swap, inspect and remove
owned holders with the upgrade commands, including `hartmesh-space-` sandboxes.

### After a reboot or a Gateway restart

After a VM reboot, fstab and the Gateway's `mount-all` restore the pool mounts.
Recorded missing sandboxes are fenced; interrupted Work attempts settle failed
only after original-container absence and no run in flight are confirmed. The
Gateway records attachment and attempt IDs with their reasons, then reports
`agents: ready (…)`. Incomplete recovery stays unavailable and is retried every
60 seconds; the health endpoint still exposes the actual state.

A Gateway-only restart preserves a running idle sandbox and its files. It
stops work in flight during graceful shutdown; a forced kill grants no drainage.

An upgrade is different. A sandbox left running was started with the previous
release's settings: its network policy covers the pinned proxy image, which
every release changes. The new Gateway closes it at start, logs which settings
changed and reaches `agents: ready`; its files stay in its Space and the next
run that needs a sandbox starts a fresh one. A sandbox with work in flight is not closed.
The same happens after a change to the sandbox mounts or network settings. From
`v2.2.0+hartmesh.46` through `.51` such a start stayed `agents: unavailable`
until the container was removed.
On startup the host contains sandboxes associated with orphaned runs and settles
their attempts as failed. Work can then be explicitly resumed. Nothing restarts
a synth's task that was running; one that comes again runs at its next set time.
A set time that was still waiting in the queue starts after the restart.
An idle sandbox expires after 1800 seconds in this profile. Restart when people and synths are not working.

### Commands

Every command resolves absent keys to their defaults. Keep any tenant-specific
counts and capacities in `.env` during verification, growth and removal;
removing an override restores its default and does not remove existing slots.
`status` checks host prerequisites and validates inventory before reporting the plan.

Each verb emits one sorted JSON document. Exit 0 means success/nothing to do,
1 refusal, and 2 partial or uncertain completion. `prepare --at-start` always
exits zero while retaining the actual return code in its document.

| Command | Effect and limits |
| --- | --- |
| `si prepare` | Check the whole missing plan, allocate/mount missing slots, publish inventory after each, synchronize fstab and verify. Resume an interrupted plan. |
| `si mount-all` | Mount existing listed slots only; report `mounted`, `already`, `failed`. Partial mount failures exit 2. |
| `si fstab-sync` | Rewrite only the marked inventory-derived fstab block; malformed/multiple blocks are refused. |
| `si verify [<slot> ...] [--repair]` | Verify all or selected slots. Without repair, report only; repair restores supported ownership/mount/allocation facts, not lost bytes. |
| `si resize <slot> <GiB>` or `si resize --kind <kind> <GiB>` | `<kind>` is `user`, `synth` or `company`. Offline growth only. Check complete added allocation and all holders before growth; preserve identity and files, update inventory, remount. Never shrink. |
| `si forget <slot> [--discard]` | Permanently remove a listed slot or unlisted image. Always refuse holders; nonempty slots require `--discard`. No knowledge of SQL bindings. |
| `si quiesce` | Unmount listed/unlisted pool images only when no container holds them; confirm loop devices detached. Do not restore while any holder/busy entry remains. |
| `si status` | Read pool/plan/mount/fstab/disk facts, including absent inventory, without changing them. |

Common refusals include invalid keys, missing host tools/namespace permission,
an inventory outside the pool, and a held lock. `resize`, `forget` and `quiesce`
inspect container processes' mount tables before unmounting: a successful host
unmount alone cannot prove that a container released its own mount.
Stop the Gateway and every actual holder before those offline operations.
`forget --discard` destroys files; it cannot establish that an image is unused
by an application binding. Inspect durable bindings before removing a slot.

The account helper uses the image's Python environment, uid/gid 1000 and its
backend working directory; it does not synchronize or install packages.

| Account command | Effect |
| --- | --- |
| `accounts list` | Account identities, disablement and release facts. |
| `accounts disable --email ADDRESS` | Turn off access while retaining the seat and files. The person's shared synths lose their owner at once; their private synths wait for them (§ "Seats, and the account of a person who has left"). |
| `accounts enable --email ADDRESS` | Turn access on again; the person owns again each shared synth still without an owner because their account was off. |
| `accounts release-seat --email ADDRESS` | **Delete a turned-off account for good**, with the person's conversations, files, memory, projects, scheduled tasks, connections and private synths. It asks nothing before it begins and cannot be undone. Shared synths stay, without an owner. What stays is listed in § "Seats, and the account of a person who has left". |
| `accounts release-seat --id ACCOUNT_UUID` | The same by the stable ID, and the way to try again. **On an account that an earlier version released, it deletes what that version kept.** |
| `accounts new-link --email ADDRESS` | End the password, sessions and access tokens of a password account and print a link to choose a new password (§ "`new-link`"). |
| `accounts make-administrator --email ADDRESS` | Give the administrator role to an account, also when no administrator can sign in (§ "`make-administrator`"). |

Each invocation emits the account tool's own JSON document. `release-seat`
refuses an enabled account with `error: not_disabled` and exit 1. Exit 2 with
`cleanup_pending: true` means release committed while cleanup is unconfirmed;
retry the same account ID. The documents count what each command did to synths:

| Command | Field | Meaning |
| --- | --- | --- |
| `disable` | `synths.ownerless` | The person's shared synths that now have no owner. A repeat prints the same number. |
| `disable` | `synths.operations_abandoned` | Pending changes this run gave up: every one of each synth it left without an owner, and every other one the person began. |
| `enable` | `synths.owner_again` | Synths the person owns again. |
| `release-seat` | `connections.deleted` | The person's service connections removed. The command also removes their pending sign-ins. Company connections they created retain their access. |
| `release-seat` | `connections.cancelled` | Services that confirmed cancellation after the account change committed. Unreadable credentials, withdrawn services and services without a cancellation endpoint can still be removed locally. |
| `release-seat` | `synths.deleted` | The person's private synths, and their shared synths still being set up, deleted with their files and memory. |
| `release-seat` | `synths.ownerless_final` | Shared synths that stay without an owner until an administrator chooses one. |
| `release-seat` | `synths.sharing_removed` | The synths of others the person no longer has access to. |
| `release-seat` | `conversations.to_delete` | Conversations in which the person was the last one remaining, which the Gateway deletes with their files within a minute. A repeat counts those not yet deleted. |

| Synth command | Effect |
| --- | --- |
| `ai list [--all]` | Every synth with its sharing, owner, files, sandbox and unresolved work; `--all` includes deleted and released synths. |
| `ai status` | Pool plan, execution, hold, synth counts and actual Gateway-lifetime counts. |
| `ai pending [--after CURSOR]` | List up to 200 pending operations of every kind and their durable sandbox associations. Follow `next_after` to the end. |
| `check-rollback` (offline invocation above) | Check all pending operations and retained sandboxes before starting an older Gateway that carries `0059_synths`. |
| `ai close-sandbox <id> [--end-running-work] [--wait-seconds 120]` | Close exact sandboxes and wait for captured run/attempt outcomes. |
| `ai verify` | Verify catalogue slots and report their kind, use and unclaimed/surplus state. |
| `ai export <id> [--end-running-work] [--wait-seconds 120]` | Quiesced tar export under `home/agent-exports`; operator retains/deletes it. |
| `ai assign-owner <id> --email ADDRESS` | Give an owner to a synth that has none, when no administrator at the customer can sign in. |
| `ai delete <id> [--end-running-work] [--wait-seconds 120]` | Delete a synth that has no owner, when no administrator at the customer can sign in; or delete a private synth of a person whose account is turned off, to free its place without releasing the seat. The running Gateway reclaims its storage. |
| `ai adopt-host --from OLD_ID --acknowledge-old-host-gone` | Acknowledge replacement only after the old host is gone. |
| `ai settle --space ID --operation ID [--discard]` | Inspect/reconcile one interrupted file operation or deliberately record failure. |
It removes the container for one synth. A later run starts a new sandbox when it needs one. Use this command before resizing the synth's slot, to stop a malfunctioning sandbox or to make sure the Space is idle.
#### Output and exit codes

The three tools print exactly one JSON document on stdout for every invocation, on one line, produced by `json.dumps(document, sort_keys=True)`, which is what the account commands do. There is no `--json` flag and no other output format. Anything a tool writes besides the document goes to stderr; `storage-init`'s progress lines are there.

Every document has these fields.

| Field | Type | Meaning |
| --- | --- | --- |
| `command` | string or null | The verb. Null only in the refusal of a command line that named no verb. |
| `returncode` | integer | 0, 1 or 2: what the verb returned. It equals the process's exit status, except for `prepare --at-start`, whose exit status is always 0. |
| `note` | string | One sentence that says what happened, for a person. |
| `error` | string | Present only when `returncode` is 1: the refusal, a refusal or operational failure reported by the verb. |

A document whose `returncode` is 0 or 2 carries every field of its verb's table; a field that does not apply is null, 0 or empty, as its type allows. An exit-1 document carries `command`, `returncode` 1, `error` and `note`, preserving applicable reason/diagnostic fields. A pre-effect refusal uses `refused; nothing was changed`. Known late refusals (`CommandFailed`) and unexpected failures use `failed; run the verb again`: effects may already be committed or unconfirmed. Inspect current state and retained evidence before retrying. For example, this pre-effect refusal changed nothing:

```json
{"command": "close-sandbox", "error": "no synth has id 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f", "note": "refused; nothing was changed", "returncode": 1}
```

Exit status 0 means the command completed or was already done. Exit status 1
means refusal or operational failure; it does not by itself establish that
nothing changed. Exit status 2 means incomplete or unconfirmed work, with the
remaining facts named in the document. Parser failures (unknown verb, missing or
invalid arguments) return one refusal JSON document, including when no command
could be identified. Known late refusals preserve their error and diagnostic
fields with `failed; run the verb again`; unexpected exceptions additionally
write their exception type/text to stderr. Neither path erases retained evidence.
For example, export may have closed a sandbox before a later archive failure,
and deletion may be committed before a subsequent observation fails. Retry the
same intent and re-read its recorded/current state rather than assuming rollback.
A remote runner’s exit code may differ from the command’s; inspect `returncode`.


Ids of synths, Spaces, slots, attachments, a synth's tasks, attempts and file operations are 32 hexadecimal characters. Ids of people and of runs are UUIDs. A Docker host is named by the engine's ID, the value `docker info --format '{{.ID}}'` prints. A kind is one of `user`, `synth`, `company`; `ai verify` shows a slot an earlier release prepared, not yet relabelled, with its recorded kind `assistant` or `employee`.

`close-sandbox`, `export` and `delete` refuse to proceed while the synth has unfinished work with a valid lease. With `--end-running-work`, the command records stop orders for the current runs before closing any sandbox. This works even if no sandbox is open. A committed stop prevents a later success. A run may take time to leave its current model or tool call. The command waits up to 120 seconds by default, adjustable with `--wait-seconds <n>`, and reports any runs or attempts still unconfirmed. New runs are outside that wait.

A reply stopped this way reports `ResidentInterrupted` with reason `operator`. If a command might already have run, check its effects before trying again. A later reply starts a sandbox only when needed.

#### `python -m app.gateway.agent_instances`

Run through `ai` (§ "Storage and agents"). The tool runs in the Gateway container as uid 1000, gid 1000, with the Docker socket's group and no capability. It loads `home/config.yaml`, reaches the database, the pool and the Docker daemon, and observes the running Gateway’s process-checked private lifetime receipt for `status`. It does not start or take over a Gateway runtime. The Gateway reads committed changes on subsequent use and maintenance passes; an interval is not a completion guarantee.

Every verb can return these refusals, exit 1:

- `the configuration /srv/hartmesh/home/config.yaml cannot be loaded: <text>`
- `the database cannot be reached: <text>`
- `Storage Spaces are off in the rendered configuration (HARTMESH_USERS absent); there is nothing to act on`, if a configuration outside this Compose profile explicitly disables Storage Spaces; absent keys in this profile use defaults

##### `list`

```bash
ai list
ai list --all
```

It reads every synth from the database, each one's Space, the record of its sandbox, the state of that container at the Docker daemon, and its runs in flight. It changes nothing. Without `--all` it leaves out the deleted synths whose Space holds no slot any more, and counts them in `deleted_released`.

| Field | Type | Meaning |
| --- | --- | --- |
| `count` | integer | Number of entries in `instances`. |
| `deleted_released` | integer | Deleted synths whose Space holds no slot any more. They are listed only with `--all`. |
| `instances` | array of objects | One per synth, in the order of `created_at`: every one that is not deleted, every deleted one whose Space still holds a slot and, with `--all`, every other deleted one. |
| `instances[].id` | string | The synth's id. |
| `instances[].name` | string | Its name. |
| `instances[].sharing` | string | `private` or `shared`, as chosen when it was created; it never changes. |
| `instances[].status` | string | `provisioning` (its setting up did not finish; its creator sees it under "Not finished"), `active`, `suspended` (shown to people as Paused) or `deleted`. |
| `instances[].created_at` | string | ISO 8601. The Gateway removes a `provisioning` row 24 hours after this time. |
| `instances[].owner_id` | string or null | The owner's account id; null for a synth without an owner. |
| `instances[].previous_owner_id` | string or null | For a synth without an owner, who owned it when it lost its owner; null otherwise. |
| `instances[].ownerless_reason` | string or null | `account-off` (that person's account is turned off; they own it again when it is turned on) or `seat-released` (for good); null for a synth with an owner. |
| `instances[].ownerless_since` | string or null | When it lost its owner, ISO 8601; null for a synth with an owner. |
| `instances[].shared_with` | integer | The people the synth is shared with, its owner not counted: always 0 for a private synth, and 0 for a shared synth nobody was added to or everybody was removed from. |
| `instances[].upgrade_moved` | boolean | True once the synth's earlier files have moved into its before-upgrade folder (§ "Upgrading to synths"), and always for a synth created after the upgrade. |
| `instances[].space` | object | The nine fields that follow. Every synth has a Space from its creation; a `provisioning` row whose creation stopped before the assignment has `space` null. |
| `instances[].space.space_id` | string | The synth's Space. |
| `instances[].space.space_status` | string | `active` or `deleted`. The Space of a deleted synth is `deleted` too. |
| `instances[].space.space_generation` | integer | The Space's generation. |
| `instances[].space.slot_id` | string or null | The slot bound to the Space; null once the slot has been freed. |
| `instances[].space.max_bytes` | integer or null | The capacity the Space is bound to; null without a slot. |
| `instances[].space.used_bytes` | integer or null | Bytes in use; null without a slot or when the Space does not verify. |
| `instances[].space.verified` | boolean or null | Whether the Space verifies; null without a slot. |
| `instances[].space.reason` | string or null | The verification text when `verified` is false. |
| `instances[].space.release` | string or null | Null for a synth that is not deleted. For a deleted one: `pending`, the Space is deleted and still holds its slot, and the Gateway frees it by itself; `done`, the Space holds no slot. |
| `instances[].workspace` | object or null | Null when no sandbox record is open. Otherwise `attachment_id` (string), `phase` (`pending`, `active` or `fence_pending`), `container_id` (string or null), `container` (`running`, `exited`, `absent` or `unknown`), `host_id` (string: the Docker host that started it). `unknown` preserves a foreign host's unobservable container state or a preparation that returned no container ID; neither proves absence. Such records remain visible. |
| `instances[].execution` | string or null | `ready` or `unavailable`, for this synth; null for a `provisioning` or `deleted` one. |
| `instances[].execution_reason` | string or null | `host-replaced`, `space-unverified`, `operator-hold` or `storage-unavailable` when `execution` is `unavailable`. |
| `instances[].runs_in_flight` | integer | Replies and tasks of the synth in flight. |
| `instances[].attempts_unresolved` | integer | Attempts at the synth's tasks that are neither finished nor settled. |
| `instances[].last_run_at` | string or null | When its last run started, ISO 8601. |

Example:

```json
{"command": "list", "count": 2, "deleted_released": 0, "instances": [{"attempts_unresolved": 0, "created_at": "2026-10-20T08:31:07+00:00", "execution": "ready", "execution_reason": null, "id": "4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f", "last_run_at": "2026-11-03T09:14:02+00:00", "name": "Finance analyst", "owner_id": null, "ownerless_reason": "account-off", "ownerless_since": "2026-11-02T17:20:45+00:00", "previous_owner_id": "1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c", "runs_in_flight": 1, "shared_with": 3, "sharing": "shared", "space": {"max_bytes": 1073741824, "reason": null, "release": null, "slot_id": "5b6c7d8e9f0a4b1c8d2e3f4a5b6c7d8e", "space_generation": 4, "space_id": "8e21f4a6c0d94b7e8a5f3c1d2e6b9a70", "space_status": "active", "used_bytes": 429496729, "verified": true}, "status": "active", "upgrade_moved": true, "workspace": {"attachment_id": "a1b2c3d4e5f60718293a4b5c6d7e8f90", "container": "running", "container_id": "9b0e6c1d2f3a4b5c6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c", "host_id": "7b9c1e6f-4d2a-4c5e-9f0a-1b2c3d4e5f60", "phase": "active"}}, {"attempts_unresolved": 0, "created_at": "2026-10-22T10:05:44+00:00", "execution": null, "execution_reason": null, "id": "9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d", "last_run_at": "2026-11-01T15:40:12+00:00", "name": "Researcher", "owner_id": "6a7c8d9e-0f1a-4b2c-8d3e-4f5a6b7c8d9e", "ownerless_reason": null, "ownerless_since": null, "previous_owner_id": null, "runs_in_flight": 0, "shared_with": 0, "sharing": "private", "space": {"max_bytes": 1073741824, "reason": null, "release": "pending", "slot_id": "7d8e9f0a1b2c4d3e8f4a5b6c7d8e9f0a", "space_generation": 3, "space_id": "2c9d4e5f6a7b4c8d9e0f1a2b3c4d5e6f", "space_status": "deleted", "used_bytes": 1048576, "verified": true}, "status": "deleted", "upgrade_moved": true, "workspace": null}], "note": "2 synths listed; 0 deleted and released", "returncode": 0}
```

Refusal, exit 1, beside the common ones: `the Docker daemon did not answer: <text>`.

##### `status`

```bash
ai status
```

It independently observes the rendered plan, inventory and verified slots,
the Docker daemon, pool byte-coherence probe and hold file. Its process-checked
private Gateway receipt supplies the actual running lifetime used for counters;
missing or stale lifetime evidence refuses the command. It does not initialize
or inspect the live resident registry’s complete admission/accounting gate. Its
`execution` is derived from storage, configured counts and hold, and therefore
cannot certify that a new run will be admitted or reproduce live `/health` or
`/api/features` readiness. A run request still undergoes current admission.
Status exits 0 when it can provide this snapshot, including unavailable storage;
the document reports the state.

For each kind it reports the one allowance the Gateway, `/api/features` and the creation refusals all read: `prepared` is the number of slots of the kind in the inventory; `allowed_key` is what the keys call for, `HARTMESH_USERS` for `user`, `HARTMESH_SYNTHS` for `synth`, 1 for `company`; `in_use` is, for `user`, the seated accounts, and for `synth` the synths that are not deleted; `allowed` is the smaller of `prepared` and the larger of `allowed_key` and `in_use`; `free` is `allowed` less `in_use`. So a key lowered below use leaves `allowed` at `in_use`, a key lowered above use leaves surplus slots prepared, and a plan not finished leaves `allowed` at `prepared`. Screens show `allowed`; nothing shows `prepared`.

A Docker daemon that does not answer from inside the container is not a refusal of this verb: it is the state `unavailable` with the code `admission-failed`, and the fields that need the daemon are null.

| Field | Type | Meaning |
| --- | --- | --- |
| `storage` | string | `ready`, `incomplete` or `unavailable`, independently derived from the current storage snapshot. `incomplete` means fewer spaces than the keys call for, or a space that failed verification. |
| `storage_reason` | string or null | With `unavailable`: `disk-too-small`, `storage-pool-missing`, `inventory-unreadable`, `host-unqualified` or `admission-failed`. |
| `execution` | string | `ready`, `none`, `held` or `unavailable`, derived from storage/plan/hold; not proof of the live Gateway admission gate. |
| `reason` | string or null | With `unavailable`: `storage-unavailable`, and the storage reason is in `storage_reason`; with `none`: `agents-none`; with `held`: `operator-hold`. |
| `reason_text` | string or null | The text that follows the code in the start-up line. |
| `spaces` | object | One object per kind, `user`, `synth`, `company`, each with the seven fields that follow. A slot not yet relabelled from `assistant` or `employee` counts as `synth`. |
| `spaces.<kind>.allowed` | integer | The allowance of the kind, as above. For `synth` it is the company's total; what one person may own is `per_user`. |
| `spaces.<kind>.allowed_key` | integer | What the keys call for. |
| `spaces.<kind>.prepared` | integer | Slots of the kind in the inventory. |
| `spaces.<kind>.in_use` | integer | Seated accounts, or synths that are not deleted, or 1 for the company once its Space exists. |
| `spaces.<kind>.free` | integer | `allowed` less `in_use`. |
| `spaces.<kind>.unverified` | integer | Slots of the kind that fail verification. |
| `spaces.<kind>.capacity_bytes` | integer | The capacity the key sets for new Spaces of the kind. |
| `per_user` | integer | `HARTMESH_SYNTHS_PER_USER`. |
| `unclaimed` | object | Kind to count: slots bound to no Space that hold files or fail verification. Each is a slot to repair or to reclaim (§ "Full Spaces, the data disk, and unverified Spaces"). None of them is counted in `free`. |
| `surplus` | object | Kind to count: slots beyond `allowed_key` that are bound to nothing. |
| `reserved_bytes` | integer | The sum of the sizes of every slot in the inventory. |
| `required_bytes` | integer | What the keys call for, at their capacities. |
| `headroom_bytes` | integer | The larger of 4 GiB and 10 % of the data disk. |
| `data_disk` | object | `size_bytes`, `free_bytes` and `free_inodes` (integers). |
| `shortfall` | object or null | When the plan is not complete: `missing` (kind to count), `missing_bytes`, `fits` (boolean). Null when every Space the keys call for exists. |
| `hold` | object or null | When the hold file exists: `since` (string, ISO 8601, the file's modification time) and `reason` (string or null, its first line). Null otherwise. |
| `instances` | object | Synth counts (integers): `provisioning`, `active`, `suspended` and `deleted`, by status; `ownerless`, the active or paused synths without an owner; `private` and `shared`, the synths that are not deleted, by their sharing. |
| `owners_over_limit` | integer | People who own more synths than `HARTMESH_SYNTHS_PER_USER`; the Gateway names each at start. |
| `upgrade_moves_pending` | integer | Synths that are not deleted whose earlier files have not yet moved into their before-upgrade folder (§ "Upgrading to synths"). |
| `releases` | object | `pending` (integer: deleted Spaces of every kind whose slot the Gateway is still to free). |
| `sandbox_slots` | object | `limit` (integer: `sandbox.replicas`), `workspaces_running` and `chat_sandboxes_running` (integers, or null when the daemon did not answer: running containers named `hartmesh-space-…` and `deer-flow-sandbox-…`). |
| `runs_in_flight` | integer | Replies and tasks of synths in flight. |
| `attachments_active` | integer | Sandbox records that are not closed. |
| `attempts_unresolved` | integer | Attempts at synths' tasks neither finished nor settled. |
| `file_operations_pending` | integer | File operations and publications on Spaces of every kind with no recorded outcome. |
| `pending_operations` | array | First 200 pending operations, sorted by Space and operation ID. Each names the Space, operation, generation, action, owning instance (null for non-Homes), and all current attachment IDs with their mount generation, incarnation, Docker host, container and phase. |
| `pending_operations_truncated` | boolean | True when more rows exist. Use `ai pending` for the full paginated inventory. Each page returns `total`, `operations` and `next_after`. |
| `since_gateway_start` | object | `at` (string, ISO 8601: when the running Gateway started), `attachments_fenced` (object: fence reason to count, for records that the Gateway or an operator command closed since then), `work_attempts_settled` (integer), `file_operations_settled` (integer). |
| `host_id` | string or null | This VM's Docker engine ID; null when the daemon did not answer. |
| `foreign_hosts` | array of objects | Other Docker hosts named by sandbox records that are not closed: `host_id` (string), `attachments` (integer), `adopted` (boolean: whether `adopt-host` has recorded that host as replaced by this one). Empty when `host_id` is null. |
| `runtime` | string | The sandbox runtime, from `SANDBOX_RUNTIME`, or `default` when the key is unset. |

Example:

```json
{"attachments_active": 1, "attempts_unresolved": 0, "command": "status", "data_disk": {"free_bytes": 13314398617, "free_inodes": 3041203, "size_bytes": 52721533747}, "execution": "ready", "file_operations_pending": 0, "foreign_hosts": [], "headroom_bytes": 5272153374, "hold": null, "host_id": "7b9c1e6f-4d2a-4c5e-9f0a-1b2c3d4e5f60", "instances": {"active": 7, "deleted": 3, "ownerless": 1, "private": 4, "provisioning": 0, "shared": 3, "suspended": 0}, "note": "storage ready; synths ready; 1 runs in flight", "owners_over_limit": 0, "pending_operations": [], "pending_operations_truncated": false, "per_user": 5, "reason": null, "reason_text": null, "releases": {"pending": 1}, "required_bytes": 22548578304, "reserved_bytes": 22548578304, "returncode": 0, "runs_in_flight": 1, "runtime": "runsc", "sandbox_slots": {"chat_sandboxes_running": 0, "limit": 2, "workspaces_running": 1}, "shortfall": null, "since_gateway_start": {"at": "2026-11-03T08:00:11+00:00", "attachments_fenced": {"container-absent": 1, "idle": 1, "run-orphaned": 1}, "file_operations_settled": 0, "work_attempts_settled": 1}, "spaces": {"company": {"allowed": 1, "allowed_key": 1, "capacity_bytes": 1073741824, "free": 0, "in_use": 1, "prepared": 1, "unverified": 0}, "synth": {"allowed": 10, "allowed_key": 10, "capacity_bytes": 1073741824, "free": 3, "in_use": 7, "prepared": 10, "unverified": 0}, "user": {"allowed": 10, "allowed_key": 10, "capacity_bytes": 1073741824, "free": 3, "in_use": 7, "prepared": 10, "unverified": 0}}, "storage": "ready", "storage_reason": null, "surplus": {"company": 0, "synth": 0, "user": 0}, "unclaimed": {"company": 0, "synth": 0, "user": 0}, "upgrade_moves_pending": 0}
```

Refusals, exit 1: the common ones only.

##### `close-sandbox`

Use `ai close-workspace` when calling an older bundle. Existing scripts can keep that spelling. Both spellings follow the same checks and echo the verb used in `command`.

```bash
ai close-sandbox 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f
ai close-sandbox 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f --end-running-work --wait-seconds 60
```

It removes the container for one synth. A later run starts a new sandbox when it needs one. Use this command before resizing the synth's slot, to stop a malfunctioning sandbox or to make sure the Space is idle.

1. It finds the synth, whatever its status.
2. It reads the sandbox records of its Space that are not closed. With none, it stops: verdict `already_closed`, exit 0.
3. It reads the runs of that synth that are in flight. With one or more and no `--end-running-work`, it refuses.
4. For each record, it removes the sandbox container, its relay and its two networks, requires the Docker daemon to confirm that the container is gone, and marks the record closed with the reason `operator`, this Docker host as the one that closed it, and the time. It cancels no run and starts no container.
5. It waits, for at most `--wait-seconds`, until every run found in step 3 has ended and every unfinished attempt at a task of that synth is settled. It settles nothing itself. The Gateway does both: it ends each run of the closed sandbox at the run's next model call and then settles its attempt as failed with the reason `operator`; an unfinished attempt that has no run in flight is settled at the Gateway's next pass, within 60 seconds. A run that is waiting for a long answer of the model, or for a tool that does not use the sandbox, ends only after that; when the wait runs out first, it is listed in `runs_unconfirmed`.

| Field | Type | Meaning |
| --- | --- | --- |
| `instance_id` | string | The synth. |
| `verdict` | string | `closed`; `already_closed`; or `unconfirmed`, when the daemon did not confirm a removal. |
| `attachments` | array of objects | Each record this command closed: `attachment_id` (string), `container_id` (string or null), `fence_reason` (string: `operator`, or `host-replaced` for a record of a Docker host that `adopt-host` has recorded as replaced), `fenced_at` (string, ISO 8601). |
| `attachments_unconfirmed` | array of strings | Ids of the records whose container the daemon did not confirm gone. They stay open. |
| `runs_found` | integer | Runs in flight when the command started. |
| `runs_ended` | integer | Of those, the runs that had ended when the command returned. |
| `runs_unconfirmed` | array of strings | Ids of the runs that had not ended when the wait ran out. |
| `attempts_settled` | array of objects | The attempts at tasks the Gateway settled during the wait: `attempt_id`, `work_id` (strings), `run_id` (string or null), `reason` (string or null: the stored containment reason; null when the attempt completed normally during the wait). |
| `attempts_unconfirmed` | array of strings | Ids of the attempts still unfinished when the wait ran out. |
| `waited_seconds` | number | How long step 5 waited. |

Example, with `--end-running-work` while a synth's task was running:

```json
{"attachments": [{"attachment_id": "a1b2c3d4e5f60718293a4b5c6d7e8f90", "container_id": "9b0e6c1d2f3a4b5c6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c", "fence_reason": "operator", "fenced_at": "2026-11-03T09:20:41+00:00"}], "attachments_unconfirmed": [], "attempts_settled": [{"attempt_id": "77aa0b1c2d3e4f5a8b6c7d8e9f0a1b2c", "reason": "operator", "run_id": "0c3e9a1b-2d4f-4a6c-8e0b-1d3f5a7c9e2b", "work_id": "5d10a2b3c4d54e6f8a7b9c0d1e2f3a4b"}], "attempts_unconfirmed": [], "command": "close-sandbox", "instance_id": "4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f", "note": "the sandbox for 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f closed. 1 container removed. 1 run ended. A later reply starts a new sandbox if needed.", "returncode": 0, "runs_ended": 1, "runs_found": 1, "runs_unconfirmed": [], "verdict": "closed", "waited_seconds": 3.4}
```

Refusals, exit 1, beside the common ones:

- `no synth has id 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f`
- `4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f has 1 run in flight; wait for it to end or pass --end-running-work`
- `attachment a1b2c3d4e5f60718293a4b5c6d7e8f90 was started by Docker host 0d6c2b1e-8f3a-4c7d-9e5b-2a1f0c3d4e6f, not this one; see adopt-host`
- `the Docker daemon did not answer: <text>`

Exit 2, with what was done in the document:

- a run in `runs_unconfirmed` or an attempt in `attempts_unconfirmed`: the sandbox is closed, and the note ends `1 run had not ended after 120 s; the Gateway settles its attempt when it ends; run the command again to see`. Such a run is waiting for the model or for a tool that does not use the sandbox, and the Gateway ends it at its next model call.
- verdict `unconfirmed`, with the note `the Docker daemon did not confirm that container 9b0e6c1d2f3a is gone; its record is not marked closed; run the command again`: the removal was asked for and its outcome is unknown.

##### `verify`

```bash
ai verify
```

It does what the Gateway does at its start, in a process of its own, as the Gateway's user: it loads the inventory, verifies every slot, and runs the proof that the Docker daemon reads the pool, which starts and removes one short-lived container named `hartmesh-probe-<nonce>`. It also says what each slot is used for, from the database, and compares the inventory with the plan of the keys. It changes nothing else, and it never runs `storage-init`. Use it after a repair, before restarting the Gateway, to find a surplus or unclaimed slot, and to read a Space's `used_bytes`.

| Field | Type | Meaning |
| --- | --- | --- |
| `pool` | object | `path` (string), `probe` (`ok` or `failed`), `probe_error` (string or null). |
| `plan` | object | Kind to `{allowed_key, prepared, in_use}`, as `status` computes them. |
| `spaces` | array of objects | One per slot of the inventory, and one per slot that a Space is bound to and the inventory no longer lists. The twelve fields that follow. |
| `spaces[].slot_id` | string | The slot. |
| `spaces[].kind` | string | Its kind from the inventory; null for a slot the inventory no longer lists. A slot an earlier release prepared and storage preparation has not yet relabelled shows `assistant` or `employee`, and is counted as `synth` in `plan`. |
| `spaces[].listed` | boolean | Whether the inventory lists it. |
| `spaces[].state` | string | `verified` or `unverified`. |
| `spaces[].reason` | string or null | The verification text when `state` is `unverified` (§ "Full Spaces, the data disk, and unverified Spaces"). |
| `spaces[].use` | string | `user`, `synth` or `company`: bound to a Space of that kind that is not deleted; `releasing`: bound to a deleted Space, which the Gateway frees by itself; `surplus`: bound to nothing, verified and empty, beyond what the key of its kind calls for; `unclaimed`: bound to nothing and holding files or unverified; a free slot within the key is `free`. |
| `spaces[].holder_id` | string or null | The account id, the synth's id or `company`, for a bound slot. |
| `spaces[].space_id` | string or null | The Space the slot is bound to. |
| `spaces[].space_status` | string or null | That Space's status: `active`, `archived` or `deleted`. |
| `spaces[].used_bytes` | integer or null | Bytes in use; null when the slot does not verify. |
| `spaces[].max_bytes` | integer | The slot's capacity. |
| `spaces[].empty` | boolean or null | Whether `data/` and `control/` are both empty; null when the slot does not verify. |
| `verified` | integer | Listed slots that verified. |
| `total` | integer | Slots in the inventory. |
| `unclaimed`, `surplus` | integers | Slots whose `use` is `unclaimed`, and `surplus`. |

Example:

```json
{"command": "verify", "plan": {"company": {"allowed_key": 1, "in_use": 1, "prepared": 1}, "synth": {"allowed_key": 10, "in_use": 7, "prepared": 10}, "user": {"allowed_key": 10, "in_use": 7, "prepared": 10}}, "note": "20 of 21 Spaces verified; 1 unclaimed; 0 surplus", "pool": {"path": "/srv/hartmesh/spaces", "probe": "ok", "probe_error": null}, "returncode": 2, "spaces": [{"empty": false, "holder_id": "1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c", "kind": "user", "listed": true, "max_bytes": 1073741824, "reason": null, "slot_id": "3f2a9c0d5b7e4f1a8c6d2e0b9a7f5c31", "space_id": "0b1c2d3e4f5a4b6c8d7e9f0a1b2c3d4e", "space_status": "active", "state": "verified", "use": "user", "used_bytes": 214748364}, {"empty": null, "holder_id": null, "kind": "synth", "listed": true, "max_bytes": 1073741824, "reason": "Backing must be an independent provider-mounted ext4 filesystem with nodev/nosuid", "slot_id": "6e7f8a9b0c1d4e2f8a3b4c5d6e7f8a9b", "space_id": null, "space_status": null, "state": "unverified", "use": "unclaimed", "used_bytes": null}], "surplus": 0, "total": 21, "unclaimed": 1, "verified": 20}
```

The example lists two of the 31 entries. Exit 0 when every slot verified and the proof passed. Exit 2 when a slot is `unverified` or `probe` is `failed`.

Refusals, exit 1, beside the common ones:

- `no inventory at /srv/hartmesh/spaces/inventory.v2.json; run: storage-init prepare`
- `the inventory cannot be loaded: <the Gateway's text>`

##### `export`

```bash
ai export 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f
ai export 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f --end-running-work
```

It writes one synth's Space to a tar file on the data disk. It acts on synths alone; a person's files are the person's "Download all my data", and Shared is in the snapshot. In order:

1. It finds the synth and its Space, requires a status other than `deleted`, and verifies the Space.
2. It refuses unless the data disk keeps 1 GiB free after an archive as large as the Space's used bytes, which is the rule of the account export (§ "Download all my data").
3. It closes the sandbox exactly as `close-sandbox` does in its steps 2 to 5, with the same refusal while a run is in flight and the same two flags.
4. Holding the Space's row lock, so that no sandbox starts meanwhile, it archives everything under `data/` into `/srv/hartmesh/home/agent-exports/<id>-<UTC time>.tar`, mode `0600`, owner 1000, without following a link out of the Space, and computes the SHA-256. New sandbox admission and Gateway file publication serialize behind this Space lock. An upload may be received/spooled meanwhile, but its publication waits until the export’s lock is released; it is not promised inclusion in that archive.

The directory is deliberately not `home/exports/`, which the Gateway empties at every start. Nothing deletes an export; remove it once it is copied.

| Field | Type | Meaning |
| --- | --- | --- |
| `instance_id` | string | The synth. |
| `verdict` | string | `exported`. |
| `space` | object | `space_id`, `slot_id` and `kind` (strings). |
| `path` | string | The archive. |
| `bytes` | integer | Its size. |
| `files` | integer | Entries archived. |
| `sha256` | string | Its SHA-256, 64 hexadecimal characters. |
| `workspace_closed` | boolean | Whether a sandbox record was open and this command closed it. |
| `attachments` | array of objects | The records this command closed, as for `close-sandbox`. |
| `attachments_unconfirmed` | array of strings | Always empty in a document of this verb: a removal the daemon did not confirm is a refusal here. |
| `runs_found` | integer | Runs in flight when the command started. |
| `runs_ended` | integer | Of those, the runs that had ended when the command returned. |
| `runs_unconfirmed` | array of strings | Ids of the runs that had not ended when the wait ran out. |
| `attempts_settled` | array of objects | As for `close-sandbox`. |
| `attempts_unconfirmed` | array of strings | As for `close-sandbox`. |
| `waited_seconds` | number | How long the wait of step 3 lasted. |

Example:

```json
{"attachments": [{"attachment_id": "a1b2c3d4e5f60718293a4b5c6d7e8f90", "container_id": "9b0e6c1d2f3a4b5c6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c", "fence_reason": "operator", "fenced_at": "2026-11-03T09:25:01+00:00"}], "attachments_unconfirmed": [], "attempts_settled": [], "attempts_unconfirmed": [], "bytes": 432643891, "command": "export", "files": 1820, "instance_id": "4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f", "note": "files of 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f exported: 1820 entries, 412.6 MiB; nothing deletes this file", "path": "/srv/hartmesh/home/agent-exports/4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f-20261103T092502Z.tar", "returncode": 0, "runs_ended": 0, "runs_found": 0, "runs_unconfirmed": [], "sha256": "9d1f0a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7", "space": {"kind": "synth", "slot_id": "5b6c7d8e9f0a4b1c8d2e3f4a5b6c7d8e", "space_id": "8e21f4a6c0d94b7e8a5f3c1d2e6b9a70"}, "verdict": "exported", "waited_seconds": 0.0, "workspace_closed": true}
```

Refusals, exit 1, beside the common ones; a refusal after step 3 leaves the sandbox closed and no file:

- `no synth has id 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f`
- `4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f has no files yet (status provisioning)`
- `4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f is deleted; its files were deleted with it`
- `space 8e21f4a6c0d94b7e8a5f3c1d2e6b9a70 (slot 5b6c7d8e9f0a4b1c8d2e3f4a5b6c7d8e) is unverified: <text>; see storage-init verify`
- `the archive needs 0.4 GiB and would leave the data disk under 1 GiB free`
- `4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f has 1 run in flight; wait for it to end or pass --end-running-work`
- `attachment a1b2c3d4e5f60718293a4b5c6d7e8f90 was started by Docker host 0d6c2b1e-8f3a-4c7d-9e5b-2a1f0c3d4e6f, not this one; see adopt-host`
- `the Docker daemon did not confirm that container 9b0e6c1d2f3a is gone; nothing was exported; run the command again`
- `the Docker daemon did not answer: <text>`
- `Backup does not support special filesystem nodes`: the Space holds a device file or a named pipe.
- `Backup exceeds the supported entry count`: the Space holds more than 100,000 entries.

Exit 2: a run in `runs_unconfirmed` or an attempt in `attempts_unconfirmed`. The archive is written and complete, because the sandbox was closed before it was made; only the Gateway's settlement had not finished when the wait ran out.

An exit-1 failure after sandbox closure does not reopen it or roll back earlier
effects. The operational-failure note preserves the original error and fields.
A successfully published archive is retained even if later Gateway settlement
remains unconfirmed; use its recorded path/hash and current command state.

##### `assign-owner`

```bash
ai assign-owner 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f --email lee@example.com
ai assign-owner 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f --issuer https://login.example.com --subject sub-lee
```

It is for one situation: a synth whose owner has left, at a customer where no administrator can sign in. An administrator who can sign in assigns owners in the product, one synth or several at once, and that is the usual way. The person named becomes the owner at once, even when that takes them above `HARTMESH_SYNTHS_PER_USER`, and can change, share or delete the synth in the product. The previous owner keeps access as a person the synth is shared with, unless their seat was released. The command gives nobody a right on the synth's files and restarts nothing.

The person is named as the account commands name one: by the identity provider's issuer and subject, or by `--email`, which must resolve to exactly one account. It takes no `--end-running-work` or `--wait-seconds`: it closes no sandbox and waits for nothing. By the host's authority it performs the product's owner assignment on one synth whose status is `active` or `suspended`, in one transaction that first holds the person's key, then the synth's row:

1. If the synth's owner is already the person named, it answers `unchanged`, exit 0, and changes nothing, so a repeat is safe.
2. It requires that the synth has no owner. A synth owned by someone else is refused with `not-ownerless`.
3. It requires that the person's account is turned on.
4. It makes the person the owner, recorded as assigned by nobody and not yet seen by the new owner.
5. It removes the person from the people the synth is shared with, if they were among them, and adds the previous owner to them, unless the previous owner's seat is released.
6. It records the change in the synth's history as `assign-owner`, with this VM's Docker engine ID as `operator_host_id`.

It does not check `HARTMESH_SYNTHS_PER_USER`. The person may own more synths than the key allows afterwards; they keep them all, and can create one or receive one by hand-over only once they own fewer. It does not check whether an administrator can sign in.

| Field | Type | Meaning |
| --- | --- | --- |
| `instance_id` | string | The synth. |
| `verdict` | string | `assigned` or `unchanged`. |
| `previous_owner` | object or null | `id`, `email` (string or null), `reason` (`account-off` or `seat-released`), `kept_access` (boolean: they are now a person the synth is shared with); null with `unchanged`. |
| `owner` | object | `id`, `email`, and `issuer` and `subject` (null for a local account). |
| `owned`, `per_user` | integers | Synths the person owns afterwards, and `HARTMESH_SYNTHS_PER_USER`. `owned` may be above `per_user`. |
| `lifecycle_operation_id` | string or null | The recorded change; null with `unchanged`. |

When `owned` is above `per_user`, the note adds `lee@example.com now owns 6 synths, above HARTMESH_SYNTHS_PER_USER=5; they keep them all and can create one or receive one by hand-over only once they own fewer than 5`.

Example:

```json
{"command": "assign-owner", "instance_id": "4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f", "lifecycle_operation_id": "c7d8e9f0a1b24c3d8e5f6a7b8c9d0e1f", "note": "lee@example.com owns synth 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f now; the previous owner keeps access", "owned": 2, "owner": {"email": "lee@example.com", "id": "6a7c8d9e-0f1a-4b2c-8d3e-4f5a6b7c8d9e", "issuer": "https://login.example.com", "subject": "sub-lee"}, "per_user": 5, "previous_owner": {"email": "pat@example.com", "id": "1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c", "kept_access": true, "reason": "account-off"}, "returncode": 0, "verdict": "assigned"}
```

Refusals, exit 1, beside the common ones:

- `no synth has id 4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f`
- `4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f has an owner: its owner hands it to another person in the product, or an administrator changes its owner there`, with `reason` `not-ownerless`
- `4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f is deleted`
- `4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f is not set up yet (status provisioning)`
- `the account of subject 'sub-lee' is turned off; an owner must be able to sign in`, with `reason` `person-unavailable`
- `no account exists for subject 'sub-lee' at issuer 'https://login.example.com'`
- `2 accounts have subject 'sub-lee' at this issuer; address one of them by --email`
- `no account, or more than one, holds the address 'lee@example.com'`
- `give --issuer and --subject, or --email`
- `--email cannot be combined with --issuer or --subject`
- `the Docker daemon did not answer: <text>`


##### `delete`

```bash
ai delete 9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d
ai delete 9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d --end-running-work --wait-seconds 60
```

It is for two situations. The first is a synth that has no owner, at a customer where no administrator can sign in to assign one. The second is a private synth whose owner's account is turned off: deleting it frees its place in the company's limit without releasing the person's seat. A synth whose owner can sign in is refused: only that owner deletes it, in the product. Nothing brings a deleted synth back, so run `export` first when the customer wants its files. It also takes `--end-running-work` and `--wait-seconds`. In order:

1. It finds the synth.
2. It requires that the synth has no owner, or that it is a private synth whose owner's account is turned off; otherwise it refuses with the reason `owner-active`. That is a private synth whose owner can sign in, and every shared synth that has an owner, since a shared synth whose owner's account is turned off has no owner. An account that is on but cannot sign in yet counts as on. It does not check whether an administrator can sign in.
3. It refuses a synth whose setting up did not finish. For one that is already deleted it goes on with step 6.
4. It closes the sandbox exactly as `close-sandbox` does in its steps 2 to 5, with the reason `operator`, the same refusal while a run is in flight and the same two flags. When the wait runs out while a run has not ended or an attempt is not settled, it stops there: verdict `workspace_closed`, exit 2, and nothing is deleted. Running it again continues from there.
5. By the host's authority, in one transaction, it marks the synth and its Space deleted. For a synth with an owner it first holds the owner's key, then checks again under the synth's row lock that the owner is the same and that the owner's account is still turned off, so turning the account on cannot slip in between the check and the deletion: it either finds the synth deleted, or the command refuses with `owner-active`. The deletion is recorded as an act of the host on behalf of the owner, or of the previous owner for a synth without an owner, not as an act of a person. From this moment the synth is in nobody's list and counts toward no number. With mem0 as the memory service it then has mem0 remove what the synth remembered, for at most 30 seconds. If something may be left, the document has `memory_left` and the synth is deleted all the same: remove those records in mem0 by hand, since a second run of the command does not ask again. A failure in a later step carries `memory_left` too. Before it asks mem0, the command writes every name to stderr, for the case that it is stopped while it waits.
6. It does not free the slot itself. The running Gateway does, at the next pass of its 60-second task, exactly as it completes a deletion that a person started: it empties the slot and removes its tie to the Space, and the slot is then free for the next synth. The verb waits for that, for at most `--wait-seconds` again, and reports what it finds. When the Gateway has freed the slot it writes `agents: synth 9a8b… deleted by the operator; space 7d8e… released`.

The Gateway frees the slot, and not the verb, because the Gateway keeps its own list of the slots in use: a slot freed behind it would stay taken until its next restart. For the same reason the release waits while storage is `unavailable` for the deployment (§ "Reading the start-up lines").

A run in flight is treated as by every verb that closes a sandbox. Without `--end-running-work` the verb refuses while a reply or a task of that synth is in flight, and nothing is changed. With it, the verb closes the sandbox with the reason `operator`, the Gateway ends each run at the run's next model call and settles its attempt as failed with that reason, and the deletion goes ahead only once every such run has ended and every such attempt is settled. A private synth starts no run while its owner's account is turned off, so only work that was in flight at that moment is concerned.

Afterwards `list` shows the synth only with `--all`. While its slot is not free yet, `list` still shows it without the flag, with `"release": "pending"`.

| Field | Type | Meaning |
| --- | --- | --- |
| `instance_id` | string | The synth. |
| `verdict` | string | `deleted`; `already_deleted`, when it was deleted before this run; or `workspace_closed`, when the work had not ended within the wait and nothing was deleted. |
| `owner` | object or null | For a private synth whose owner's account is turned off, that owner: `id` (string), `email` (string or null). Null for a synth without an owner. |
| `previous_owner` | object or null | For a synth without an owner, who owned it: `id` (string), `email` (string or null), `reason` (`account-off` or `seat-released`). Null otherwise. |
| `space` | object | The four fields that follow. |
| `space.space_id` | string | The synth's Space. |
| `space.slot_id` | string or null | The slot the Space held when the command started; null when it held none any more. |
| `space.release` | string or null | As in `list`: `done`, the Space holds no slot any more; `pending`, the Gateway had not freed the slot when the wait ran out. Null with `workspace_closed`. |
| `space.use` | string or null | What `verify` says of that slot when the command returns: `free` (or `surplus`), emptied and free for the next synth; `synth`, nothing was deleted, or another synth has taken the slot already; `releasing`, not freed yet; `unclaimed`, released without being emptied. Null without a slot. |
| `workspace_closed` | boolean | Whether a sandbox record was open and this command closed it. |
| `attachments` | array of objects | The records this command closed, as for `close-sandbox`. |
| `attachments_unconfirmed` | array of strings | Always empty in a document of this verb: a removal the daemon did not confirm is a refusal here. |
| `runs_found` | integer | Runs in flight when the command started. |
| `runs_ended` | integer | Of those, the runs that had ended when the command returned. |
| `runs_unconfirmed` | array of strings | Ids of the runs that had not ended when the wait ran out. |
| `attempts_settled` | array of objects | As for `close-sandbox`. |
| `attempts_unconfirmed` | array of strings | As for `close-sandbox`. |
| `waited_seconds` | number | How long the waits of steps 4 and 6 lasted together. |
| `memory_left` | array of strings | Only when the memory service may still hold something of the synth: under which `user_id`s. |

Example:

```json
{"attachments": [], "attachments_unconfirmed": [], "attempts_settled": [], "attempts_unconfirmed": [], "command": "delete", "instance_id": "9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d", "note": "synth 9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d deleted; slot 7d8e9f0a1b2c4d3e8f4a5b6c7d8e9f0a emptied and free for the next synth", "owner": {"email": "sam@example.com", "id": "3d4e5f6a-7b8c-4d9e-8f0a-1b2c3d4e5f6a"}, "previous_owner": null, "returncode": 0, "runs_ended": 0, "runs_found": 0, "runs_unconfirmed": [], "space": {"release": "done", "slot_id": "7d8e9f0a1b2c4d3e8f4a5b6c7d8e9f0a", "space_id": "2c9d4e5f6a7b4c8d9e0f1a2b3c4d5e6f", "use": "free"}, "verdict": "deleted", "waited_seconds": 41.0, "workspace_closed": false}
```

Exit 0: verdict `deleted` or `already_deleted`, with `space.release` `done` and a `space.use` other than `unclaimed`.

Refusals, exit 1, beside the common ones. A late failure can leave a sandbox closed or deletion committed; `failed; run the verb again` preserves that uncertainty. Inspect the current synth and release state before retrying:

- `no synth has id 9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d`
- `9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d has an owner who can sign in: its owner deletes it in the product`; the document also carries `reason` with the value `owner-active`
- `9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d is not set up yet (status provisioning); the Gateway removes it 24 hours after it was created`
- `9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d has 1 run in flight; wait for it to end or pass --end-running-work`
- `attachment a1b2c3d4e5f60718293a4b5c6d7e8f90 was started by Docker host 0d6c2b1e-8f3a-4c7d-9e5b-2a1f0c3d4e6f, not this one; see adopt-host`
- `the Docker daemon did not confirm that container 9b0e6c1d2f3a is gone; nothing was deleted; run the command again`
- `the Docker daemon did not answer: <text>`
- `9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d was not deleted: <text>`: the deletion itself was refused, and `<text>` says why, for example an attachment that is not fenced, or a generation that is exhausted.

A refusal of the second kind carries `reason` beside the four fields of every refusal:

```json
{"command": "delete", "error": "9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d has an owner who can sign in: its owner deletes it in the product", "note": "refused; nothing was changed", "reason": "owner-active", "returncode": 1}
```

Exit 2, with what was done in the document:

- verdict `workspace_closed`, with the note `sandbox of 9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d closed; 1 run had not ended after 120 s; nothing was deleted; run the command again`.
- `space.release` `pending`, with a note that ends `the Gateway had not freed slot 7d8e9f0a1b2c4d3e8f4a5b6c7d8e9f0a after 120 s; ai list shows when it has`. The synth is deleted. The Gateway frees the slot at a later pass or at its next start; while it cannot, its journal says why (§ "Full Spaces, the data disk, and unverified Spaces").
- `space.use` `unclaimed`, with a note that ends `slot 7d8e9f0a1b2c4d3e8f4a5b6c7d8e9f0a could not be verified and was released without being emptied; reclaim it with: storage-init forget 7d8e9f0a1b2c4d3e8f4a5b6c7d8e9f0a --discard`. The synth is deleted, and the Gateway has written its line for such a slot. Reclaim the slot as § "Full Spaces, the data disk, and unverified Spaces" says. A repeat of the command finds no slot tied to the Space and answers `already_deleted` with exit 0; `ai verify` goes on showing the slot until it is reclaimed.

##### `adopt-host`

```bash
ai adopt-host --from 0d6c2b1e-8f3a-4c7d-9e5b-2a1f0c3d4e6f --acknowledge-old-host-gone
```

It records the operator's statement that the Docker host named by `--from` no longer exists and that this VM has taken its place. It is used once after a restore onto a VM whose Docker engine has another identity, when the Gateway's line asks for it (§ "Backup and restore"). The value of `--from` is the id that line prints, which `ai status` repeats under `foreign_hosts`. It concerns synths alone: a chat sandbox is recorded by no attachment. In order:

1. It reads this VM's Docker engine ID.
2. It counts the sandbox records that are not closed and name the old host.
3. Without `--acknowledge-old-host-gone` it refuses and reports the count.
4. With the flag it writes one row to `storage_host_replacements`: the old id, this id, the count and the time. A row that already exists gives verdict `already_adopted`, exit 0.

It closes nothing itself. At its next start the Gateway closes each of those records, with the reason `host-replaced`, once its own daemon confirms that no such container exists here, and settles the attempts at synths' tasks that were running in them. Run `hm restart gateway` after it.

| Field | Type | Meaning |
| --- | --- | --- |
| `from` | string | The old Docker host. |
| `host_id` | string | This VM's Docker engine ID. |
| `acknowledged` | boolean | Whether the flag was given. |
| `attachments_named` | integer | Sandbox records, not closed, that name the old host. |
| `verdict` | string | `adopted` or `already_adopted`. |

Example:

```json
{"acknowledged": true, "attachments_named": 3, "command": "adopt-host", "from": "0d6c2b1e-8f3a-4c7d-9e5b-2a1f0c3d4e6f", "host_id": "7b9c1e6f-4d2a-4c5e-9f0a-1b2c3d4e5f60", "note": "Docker host 0d6c2b1e-8f3a-4c7d-9e5b-2a1f0c3d4e6f recorded as replaced by 7b9c1e6f-4d2a-4c5e-9f0a-1b2c3d4e5f60; 3 attachments are closed at the next Gateway start", "returncode": 0, "verdict": "adopted"}
```

Refusals, exit 1, beside the common ones:

- `3 attachments are held by Docker host 0d6c2b1e-8f3a-4c7d-9e5b-2a1f0c3d4e6f; confirm that VM is powered off or destroyed, then pass --acknowledge-old-host-gone`; the document also carries `attachments_named`
- `0d6c2b1e-8f3a-4c7d-9e5b-2a1f0c3d4e6f is this Docker host; there is nothing to adopt`
- `no attachment names Docker host 0d6c2b1e-8f3a-4c7d-9e5b-2a1f0c3d4e6f; hosts on record: 7b9c1e6f-4d2a-4c5e-9f0a-1b2c3d4e5f60`
- `give --from <Docker engine ID>`
- `the Docker daemon did not answer: <text>`

##### `settle`

```bash
ai settle --space 0b1c2d3e4f5a4b6c8d7e9f0a1b2c3d4e --operation 6e2d7f8a9b0c4d1e8f2a3b4c5d6e7f80
ai settle --space 9c4d1e6f8a0b4c2d9e7f5a3b1c8d6e40 --operation 6e2d7f8a9b0c4d1e8f2a3b4c5d6e7f80 --discard
```

The Gateway records an operation before it changes a Space. `ai status` counts pending operations and `ai pending` lists their Space and operation IDs. A zero count describes the instant of that check. At startup and in its periodic pass, the Gateway settles a registered feature workflow as failed if its private receipt was never created. It checks Shared publications against the chosen folder, staged inode and content. For a removal it uses the journal, the publication record and the public path. Other Shared files remain readable while an interrupted removal waits. A live writer still holds the Space lock.

An older Share can leave a visible file before recording which inode it published. A matching filename alone cannot identify that copy. In this case, or when recorded evidence is damaged, the operation stays pending and blocks writes on the affected Space. The operator can inspect it with this command.

1. It finds the row by Space and operation id and requires the phase `pending`.
2. It prints the row's facts under `request`, the receipt under `receipt` when one exists, and what the folder holds under `files`, so that the operator can read them before acting; with neither flag it stops here when the settlement would raise, verdict `unsettled`, exit 2.
3. Without `--discard` it runs the Gateway's own settlement for the row's kind under the host workflow lock. For an interrupted direct write whose effect cannot be established, it records `failed` with resolution `host-unconfirmed`. Inspect the target before starting a new operation. The original write may have landed.
4. With `--discard`, after the operator has inspected the receipt and the files, it marks the row `failed` with the resolution `host-discarded` and changes no file. What the operation had already written stays where it is; a publication that half-landed is then a file in `shared/` with no record, which the Shared tab lists as a file nobody published and an administrator can remove.

| Field | Type | Meaning |
| --- | --- | --- |
| `space_id`, `operation_id` | strings | The row. |
| `kind` | string | The Space's kind. |
| `namespace` | string or null | `hm.shared`, `hm.my-files`, `hm.projects` for a feature workflow; null for a file write. |
| `action` | string | The row's `request.action`: `write`, `put`, `mkdir`, `rename`, `remove` or `feature-workflow`. |
| `on_behalf_of` | string or null | The person on whose behalf the host wrote, for a host-written row. |
| `request` | object | The row's request as stored. |
| `receipt` | object or null | The receipt's content, or null when none exists. |
| `files` | array of strings or null | Names under the target folder. An empty array means missing or empty. Null means the folder could not be listed safely. |
| `shared_folder` | string | Folder relative to Shared for a recognized publication or removal. The empty string is its root. |
| `publication_matches` | object or null | For visible candidate names, true means the live publication record matches both size and content. False means no matching record was found. Null indicates that the comparison could not be made. These observations precede settlement. |
| `verdict` | string | `settled-complete`, `settled-failed`, `settled-unconfirmed`, `discarded` or `unsettled`. |
| `resolution` | string or null | The recorded resolution, including `host-settled`, `host-reconciled`, `host-unconfirmed` and `host-discarded`. Unrecognized resolutions retain their original value and report `settled-unconfirmed`. Null with `unsettled`. |

Selected fields from a successful settlement appear below. The file was visible before settlement and had no matching publication record at the time of inspection.

```json
{
  "command": "settle",
  "action": "feature-workflow",
  "namespace": "hm.shared",
  "operation_id": "6e2d7f8a9b0c4d1e8f2a3b4c5d6e7f80",
  "space_id": "9c4d1e6f8a0b4c2d9e7f5a3b1c8d6e40",
  "shared_folder": "reports",
  "files": ["q3-review.pdf"],
  "publication_matches": {"q3-review.pdf": false},
  "verdict": "settled-complete",
  "resolution": "host-reconciled",
  "returncode": 0
}
```

Refusals, exit 1, beside the common ones:

- `no file operation 6e2d7f8a9b0c4d1e8f2a3b4c5d6e7f80 on space 9c4d1e6f8a0b4c2d9e7f5a3b1c8d6e40`
- `file operation 6e2d7f8a9b0c4d1e8f2a3b4c5d6e7f80 is already complete`, or `already failed`. For a terminal `host-unconfirmed` or unfamiliar resolution the refusal also returns `settled-unconfirmed` and the recorded resolution.
- `space 9c4d1e6f8a0b4c2d9e7f5a3b1c8d6e40 is unverified: <text>; see storage-init verify`
- `another workflow holds the lock of space 9c4d1e6f8a0b4c2d9e7f5a3b1c8d6e40; run the command again in a moment`

Exit 2: verdict `unsettled`, with the note `publication 6e2d7f8a9b0c4d1e8f2a3b4c5d6e7f80 cannot be settled: <text>; inspect receipt and files, then run with --discard to record it as failed`. Nothing was changed.

### Changing the counts and capacities

Raising `HARTMESH_SYNTHS` or `HARTMESH_USERS` prepares the missing slots at the
next `up`, if the whole addition fits the disk. Lowering a count removes
nothing. A company over `HARTMESH_SYNTHS` keeps every synth, and can add none
until it is below the key. A person who owns more than
`HARTMESH_SYNTHS_PER_USER` keeps every synth, and can create none or receive
none by hand-over until they own fewer. An administrator's assignment, and
`ai assign-owner`, are not limited by the key, so they can take a person above
it. With `HARTMESH_SYNTHS_PER_USER=0` nobody can create a synth or receive one
by hand-over. With `HARTMESH_SYNTHS=0` synths are off: existing ones keep their
files and do not run.

A larger `HARTMESH_SYNTH_STORAGE_GIB` applies to new slots. Existing slots grow
with an offline `si resize --kind synth <GiB>`: stop the Gateway, remove the
sandbox containers that hold the slots, run the command and start again with
`hm up -d --wait`. A smaller capacity affects future preparation only. An
interrupted growth is continued with the same command; a smaller target cannot
truncate an already extended image.

Free slots beyond what the key calls for are surplus, and `ai verify` shows
them with `use` `surplus`. To return one to the data disk, stop the Gateway,
run `si forget <slot>`, and start again. Deleting a synth marks its Space
deleted, and the Gateway removes the files before the slot serves the next
synth. A deleted synth cannot be restored. If `space_released` is false,
cleanup remains unconfirmed; the product checks the release for up to three
minutes without claiming that elapsed time proves completion. An unverified
slot remains unavailable until operator repair.

### Seats, and the account of a person who has left

Every new account takes one seat, including setup-pending accounts, whether
created in Settings, registration, sign-on or the `add_user` tool. Creation past
the allowance returns `no_seats_left`. Settings explains the count and provider
support; existing accounts are not removed when the configured count is lower.
Each eligible account receives its User Space and company READ/EXPORT grant
after account commit; assignment failure preserves the account and is retried
by maintenance.

**`accounts release-seat` deletes the account and everything that is only this
person's, for good.** It does not ask first and does not show beforehand what it
will delete. Earlier versions kept the person's conversations and history; this
one does not. The same holds when you repeat it for an account that an earlier
version released: what was kept then is deleted now. Nothing is deleted for such
an account by the upgrade itself, only when somebody asks for it.

These stay:

- conversations somebody else is in, with what the person wrote there and the
  files, also while that colleague is turned off;
- shared synths, without an owner, and Shared publications;
- the account's ID, how it signed in, and the record of who turned it off or
  deleted it. An account of the company's sign-in also keeps its name and address,
  so that a returning sign-in is refused. One with a password keeps neither;
- company connections the person created;
- files that do not say whose they are (`wechat`, `acp-workspace`), and backups.

Turning an account off keeps its seat, its Space and everything else. Before you
release it, confirm the administrator's intent and export or back up what the
company needs. Capture the stable ID from `accounts list`, then run:

```bash
accounts disable --id ACCOUNT_UUID
accounts release-seat --id ACCOUNT_UUID
# Try again by the same ID, never by the released email:
accounts release-seat --id ACCOUNT_UUID
```

Disabling an account stops its personal service connections. Releasing the seat deletes them and requests cancellation at providers that support it. Company connections the person created keep their ownership history. See § “Connections by sign-in”.

Turning an account off takes the person's shared synths from them at once, also
one they shared with nobody. Each records who owned it, has no owner, and keeps
working for the people it is shared with; one shared with nobody waits on the
administrator's list until an owner is assigned. The person's private synths
wait for them: nobody can use them while the account is off, and they are the
person's again when it is turned on. If the account is turned on again before an
administrator assigns another owner to a shared synth, the person owns it again.
Once an administrator has assigned another owner, the person stays on the list
of people the synth is shared with, and keeps their conversations with it. No
conversation is deleted when an account is turned off.

The seat is free at once, and the Gateway deletes the rest while it runs: about
half a second for each conversation, so more than half an hour for 5,000. While
something is left, `accounts list` shows it under `removing` with how much and why;
the account is completely deleted only when `removing` is `null`. Under
`conversations` it names the conversations that wait, for each reason: up to 20 by
their ID, and in `more` how many others. It shows no titles and no content.

Waiting does no harm: the seat is free, nobody can sign in with the account, and
only what is left is still stored. The Gateway looks again by itself, after ten
minutes at most. These reasons may need you, or stay:

- *kept by content*: pictures and long answers in `blob_storage` say of nobody
  whose they are. While that store holds anything, no deletion is called finished,
  also for somebody who has nothing in it, because nothing can tell.
- *how far it read each conversation*: the same for the files of the memory service
  OpenViking in `openviking/`, also after you changed to another memory service.
  Once no Gateway uses OpenViking any more, you can remove that folder.
- *the memory service can't delete*: remove the person's memory there yourself.
- *the memory service refused to delete*: this ends by itself once the service
  deletes again. If it stays, look at that service, or at who holds its index.
- *nothing proves that it was theirs alone*: no record says who owns a conversation,
  for example one from before accounts. This person has replies, messages or files
  in it, and so has somebody else, or something in it names nobody. All of it stays,
  and so does this entry: this version has no command that ends it, and **Delete
  chat** does not either. Such a conversation is in nobody's list. As before the
  deletion, somebody signed in who has its link may still be able to open it.

With mem0 as the memory service, text it accepted before the deletion may become
memory there after the person's memory was cleared, because mem0 makes memories
later. Look there once more for the account's id. Look for every `user_id` that contains it,
or the id of a private synth that was deleted with it (`<synth id>.bot.<number>`), and do so
also where mem0 was in use earlier and another memory service is now: that one is asked for nothing.

mem0 can also hold records under an `agent_id` alone: what a custom agent said,
written by an earlier version. Nothing reads or deletes them, they survive the
deletion of an account, and no person's id is on them, only the conversation's id
as `run_id`. Deleting by `agent_id` in mem0 removes them for every person who has
an agent of that name.

The release transaction records `released_at`, releases the address and marks
the exact User Space deleted. It deletes the person's private synths with their
files and memory, and a shared synth of theirs that is still being set up, and
its document counts them under `synths.deleted`. The person's other shared
synths are not deleted: they stay without an owner until an
administrator assigns one. The person's place on colleagues' synths is removed.
Every conversation in which the person was the last one remaining is deleted
with its files within a minute, once the Gateway runs, and the document counts
these under `conversations.to_delete`; a conversation in which someone else
remains stays with them. Sessions and running-work cleanup follow commit; a
released account cannot be enabled again. Maintenance attempts to remove positively owned chat
sandboxes before emptying the Space and freeing its binding for another account.
Unverified or uncontained storage stays reserved. The bundle gate proves reclamation
after two allowlist chats, rechecks both complete resource sets before disablement
and verifies every original container/network ID and name is absent before reuse.
Partial paired cleanup survives restart through the private journal. A free seat does not guarantee an
immediately reusable User slot.

To free the place of a departed person's private synth without releasing the
seat, run `ai delete <id>` while the account is turned off. Export its files
with `ai export` first when they are needed. `ai assign-owner`, and `ai delete`
of a synth without an owner, are for a customer where no administrator can sign
in.

#### What a complete deletion of conversations cannot see

Deleting an account deletes the person's conversations completely; **Delete
chat** does less and only logs what it could not remove. An upgrade can leave two
things behind that a complete deletion cannot settle by itself:

- **An earlier content store.** Pictures and long answers in `blob_storage` are
  shared between conversations, so nothing is deleted where that store is or was
  used. A store with a `root` of its own that was taken out of the configuration
  before this version left no trace. A deletion does not know of it and reports
  success while contents remain there. Look at the old folder yourself.
- **A sandbox of a helper with its own skills, started before this version.** It
  is still there only if the Gateway was killed instead of stopped. It
  does not say which conversation it works for, so every complete deletion for its
  owner is refused until it has ended. It ends when it has been idle for
  `sandbox.idle_timeout`. Where that is `0` it never ends by itself, and you remove
  it. It is a line with a name that begins with `skill.` and nothing after it:

```bash
docker ps --filter label=deerflow.owner_user_id=ACCOUNT_UUID \
  --format '{{.Label "deerflow.sandbox_id"}} {{.Label "deerflow.thread_id"}} {{.Label "deerflow.data_thread_id"}}'
# While none of the person's replies is running, with the first word of that line:
docker rm -f $(docker ps -aq --filter label=deerflow.sandbox_id=SANDBOX_ID)
```

### Stopping agents in an emergency

Place the hold file to refuse new synth execution without restarting the
stack. Maintenance closes locally owned sandboxes at its next
60-second pass. Ordinary chats and people's files remain available.

```bash
printf 'incident 4711: runaway task\n' > /srv/hartmesh/operator/agents-hold
chown 1000:1000 /srv/hartmesh/operator/agents-hold; chmod 0640 /srv/hartmesh/operator/agents-hold
hm logs --no-log-prefix gateway | grep 'agents: held'
# later
rm /srv/hartmesh/operator/agents-hold
hm logs --no-log-prefix gateway | grep 'agents: hold lifted'
```

The Gateway reads this operator-owned file through its read-only mount. Its owner
is `1000:1000`, mode `0640`. The hold entry in the Gateway journal and the
operator’s `ai status` include the optional first line. The journal escapes control
characters. An empty or unreadable reason still holds execution.
`/health` reports agents `held`. Removing it lifts the hold at admission, but
qualification must still succeed. The next message or explicit activation starts
work. Removing the file starts no synth's task without a set time; a set time
that came during the hold and still waits in the queue starts then.

### Full Spaces, the data disk, and unverified Spaces

A person's My Files, Projects and conversation files share one capacity.
Uploads, Save and Share preserve existing successful files and explain a refusal
with the current support contact. A new conversation requires at least 16 MiB
and 256 free inodes; a refused first message keeps its draft. Its first run returns
HTTP 507 before admission or streaming. Recorded retries still recover their run.
Old conversations and history remain readable. Commands in a running chat can
receive `No space left on device`; the model explains how to free room.
An unavailable User Space instead permits text chat without files. Company
capacity/refusal affects Shared without closing personal file access.


A synth whose Space is full refuses a new reply or task with `files-full`;
commands already running can receive `No space left on device`. Its files and
history remain. Free files through authorized Space controls while its sandbox
is contained, or grow its identified slot after removing holders. An unverified
Space retains its identity and refuses new execution until verification or
qualified recovery succeeds. No folder is substituted for it.

Each filesystem enforces bytes and inodes. `si status` separates prepared,
missing and reserved capacity; `si verify` identifies unverified slots. Freeing
files does not shrink an allocated image. Pool admission also preserves its
configured free-data-disk floor (1 GiB and 1,024 inodes); below it storage is
unavailable until capacity is restored.

Preparation/growth require the larger 4 GiB/10% headroom. If the missing plan
does not fit, no new slot is prepared. Grow the data disk or reduce the planned
addition, then repeat preparation. A slot with damaged/missing identity stays
unverified; ordinary directories and matching path strings are no substitute.
Use repair only for the reported repairable fact, or restore the platform
snapshot for lost data. Unassigned slots containing files are never silently
claimed by another resource.

### Backup and restore

The platform snapshot of the complete data disk is the backup of record: it keeps
the database, pool image identities, people’s files and Shared at one moment.
A running snapshot is crash-consistent, not proof that a file or database writer
was idle. For a clean unmounted snapshot, stop the stack and inspect/remove the
old Gateway's exact sandbox/relay/bridge holders using the upgrade procedure,
then run `si quiesce`. Its confirmed no-holder/no-busy-loop result precedes the
snapshot. Start again with `hm up -d --wait`.

The snapshot includes service switches, setup, and encrypted connections in the application database. See § “Connections by sign-in” for the effects of restoring tokens a provider has since rotated.

Restore the whole data disk from one snapshot with the stack stopped, every
holder removed, Spaces quiesced and the data-disk filesystem unmounted. Remove
only inspected tenant-owned orphan probes and sandbox networks when restoring;
never prune the daemon. A busy unmount means containment is incomplete. Restore
the matching pinned bundle, mount the disk with shared propagation and complete
preflight. Before starting the application, [check the restored team rules](#recover-team-permissions)
with only PostgreSQL running. A valid snapshot can predate a revocation.
After recovery, read storage-init/Gateway readiness.

A tar of `data/`, a sparse image copy, or images from one moment beside a database
from another cannot restore the binding identities. Do not copy directories over
a live disk. Generic per-Space lifecycle/recovery refuses managed User and company
roles with `mounts-unrecorded`; chat binds have no attachment records to establish
quiescence. Restore their data disk instead.

A synth's Space is not backed up or restored on its own: nobody holds its
administration, and the Spaces API refuses it. `ai export <id>` writes a
quiesced archive of one synth's files, and the platform snapshot of the data
disk is the backup of record. Export verifies the Space and disk headroom
before closing its sandbox. `--end-running-work` explicitly permits
interruption. User and company roles use the whole data-disk snapshot too.

The Gateway attempts interrupted ordinary file and feature-workflow settlement
at startup and in minute-based maintenance. It confirms private receipts and
current binding identities; it never replays an unknown write or claims success
from elapsed time. Uncertain copy/lifecycle/controller outcomes remain pending
for inspection. `ai settle --space <id> --operation <id>` inspects and reconciles
one exact row. Use `--discard` only after inspecting the request, receipts and
files: it records host/operator failure and replays no write. An ambiguous publication or a damaged receipt can remain unsettled with exit 2. After inspecting the exact row, an operator can discard it. Only then can an administrator remove a file the interrupted publication left unrecorded.

### Roles and the provider's name

Two things in the tenant bundle (§ "Tenant bundle") shape what a person sees when adding a synth. Both are optional, and both are read live: an edit reaches the next page load, with no restart.

**Jobs.** When a person adds a synth, the product offers a short list of jobs, a box to describe the synth in one's own words, and, always, the choice to write the instructions oneself. The box needs a model the person may use; `synth_instructions` in `config.yaml` names another one or switches the box off. A job is a starting point: a title, a line about it, a suggested name, the instructions the synth begins with, what it needs and the skills it may use. The list is the first of these that there is:

1. the tenant's `roles.json`,
2. the product pack's `roles/roles.json`,
3. the release's three roles that name no industry, in `ui.roles` of the template: a reporting analyst, a researcher and a newsletter writer.

`roles/roles.json` holds at most 8 jobs, every text in English and Chinese:

```json
{
  "format": 1,
  "roles": [
    {
      "id": "plant-notes",
      "title": {"en": "Keep notes on the plants", "zh": "记录植物情况"},
      "text": {"en": "Writes down what you tell it, by bed and by date.", "zh": "按苗床和日期记录你说的内容。"},
      "name": {"en": "Plant notes", "zh": "植物记录"},
      "instructions": {"en": "You keep notes on the plants of this company.", "zh": "你负责记录本公司植物的情况。"},
      "icon": "document",
      "needs": [
        {"file": {"en": "A plan of the beds", "zh": "苗床平面图"}, "for": "library"},
        {
          "service": "sample-calendar",
          "with": {"en": "It enters the watering days.", "zh": "它会填写浇水日期。"},
          "without": {"en": "It lists the watering days here.", "zh": "它会在这里列出浇水日期。"}
        }
      ],
      "first": {"en": "Today I looked at bed ", "zh": "今天我查看了苗床 "}
    }
  ]
}
```

| Field | Rule |
| --- | --- |
| `id` | 1 to 40 characters of `a` to `z`, `0` to `9` and `-`, and distinct |
| `title`, `name` | One line of at most 60 characters |
| `text` | One line of at most 120 characters |
| `instructions` | At most 16,000 characters |
| `icon` | Optional: a pictogram this release has, as for a service |
| `needs` | Optional, at most 4: a `file` (60 characters) given with a message (`"for": "message"`) or kept in the library (`"for": "library"`), or a `service` of the pack with one sentence each (160 characters) for `with` and `without` |
| `requires` | Optional, at most 4 services of the pack. The job is shown only where all of them are offered |
| `first` | Optional: what the person sends first, at most 2,000 characters. It waits in the message box |
| `skills`, `work_policy` | Optional, as below |

In this form, `title`, `text`, `name`, `instructions`, `first` and the texts of `needs` may not hold an invisible character, such as a zero-width space, a soft hyphen or a Unicode tag: nobody sees it, and the model reads it. Emoji and the joiners that Arabic and Indic scripts need are fine. What else nobody sees (private-use and unassigned characters, the blank Braille pattern, more than eight combining marks on one letter) is taken out with a warning that names the text, and the entry stays. So is all of it in the one-language form below, in `ui.roles`, in `starters.json` and in the names of the tenant bundle and the pack's identity, where a single joiner or variation selector may stand anywhere. A need for a service that is not offered here is not shown. An entry with a fault is left out and named in the journal and by `cn pack`, never with the value; the others are kept.

The tenant's `roles.json` takes the same form, and still takes the one below, in one language:

```json
[
  {
    "id": "reporting-analyst",
    "name": "Reporting analyst",
    "description": "Turns exports into periodic business reviews.",
    "soul": "You are a reporting analyst at this company: you turn the exports people give you into business reviews with every number checked, and you say plainly when data is missing or does not add up. You keep each period's report and source files among your own files for comparison with the next.",
    "skills": ["business-report", "data-analysis"],
    "work_policy": {
      "enabled": true,
      "default_priority": "normal",
      "review_required": true,
      "allow_derived": false,
      "max_derived_per_activation": 3,
      "responsibilities": [
        {"key": "periodic-review", "label": "Business reviews"},
        {"key": "data-questions", "label": "Questions about uploaded data"}
      ]
    }
  }
]
```

The example is the first of the release's three roles, written as this file: installed as it stands, it offers that one role and the choice to write the instructions oneself. Start from it and change the texts.

In this form the file is a JSON list of at most 8 roles. `id` is 1 to 40 characters of `a` to `z`, `0` to `9` and `-`, and distinct. `name` is one plain line of at most 60 characters. `description` is one plain line of at most 200. `soul` is plain text of at most 16,000 characters. `skills` is optional: at most 16 names from the public skill library (§ "Public skills"); a name the library does not carry is dropped and named in the journal. `work_policy` is optional and has the fields shown; `default_priority` is `low`, `normal`, `high` or `urgent`, and `max_derived_per_activation` is 1 to 20. `work_policy.enabled` is accepted and ignored, because every synth takes tasks. An unknown key leaves out the entry.

A missing file gives way to the pack's list, and so does one that cannot be read or has nothing but faulty entries; the journal names it as `customer's roles.json: <rule>`, never with the value. `[]` is a deliberate choice: no job is offered, and people write the instructions themselves. Install it as the other bundle files are installed, readable by uid 1000:

```bash
install -o 1000 -g 1000 -m 0640 roles.json /srv/hartmesh/operator/tenant/roles.json
```

A job is used once, when the synth is added: its instructions become the synth's own and are edited by its owner afterwards. The owner goes on seeing what the job needs. Changing or removing a job changes no existing synth.

**The provider's name.** Several sentences tell a person to ask the provider: when storage is unavailable, when files are full, when no seat is free, when the number of synths allowed is reached, when a sandbox does not start. They take the name and the link from `provider.json` in the tenant bundle, the same file that already names the provider in About (§ "Tenant bundle"):

```json
{"display_name": "Example Hosting", "support_url": "https://support.example.com/help"}
```

With a name, the sentences read "ask Example Hosting"; without one, "ask your service provider". With a link, the sentence is followed by “Contact Example Hosting support”; without one, the sentence stands alone. There is no `.env` key for either.

### What has been verified

The evidence tiers establish different facts. Each is recorded separately:

- The **Compose instances** workflow’s `verify_file_browser` dispatch runs the
  managed file browser on a fresh disposable bundle. Without image inputs it
  builds both applications from the selected commit. For a signed run, select
  the release pin commit and supply its backend digest. The frontend comes from
  the same bundle. The `workspace-files.json` artifact records the running pair,
  a lost Home upload across a Gateway restart and renderer change, bounded lists
  during an ordinary chat, observed folder timings and the one-second target.
  First browser visits use fresh contexts on the same host. The standard mounted
  storage qualification runs separately.
- `managed-storage` runs the full native suite (37 cases at .78) on real loop-mounted ext4
  filesystems and actual containers, using the resident builder and byte-coherence
  probes. CI requires at least 30 cases, checks for specific scenarios by name,
  and rejects every skip.
- `bundle-instances` runs the shipped profile through nginx with all six storage keys,
  a scripted model and 27 named acceptance cases. It checks accounts/seats,
  ordinary chats, files/publication, full-storage refusals, resident persistence,
  Work/restart containment, live/closed file transfers and 40 MiB integrity,
  Stop, count refusals, slot reuse, denied egress, questions to the owner and
  operator/killed-sandbox settlement. Its `hartmesh-ci` runtime is a runc alias:
  this proves runtime selection, not gVisor behavior or model judgment.
- A per-release `tenant_class` receipt is a person’s qualification on the actual
  VM class under `runsc`, covering default preparation/timing, real transfers,
  cold start, full storage, egress, two conversations, hold, reboot and snapshot
  restore. This is separate infra/consumer work, never performed by the release
  session and not a release-cut gate. GitHub CI cannot supply it; this runbook
  does not claim it is complete. A supplied receipt is strictly validated.

Offline SQL/contract tests, strict blocking-I/O checks and browser suites qualify
additional functional boundaries. More than one Gateway worker and data disks
outside the supported ext4 host model are not qualified by these results.

Bots of a moved tenant need a statement of their own (§ "Telegram bots", "A copy
of a deployment").

## Telegram bots

A person can connect one Telegram bot of their own to the ordinary chat and to each custom agent they own, and then works with it in a private Telegram chat. The person creates each bot and manages its token in the web app; the provider supplies the secret that protects the tokens (§ "The secret that protects bot tokens") and may set four optional keys.

Four words are used here. A **bot link** is the product's record that joins one person, one Telegram bot and what that bot is connected to: the ordinary chat or a custom agent. The **bound account** is the one Telegram account a bot answers. **Polling** is how the Gateway receives messages: it asks Telegram for each bot's updates over an outgoing HTTPS connection to `api.telegram.org`, so no public port, no webhook and no extra container are needed. **The pause** is a mark the product puts on one bot after another program used its token (§ "A second program uses one bot's token").

Every bot runs inside the one Gateway process. A VM that cannot reach `api.telegram.org` on port 443 starts normally, and every bot reads as unreachable.

The command lines of this section use two shell functions. Each is the full command with nothing hidden; define them once in the shell that runs the rest:

```bash
hm() { docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env "$@"; }
tb() { hm exec -T gateway sh -c 'cd /app/backend && exec setpriv --reuid=1000 --regid=1000 --groups="$(stat -c %g /var/run/docker.sock)" --inh-caps=-all --no-new-privs env HOME=/tmp/gateway-home DOCKER_CONFIG=/tmp/gateway-home/.docker PYTHONPATH=. uv run --no-sync python -m app.telegram_bots.cli "$@"' telegram_bots "$@"; }
cn() { hm exec -T --user 1000 gateway sh -c 'cd /app/backend && PYTHONPATH=. uv run --no-sync python -m app.connections.cli "$@"' connections "$@"; }
```

`tb` enters the Gateway container the way `ai` does (§ "Storage and agents") and for the same reason: the tool reads the Docker engine's ID through the Docker socket, which a process started with `exec --user 1000` cannot open.

### The keys

Four optional keys in the tenant `.env` govern Telegram bots. All four are read by `gateway/render_config.py` at every Gateway start. A value outside the stated range refuses to render, so the Gateway does not start and the journal names the key. An empty value is the same as an absent key. A change takes `hm up -d gateway`, with the secret in the command's environment, as every `up`.

| Key | Consumed by |
| --- | --- |
| `HARTMESH_TELEGRAM` | Whether this deployment has Telegram bots: `on` or `off`. Absent, `on`. `off` renders `telegram_bots.enabled: false`: no bot is polled, nothing is sent to any chat, the web app shows Telegram as switched off, and every bot link, token and setting is kept, so `on` brings every bot back without a new set-up. Any other value refuses to render: ``render_config: refusing to render: HARTMESH_TELEGRAM must be `on` or `off` ``. Write `off` before the first start of a copy that will run beside its original (§ "A copy of a deployment"). |
| `HARTMESH_TELEGRAM_VOICE` | Which service turns a voice note into text: `auto`, `openai`, `gemini` or `off`. Absent, `auto`. A service is used only when the model list of this deployment already holds one of that provider's models at the provider's own address; `auto` takes OpenAI, else Gemini, else none. With none, a bot answers a voice note with one sentence that says voice notes are not switched on. Change it to `off` when recordings must never leave the deployment, or to one provider when both are listed and one is preferred. Any other value refuses to render: `render_config: refusing to render: HARTMESH_TELEGRAM_VOICE must be one of auto, openai, gemini, off`. |
| `HARTMESH_TELEGRAM_MAX_BOTS` | How many bot links the deployment may hold: a whole number from 1 to 500. Absent, 100. A link in any state counts, including one whose person's access is turned off. Lowering it removes nothing: a deployment over the limit keeps its bots and cannot add another. Raise it only with the Gateway's memory in view (§ "Memory budget"): every bot is one more polling connection in the Gateway process. Any other value refuses to render: `render_config: refusing to render: HARTMESH_TELEGRAM_MAX_BOTS must be a whole number from 1 to 500`. |
| `HARTMESH_TELEGRAM_MAX_BOTS_PER_PERSON` | How many bot links one person may hold: a whole number from 1 to 40. Absent, 10. Telegram itself allows an account 20 bots, 40 with Telegram Premium, counting every bot that person owns anywhere. Lowering it removes nothing. Any other value refuses to render: `render_config: refusing to render: HARTMESH_TELEGRAM_MAX_BOTS_PER_PERSON must be a whole number from 1 to 40`. |

The deployment limit covers concurrent additions by different people, including bots created through another bot. When only one place remains, one addition can take it. Replacing a saved bot for the same target keeps its existing place, including after the provider lowered a limit below the number already kept.

Voice consent names the service that will receive the recording. After a service change, a person must agree to the newly named service before a recording is fetched or sent to it. An unused **Use voice notes** button from the previous service shows a fresh question; **Not now** still declines that recording. A note already admitted keeps its selected service for that transcription. If that service can no longer be used, the note fails and a later attempt asks again where necessary; it is never silently sent to another service.

The template must not carry what the renderer writes. One that does refuses with ``render_config: refusing to render: template `telegram_bots.enabled`, `telegram_bots.public_base_url`, `channel_connections` and `channels.telegram` must be absent; HARTMESH_TELEGRAM and HARTMESH_PUBLIC_HOST select them``.

No key holds a bot's token, and none ever will: a token is entered by its owner in the web app and is stored encrypted in the database (§ "The secret that protects bot tokens"). The deployment-wide Telegram bot of the upstream channel configuration stays closed in this profile: the renderer writes `channel_connections.telegram.enabled: false`, so the upstream route that connects such a bot answers 400, and the upstream route that would store its token in the configuration answers 403 to a person who is not an administrator and 400 to an administrator.

**When storage is not available.** The bot of the ordinary chat and the bot of a custom agent follow the storage as the chat in the web app does: while storage is unavailable, or while the person's own files are full, are being prepared or did not pass the safety check, they keep answering. A file that is sent in one of these states is not saved, and the bot says so and answers the message without the file; while the person's own files are full, a new conversation is not started, and the bot says so (§ "Storage and agents", "Full Spaces, the data disk, and unverified Spaces").

**Link buttons and the public host name.** A bot hands a person over to a page of the web app with a button that opens `https://<HARTMESH_PUBLIC_HOST>/…`. The renderer writes that address into `telegram_bots.public_base_url` when `HARTMESH_PUBLIC_HOST` is a hostname (letters, digits, dots, hyphens). If `HARTMESH_PUBLIC_HOST` is not a hostname, for example an address with a port, the nginx container exits (`nginx/render.sh` exits 1) and nobody reaches the web app. The renderer adds no refusal of its own and writes `public_base_url` as `null`, so the bots that already exist send each hand-over sentence without a button. No link signs anybody in; a person who follows one signs in as usual and arrives on the page.

### The secret that protects bot tokens

A bot's token is a password for that bot. It is stored in PostgreSQL (`telegram_bot_links.encrypted_token`), Fernet-encrypted under a key derived from `HARTMESH_PROVIDER_KEYS_SECRET`, the secret that also protects provider keys set in the product (§ "Provider keys in the product"), with a derivation label of its own, so that neither kind of ciphertext opens as the other, and bound to its bot's id, so that a row copied onto another bot does not become its token. A database backup therefore holds only ciphertext. Everything that section says about the secret holds here: it is at least 32 characters, it is best supplied from the environment of the `docker compose` command and not from `.env`, every later `up` must carry it, and it must be kept durably somewhere other than the data disk.

| The Gateway starts with | Bots |
| --- | --- |
| the secret the tokens were stored under | Work. |
| no secret | Nothing polls and no bot can be added. Every link and token is kept. The start-up line reads `telegram: not started (HARTMESH_PROVIDER_KEYS_SECRET is not set)`. People read that bots cannot be added because the setting that encrypts their tokens is missing; a person who has a bot reads that it is kept. Start again with the secret, and every bot works as before. |
| a secret shorter than 32 characters | The same, with the line `telegram: not started (HARTMESH_PROVIDER_KEYS_SECRET is shorter than 32 characters)`. |
| another secret | The Gateway starts and each stored token is unreadable: its link is kept, is not polled, and is listed by `tb status` under `tokens.unreadable`. Bots added from then on work. Start again with the right secret, or with the new one and the old one in `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS` (§ "Rotating the secret"). If the old secret is lost, each person pastes their bot's token again in the web app, which stores it under the new secret. |

A tenant that has not set the secret starts as the second row says. Supplying it is the one step a provider takes before a person can connect a first bot.

### Reading the start-up lines

Three places say what the start did.

```bash
hm logs --no-log-prefix gateway | grep 'render_config: wrote'
hm logs --no-log-prefix gateway | grep 'telegram: '
tb status
```

The first is the renderer's summary. After the fragment of the storage and the agents, `spaces: …; agents=on`, it carries one of six fragments, the first that applies:

| Fragment | Meaning |
| --- | --- |
| `telegram=off` | `HARTMESH_TELEGRAM=off`. |
| `telegram=on, bots cannot be added (HARTMESH_PROVIDER_KEYS_SECRET not set)` | On, and the Gateway's environment holds no secret. |
| `telegram=on, bots cannot be read (HARTMESH_PROVIDER_KEYS_SECRET is shorter than 32 characters)` | On, and the secret is too short to be used. |
| `telegram=on, bots cannot be read (HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS is shorter than 32 characters)` | On, and the previous secret of a rotation is too short to be used. |
| `telegram=on, no link buttons (HARTMESH_PUBLIC_HOST is not a hostname)` | On, and hand-over sentences are sent without a button. |
| `telegram=on` | On, with link buttons. |

The second is the supervisor's own line, written once at each Gateway start, after the prefix `<date> <time> - app.telegram_bots.supervisor - INFO - ` that every Gateway line carries and that the lines below leave out. A line that says nothing polls is written while the Gateway starts, before it is healthy; only the line for the health check comes later, after 60 seconds without an answer. The `on` line is written when every bot has finished its first attempt, normally within a few seconds of the Gateway becoming healthy. A deployment that then meets the broad-conflict condition writes the `paused (polled-elsewhere)` line as a second line, 60 seconds after its first poll. Bots answer, and send what they send first, after the first poll answers of a start, normally within a few seconds; up to 60 seconds (`CONFLICT_GRACE_SECONDS`) only while most bots are refused as polled elsewhere. In a count the noun is singular when the count is 1.

| The line | `reason` | Meaning | What to do |
| --- | --- | --- | --- |
| `telegram: on, 12 bots for 7 people, 11 polling, 1 failing, 0 held; voice openai` | none | Bots work. `polling` is the healthy, non-held link count when Telegram is enabled; it is not a count of live HTTP requests. Some failing links still poll or probe to recover or explain an unavailable target. `failing` counts non-held links with a health cause, which `tb status` lists; `held` the links of people whose access is turned off. After `voice` stands `openai`, `gemini`, `unavailable` (no listed provider qualifies) or `off`. | Nothing, or `tb status` for the failing ones. |
| `telegram: off (HARTMESH_TELEGRAM=off)` | `off` | The provider switched Telegram off. | Nothing. `on` brings every bot back. |
| `telegram: not started (authentication is disabled)` | `misconfigured` | The rendered configuration has authentication off. Bots never run without it. | A profile fault: compare the bundle with the release. |
| `telegram: not started (channel_connections.enabled and channel_connections.require_bound_identity must both be true)` | `misconfigured` | The rendered configuration would let an unbound chat account start work. | The same. |
| `telegram: not started (HARTMESH_PROVIDER_KEYS_SECRET is not set)` | `secret-missing` | § "The secret that protects bot tokens". | Start with the secret. |
| `telegram: not started (HARTMESH_PROVIDER_KEYS_SECRET is shorter than 32 characters)` | `secret-invalid` | The same. When `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS` is the short one, the line names that variable. | Start with a valid secret. |
| `telegram: not started (run_events.backend must be db, or no answer can be proved before it is sent)` | `misconfigured` | The rendered configuration keeps a run's events outside the database, where they prove nothing. | A profile fault, as for authentication. |
| `telegram: not started (the Gateway must run one worker, because every worker would poll every bot)` | `misconfigured` | `GATEWAY_WORKERS` or `WEB_CONCURRENCY` is above 1. The bundle runs one worker whatever they say, so here it is a stray value in `.env`. | Remove it, then `hm up -d gateway` with the secret in the command's environment. |
| `telegram: paused (host-changed); run python -m app.telegram_bots.cli adopt` | `host-changed` | The database was started on a Docker engine other than the one recorded. No bot is polled on this known different host until the operator confirms the move. A full VM clone can preserve the host id and pass this check. | § "A copy of a deployment". |
| `telegram: paused (polled-elsewhere); run python -m app.telegram_bots.cli resume` | `polled-elsewhere` | 60 seconds after its first poll this Gateway found that another program already polls most of its bots, stopped every poller and wrote to no chat; or an earlier start found it, and `resume` has not been run since. | § "Another deployment polls the same bots". |
| `telegram: not started (the channel service failed to start)` | `misconfigured` | The channel service that carries messages into the Gateway raised at start, or the check of the deployment or the start of the bots raised. | The traceback above the line, or `supervisor_check_failed` or `supervisor_start_failed` in the log; `hm restart gateway`. |
| `telegram: not started (the Gateway did not answer its own health check in 60 s)` | `misconfigured` | The supervisor waits for the Gateway to serve requests before the first poll, and it did not. | Read the Gateway's journal for the cause; `hm restart gateway`. |

When more than one cause holds, the line is the first of the table that applies. `reason` is the value `/api/features` carries under `telegram.reason`, which `tb status` repeats and which is the word to ask a caller for. In every row but the first, polling is stopped and no chat message or link lifecycle change is caused by that stop. A broad-conflict stop retains the security guards and connect-code invalidations its preceding polling conflicts already recorded.

**What people read.** The web app shows Telegram under Settings, Telegram. A control that cannot work is shown disabled with one sentence, never hidden. For `off` the sentence is "Telegram is switched off for your company. Ask {support} to switch Telegram on.", and for a person who has a bot "Telegram is switched off for your company. Your bots are kept and answer again when Telegram is switched on. Ask {support} to switch Telegram on." For `host-changed` it is "Telegram is paused until {provider} confirms which server should connect to Telegram. Existing bot settings are saved." For `polled-elsewhere` it is "Telegram is paused here because several bots conflict with another program. Your bots are kept." For `misconfigured` it is "Telegram is not available right now." `{support}` stands for whoever the reader asks for what only the provider can give, as in § "Storage and agents": the words "an administrator" for a user, which is every account that is not an administrator, and the provider's name for an administrator. After each sentence but those of `off`, a user reads "Ask an administrator." and no reference. An administrator reads "Ask {provider} to fix this." after the sentences of `polled-elsewhere` and `misconfigured`, and "Reference for support: " with the reason, which is the word of the table above, after each sentence but those of `off`. In a chat, a bot that is not polled answers nothing; Telegram shows the person's messages as sent.

### Commands

One tool serves the operator: `python -m app.telegram_bots.cli`, called through `tb`. It runs inside the Gateway container with the Gateway's own authority and never as root. It is not a network route: nothing reachable over HTTP adopts a host, resumes polling or removes another person's bots. It follows the account commands (§ "Sign-in") and the commands of § "Storage and agents": every invocation prints exactly one JSON document on stdout, on one line, and every verb is idempotent.

| `tb` verb | Does |
| --- | --- |
| `status [--owner <account id>]` | The deployment's state, counts of bot links by state, and every link that needs attention. With `--owner`, every link of one person. Changes nothing. |
| `adopt` | Records that this Docker engine is now the host of this deployment's bots, after the line `telegram: paused (host-changed)`. |
| `resume` | Records that no other deployment polls these bots any more, after the line `telegram: paused (polled-elsewhere)`. |
| `remove --owner <account id>` | Removes every bot link of one person whose access is turned off. |
| `remove --local-account <email>` | The same for a local-password account, which no command turns off (§ "Removing the bots of a person who left"). |

The tool never prints a token, a bot's username, a person's Telegram name or id, or a chat id. A bot is named by its Telegram bot id, a person by their account id, the `id` the account commands print.

The reference for each verb follows: its invocation, what it does in order, its document, an example, and every refusal.

#### Output and exit codes

The tool prints exactly one JSON document on stdout for every invocation, on one line, produced by `json.dumps(document, sort_keys=True)`, which is what the account commands do. There is no other output format. Anything else it writes goes to stderr.

Every document has these fields.

| Field | Type | Meaning |
| --- | --- | --- |
| `command` | string or null | The verb. Null only in the refusal of a command line that named no verb. |
| `returncode` | integer | 0 or 1. It equals the process's exit status. |
| `note` | string | One sentence that says what happened, for a person. |
| `error` | string | Present only when `returncode` is 1: the refusal, one of the texts listed for the verb. |

A document whose `returncode` is 0 carries every field of its verb's table; a field that does not apply is null, 0 or empty, as its type allows. A refusal carries `command`, `returncode` 1, `error` and the note `refused; nothing was changed`.

Exit status 0: the verb did what was asked, or found it already done. Exit status 1: the verb refused or failed and changed nothing. No verb of this tool returns 2. A malformed command line, an unknown verb or a missing argument is a refusal like any other: one document, exit 1, with the argument parser's own message as `error`. A failure the tool did not foresee is reported the same way and never as a traceback on stdout: `error` reads `<exception class>: <its text>` and the note reads `failed; run the verb again`.

The tool runs in the Gateway container as uid 1000, gid 1000, with the Docker socket's group and no capability. It loads `home/config.yaml`, reaches the database and the Docker daemon, and never the Gateway process, Telegram or any chat. What `adopt` and `resume` record, the Gateway reads at its next start. What `remove` deletes, the Gateway notices at the next pass of its 30-second task.

Every verb can return these refusals:

- `the configuration /srv/hartmesh/home/config.yaml cannot be loaded: <text>`
- `the database cannot be reached: <text>`
- `the database has no Telegram tables; this release has not started on it yet`

##### `status`

```bash
tb status
tb status --owner 1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c
```

It reads the rendered configuration, the row of `telegram_deployment`, the Docker engine's ID and every bot link, and tries to open each stored token with the secrets in its environment, without keeping or printing any. It changes nothing. Its exit status is 0 whenever it can answer, whatever the state is: the document is the answer.

| Field | Type | Meaning |
| --- | --- | --- |
| `enabled` | boolean | Whether `HARTMESH_TELEGRAM` is on in the rendered configuration. |
| `bots` | string | `ready` or `unavailable`, as `/api/features` reports it. |
| `reason` | string or null | With `unavailable`: `off`, `secret-missing`, `secret-invalid`, `host-changed`, `polled-elsewhere` or `misconfigured`. The two causes of `misconfigured` that exist only inside a running Gateway (its own health check, the channel service) are in its journal and not here. |
| `polling_state` | string | `running`, `host_changed` or `polled_elsewhere`: what the next start would find. An unused installation can be ready for its first connection while its old template still records another engine. |
| `recorded_polling_state` | string or null | The state stored in the database before this read. Null means no state has been recorded. |
| `host_id` | string or null | The recorded Docker engine ID. A fresh installation records a readable ID when it saves its first bot, or when the operator runs `adopt`. |
| `this_host_id` | string or null | This VM's Docker engine ID; null when the daemon did not answer. |
| `secret` | string | `set`, `absent` or `invalid` (it, or `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS`, is shorter than 32 characters): the secret in this container's environment. |
| `public_base_url` | string or null | The address link buttons open; null means hand-over sentences carry no button. |
| `voice` | string | `openai`, `gemini`, `unavailable` or `off`, as `.env` alone renders it; a provider whose key was set in the product is not seen here, and the start-up line is the Gateway's own answer. |
| `limits` | object | `deployment` and `per_person` (integers): the two limits as rendered. |
| `links` | integer, or array with `--owner` | Without `--owner`, the number of bot links. With it, every link of that person, each an object of the fields of `attention[]`. |
| `people` | integer | People who own at least one link. |
| `by_state` | object | Counts for `waiting_connect`, `connected`, `held` and `blocked`. |
| `by_health` | object | Counts for `ok`, `token_rejected`, `conflict`, `unreachable`, `secret_unreadable`, `agent_unavailable`, `stopped` and `policy_off`. |
| `by_kind` | object | Counts of bot links for ordinary chats (`lead_agent`), custom agents (`custom_agent`) and synths (`instance`). The three counts sum to the number of links in the selected scope. |
| `acts_paused` | integer | Links under the pause. |
| `limited` | integer | Links Telegram is limiting. |
| `tokens` | object | `current`: tokens that open under the secret; `previous`: tokens that open only under `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS`; `unreadable`: tokens that open under neither. All three are null when `secret` is not `set`. |
| `attention` | array of objects | Every link whose `health` is not `ok`, whose `state` is `blocked`, that is paused/limited, that has degraded or permanently failed delivery, or whose `polling_stale` is true; at most 200, oldest change first. Empty with `--owner`. |
| `attention[].delivery_pending` | integer | Number of pending/sending saved delivery rows in the current binding generation. |
| `attention[].delivery_degraded` | boolean | A pending delivery exceeded its short failure threshold and continues automatic retry. |
| `attention[].delivery_failed` | integer | Permanently failed saved deliveries in the current binding generation needing repair. |
| `attention[].open_inputs` | integer | Messages of the current binding not yet finished with: waiting, being answered, or with a reply still to deliver. |
| `attention[].oldest_open_input_at` | string or null | ISO 8601: when the oldest of those arrived. |
| `attention[].polling_stale` | boolean | Bots are `ready`, the link is `connected` and `ok`, and no call to Telegram has succeeded for five minutes, so nothing is polling it. |
| `attention[].link` | string | The bot link's id. |
| `attention[].bot_id` | integer | The Telegram bot id. |
| `attention[].owner` | string | The owner's account id. |
| `attention[].agent_kind` | string | `lead_agent`, `custom_agent` or `instance`. |
| `attention[].agent_ref` | string | `lead_agent`, the custom agent's name, or a synth ID. |
| `attention[].origin` | string | `pasted` or `managed`. |
| `attention[].state` | string | The link's `state`. |
| `attention[].health` | string | The link's `health`. |
| `attention[].conflict_since` | string or null | ISO 8601. |
| `attention[].probe_until` | string or null | ISO 8601: when probing ends or ended. |
| `attention[].webhook` | boolean | Whether the conflict is a webhook. The webhook's host is not printed. |
| `attention[].acts_paused_since` | string or null | ISO 8601. |
| `attention[].limited_since` | string or null | ISO 8601. |
| `attention[].last_ok_at` | string or null | The last successful call to Telegram for this bot. |
| `attention[].last_error` | string or null | The class of the last error when it is a known one, else null; never the error's text. |
| `attention[].token` | string or null | `current`, `previous` or `unreadable`; null when `secret` is not `set`. |

Example:

```json
{"acts_paused": 1, "attention": [{"acts_paused_since": "2026-11-03T09:14:02+00:00", "agent_kind": "custom_agent", "agent_ref": "reader", "bot_id": 7512345678, "conflict_since": "2026-11-03T09:14:02+00:00", "health": "conflict", "last_error": null, "last_ok_at": "2026-11-03T09:12:58+00:00", "limited_since": null, "delivery_pending": 0, "delivery_degraded": false, "delivery_failed": 0, "link": "4c1f0a9e2b7d4e6f8a1c3d5e7f9b0a2c", "oldest_open_input_at": null, "open_inputs": 0, "origin": "pasted", "owner": "1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c", "polling_stale": false, "probe_until": "2026-11-04T09:14:02+00:00", "state": "connected", "token": "current", "webhook": false}], "bots": "ready", "by_health": {"agent_unavailable": 0, "conflict": 1, "ok": 11, "policy_off": 0, "secret_unreadable": 0, "stopped": 0, "token_rejected": 0, "unreachable": 0}, "by_kind": {"custom_agent": 3, "instance": 4, "lead_agent": 5}, "by_state": {"blocked": 0, "connected": 11, "held": 0, "waiting_connect": 1}, "command": "status", "enabled": true, "host_id": "7b9c1e6f-4d2a-4c5e-9f0a-1b2c3d4e5f60", "limited": 0, "limits": {"deployment": 100, "per_person": 10}, "links": 12, "note": "telegram on: 12 bot links of 7 people; 1 needs attention; the next start would find polling running", "people": 7, "polling_state": "running", "public_base_url": "https://acme.example.com", "reason": null, "returncode": 0, "secret": "set", "this_host_id": "7b9c1e6f-4d2a-4c5e-9f0a-1b2c3d4e5f60", "tokens": {"current": 12, "previous": 0, "unreadable": 0}, "voice": "openai"}
```

Refusal, exit 1, beside the common ones: `no account has id <value>`, with `--owner`.

##### `adopt`

```bash
tb adopt
```

It records the operator's statement that this Docker engine is now the one host of this deployment's bots. It is used after a restore or a move onto a VM whose Docker engine has another ID, when the Gateway's line asks for it (§ "A copy of a deployment"). In order:

1. It reads this VM's Docker engine ID and the row of `telegram_deployment`.
2. When the recorded ID equals this one and `polling_state` is `running`, an installation with an established binding answers `already_adopted`. On an unused template with an earlier startup ID, the first explicit adoption records the operator’s choice.
3. Otherwise it writes this ID as `host_id`, sets `polling_state` to `running` and `adopted_at` to now, in one statement.

It starts nothing and contacts nobody. The Gateway reads the row at its next start: run `hm restart gateway` after it. It does not end any bot's pause.

| Field | Type | Meaning |
| --- | --- | --- |
| `from` | string or null | The Docker engine ID recorded before; null when none was. |
| `host_id` | string | This VM's Docker engine ID. |
| `links` | integer | Bot links the next start will poll. |
| `verdict` | string | `adopted` or `already_adopted`. |

Example:

```json
{"command": "adopt", "from": "0d6c2b1e-8f3a-4c7d-9e5b-2a1f0c3d4e6f", "host_id": "7b9c1e6f-4d2a-4c5e-9f0a-1b2c3d4e5f60", "links": 12, "note": "Docker host 0d6c2b1e-8f3a-4c7d-9e5b-2a1f0c3d4e6f replaced by 7b9c1e6f-4d2a-4c5e-9f0a-1b2c3d4e5f60 for 12 bot links; restart the Gateway to start polling", "returncode": 0, "verdict": "adopted"}
```

Refusals, exit 1, beside the common ones:

- `the Docker daemon did not answer, so this host cannot be named: host-unreadable`
- `polling is paused because another deployment polls the same bots; stop that deployment's polling, then run resume`, when `polling_state` is `polled_elsewhere` and the recorded ID equals this one

##### `resume`

```bash
tb resume
```

It records the operator's statement that no other deployment polls these bots any more. It is used when the Gateway's line reads `telegram: paused (polled-elsewhere)` (§ "Another deployment polls the same bots"). It sets `polling_state` from `polled_elsewhere` to `running`; when it is `running` already it changes nothing and answers `already_running`. It starts nothing: run `hm restart gateway` after it. If another deployment still polls, the next start records `polled_elsewhere` again, 60 seconds after its first poll, and writes the paused line as a second line. It does not end any bot's pause.

| Field | Type | Meaning |
| --- | --- | --- |
| `links` | integer | Bot links the next start will poll. |
| `verdict` | string | `resumed` or `already_running`. |

Example:

```json
{"command": "resume", "links": 12, "note": "polling is allowed again; restart the Gateway to start polling", "returncode": 0, "verdict": "resumed"}
```

Refusal, exit 1, beside the common ones: `polling is paused because the Docker host changed; run adopt`, when `polling_state` is `host_changed`.

##### `remove`

```bash
tb remove --owner 1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c
tb remove --local-account pat@example.com
```

It takes exactly one of the two flags. With `--owner` it removes every bot link of one person whose access is turned off (§ "Removing the bots of a person who left"). With `--local-account` it does the same for an account that has no identity-provider identity, on a deployment with local passwords, where `accounts disable` addresses no account; that form needs no earlier `disable`. In order, in one transaction:

1. With `--owner` it reads the account by its id and refuses unless its access is turned off, as `accounts list` shows it. With `--local-account` it reads the account by its email and refuses, with the reason `not-local-account`, when the account has an identity-provider identity; it does not look at whether the access is on.
2. For each of the person's links it writes one `telegram_bot_link_events` row with the action `remove`, the actor `host` and the detail `{"by": "operator"}`, ends the link's binding as the person's own **Remove bot** does, and deletes the link with its buttons, queued messages, marks, pending files and topics, and with the record that ties its chat to a conversation, so that the same bot added again later starts a new conversation.
3. It deletes the record that ties the person's Telegram account to their account here.

It opens no token, calls no Telegram method and writes to no chat, so a bot created through another bot does not have its token replaced at Telegram. It keeps the person's Telegram settings, the record of what the person did from Telegram and the events. A second run finds nothing and answers 0.

| Field | Type | Meaning |
| --- | --- | --- |
| `owner` | string | The account id, with either flag. |
| `local_account` | boolean | Whether the run was made with `--local-account`. |
| `removed` | integer | Links removed by this run. |
| `bots` | array of objects | One per removed link: `link` (string), `bot_id` (integer), `agent_kind`, `agent_ref` and `origin` (strings). |

Example:

```json
{"bots": [{"agent_kind": "lead_agent", "agent_ref": "lead_agent", "bot_id": 7512345678, "link": "4c1f0a9e2b7d4e6f8a1c3d5e7f9b0a2c", "origin": "pasted"}, {"agent_kind": "custom_agent", "agent_ref": "reader", "bot_id": 7698765432, "link": "9d2e4f6a8b0c4d1e9f3a5b7c1d2e3f40", "origin": "pasted"}], "command": "remove", "local_account": false, "note": "2 bot links of account 1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c removed; the bots stay in that person's Telegram account and their tokens were not revoked", "owner": "1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c", "removed": 2, "returncode": 0}
```

With `--local-account` the document has `"local_account": true` and the same fields, and its note puts first what the operator must know before anything else: `the account itself stays usable for whoever holds its password; 2 bot links of account 1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c removed; the bots stay in that person's Telegram account and their tokens were not revoked`. The first clause is printed whatever the count is, also when the run removed nothing.

Refusals, exit 1, beside the common ones:

- `give exactly one of --owner <account id> and --local-account <email>`, when neither flag or both are given
- `no account has id <value>`, with `--owner`
- `no account has the email <value>`, with `--local-account`
- ``not-local-account: This account signs in through an identity provider; turn its access off with `accounts disable` first``, with `--local-account`, for an account that has an identity-provider identity.
- `the access of account <id> is not turned off; removing bots here is for a person who has left, so turn the account off first with accounts disable, or let the person remove their own bots in the web app`

### Turning a person's access off and on

`accounts disable` (§ "Sign-in") ends a person's access everywhere, and that includes every bot of theirs. It holds each of the person's channel bindings, and within 30 seconds the Gateway does this for each held binding that is a Telegram bot: the bot tells its chat once that access is off, its polling stops, the messages it had still to send are dropped, and its buttons stop working. The message reads:

```
Your access to {product} has been turned off.
This chat will not answer. Ask your administrator. If the chat stays silent after your access is back, open {product} on the web and press Reconnect for this bot.
```
A person with several bots hears it once: one bot sends it with sound and the others without. Nothing the person sends afterwards is fetched from Telegram. The bot link and its token are kept, and the link still counts toward the two limits.

The command's document counts the bots in its `surfaces.channel_bindings` entry, and `enable --restore-held` under `restored`. `telegram_bots` counts the held bindings that are Telegram bots; each stops listening within 30 seconds and tells its chat once that access is off. The count is taken from the stored record of what was held, so a second run of `disable` prints the same number. For a person with two bots and one unused connect link:

```json
"channel_bindings": {"action": "held", "connect_codes_ended": 1, "count": 2, "not_ended": 0, "stopped_after_ms": 59, "stopped_at": "2026-10-01T23:58:06.972819+00:00", "telegram_bots": 2}
```

`enable --restore-held` gives the bots back: each starts polling again, drops whatever Telegram still held for it, and tells its chat once:

```
Your access to {product} is back.
Messages sent while it was off were not received. Send them again.
```

Its document carries `"restored": {"channel_bindings": ["…", "…"], "schedules": [], "telegram_bots": 2}`. A plain `enable` restarts nothing, as for every held binding: each bot stays held and silent, and `tb status` keeps counting it under `held`. The person signs in and presses **Reconnect** on each bot's row, which needs no new token. The press ends the held connection, starts the bot's polling again, drops whatever Telegram still held for it, and shows a new connect link; the person opens the link and presses Start in Telegram, as at the first connection. Between the two steps `tb status` counts the bot under `waiting_connect`.

The pause after another program used a bot's token survives both commands (§ "A second program uses one bot's token").

**A deployment with local passwords.** On a tenant with `HARTMESH_LOCAL_PASSWORDS=allowed` all of this holds too. Name the account by `--email` or `--id`: it has no issuer and subject. `reset_admin` and `accounts new-link` are no way to stop a bot: they end the password and the web sessions, and the person's channels and scheduled tasks keep working (§ "Accounts: the page People and the commands").

### Turning Telegram off and on

1. Write the key and restart the Gateway, when `ai status` shows `"runs_in_flight": 0`, with the secret in the command's environment, as every `up`. Without it, provider keys set in the product stop opening too:

   ```bash
   sed -i '/^HARTMESH_TELEGRAM=/d' /srv/hartmesh/.env
   echo 'HARTMESH_TELEGRAM=off' >> /srv/hartmesh/.env
   since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
   hm up -d --wait gateway
   hm logs --no-log-prefix --since "$since" gateway | grep 'telegram: '
   # … telegram: off (HARTMESH_TELEGRAM=off)
   ```

   The `sed` pattern ends at the `=`, so it leaves the three other Telegram keys alone. `--wait` returns when the Gateway is healthy, by which time the line is written, and `--since` leaves out the lines of earlier starts.
2. `tb status` prints `"enabled": false, "reason": "off"` and the same counts of links as before: nothing was removed.
3. To turn it on again, delete the line or write `on`, and `hm up -d --wait gateway`, with the secret in the command's environment, as every `up`. A few seconds after the command returns, the line reads `telegram: on, …`. Each bot starts polling and first receives what Telegram kept for it: Telegram keeps a bot's unread updates for at most 24 hours, so a message written during a short stop is answered after it if Telegram still holds it, and one written more than 24 hours before the start is lost.

While Telegram is off, bots say nothing, not even that they are off, because a bot that is not polled cannot answer. Tell the administrators of the deployment before a planned stop.

### Rotating the secret

Bot tokens are rewrapped with provider keys, in one rotation (§ "Provider keys in the product", "Rotating the secret").

1. Start the stack with the new value in `HARTMESH_PROVIDER_KEYS_SECRET` and the old one in `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS`. At start the Gateway opens each token under either and stores it again under the new one.
2. Check that `tb status` counts every token as current and shows zero previous and unreadable tokens.
3. Complete the other rotation checks under § "Provider keys in the product" before starting again without the previous value.

A start with the new value and without the previous one leaves every token unreadable (`"unreadable": 12`) and nothing lost: start again with both. Bot tokens are rewrapped only by a start whose line reads `telegram: on`. While Telegram is off or paused, `tokens.previous` stays above 0: keep `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS` until a start with Telegram on has brought it to 0. Rotating this secret does not replace any bot's token at Telegram; only a bot's owner can do that.

### A copy of a deployment

On an unused installation the Gateway offers **Connect Telegram** and starts polling after the first bot is saved. This also works when an earlier version started an empty template on another Docker engine. The Gateway requires no bot links, no saved Telegram owner settings, no explicit adoption and no polling-conflict hold. Removing the last bot preserves its owner’s settings and the host protection.

For a protected installation showing `host-changed`, run `tb status`. Compare `host_id` with `this_host_id` and check `recorded_polling_state`. Matching IDs can accompany a hold recorded during an earlier start. A null current ID means the local Docker engine could not be read. Establish which installation should poll and follow the replacement procedure below before adopting. A template with a recorded ID also needs a readable local engine for automatic first setup.

Two Gateways using the same bot tokens can receive different parts of a person's messages and answer from different copies of the data. A concurrent copy must have Telegram off **before its first boot**, whether it holds one bot or hundreds. A copy includes a snapshot restored onto another VM, a full VM clone and a second stack made from the same data disk. Neither Docker identity nor Telegram polling chooses the intended deployment for the operator.

1. Before a copy that will coexist with its original can start its Gateway, write `HARTMESH_TELEGRAM=off` into the copy's `.env`. For a full VM clone whose containers restart automatically, prevent Docker/container autostart on its first boot, or isolate that guest's outbound network before booting it; keep the isolation until the setting has been written and rendered. Editing `.env` after a normally networked first boot is too late. Start the copy with the setting off and verify `tb status` reports `"reason": "off"`. Its Gateway makes no Telegram call and sends no pending reply or question. The original's `.env` is not changed for this rehearsal.
2. For a move or disaster recovery in which the copy will replace the original, stop the original's polling first: power it off, or write `HARTMESH_TELEGRAM=off` there and run `hm up -d gateway`, with the secret in the command's environment. Confirm that it is stopped before enabling Telegram on the replacement. If the old VM's state cannot be established, keep the replacement off while the operator contains the old VM or revokes the affected tokens. A successful poll by the replacement is not confirmation that the original stopped.
3. If the replacement's Docker engine has another known ID than the one the database recorded, it polls nothing and logs:

   ```
   telegram: paused (host-changed); run python -m app.telegram_bots.cli adopt
   ```

   After confirming the original no longer polls, run:

   ```bash
   tb adopt
   since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
   hm restart gateway
   sleep 120
   hm logs --no-log-prefix --since "$since" gateway | grep 'telegram: '
   ```

   `adopt` records the operator's statement and takes effect at the restart. It proves neither that the original was stopped nor that another deployment lacks the same tokens.
4. A full VM clone can preserve the Docker engine ID, secret and database. An unreadable engine ID also leaves the host check unapplied, as `host_unreadable` reports. The broad-conflict latch below is a best-effort response to observed 409s, not a guarantee that the copy stays silent or the original keeps answering. Both may send before it triggers, either may pause, and interleaved successful polls may prevent it from triggering at all. The required protection for concurrent copies is step 1, not a bot-count threshold.

This is the second operator statement required for a move, beside `ai adopt-host` (§ "Storage and agents", "Backup and restore"). One concerns sandboxes and the other bots.

### Another deployment polls the same bots

A process can latch `polled-elsewhere` when, during its first 60 seconds, at least two eligible bots have answered only 409 and form more than half of the links polled, spanning two owners or the one owner of every link. Existing conflicts and webhooks are set aside. It describes that process's observations; it does not identify a copy or elect an original.

Until the startup rule answers, the process holds at most ten updates per link without handling or acknowledging them, and its senders wait. A false answer releases them, normally after the first poll results. A true answer cancels the pollers and drops its locally held updates without acknowledging them, writing `updates_dropped`; it retains each connect-code security guard already committed for a polling conflict. It causes no new link lifecycle, pause, binding, action or chat state. An early success can permit a clone's senders to start; alternating successful polls can evade the latch. A one-bot deployment uses its individual conflict rule. Inspect both deployments after any collision, even when one has the line below.

1. The line and persistent state are:

   ```
   telegram: paused (polled-elsewhere); run python -m app.telegram_bots.cli resume
   ```

   A latched process stays paused across restarts. The original can be that process too.
2. Identify the intended deployment from the operator's inventory and current data. Stop every unintended deployment's polling with `HARTMESH_TELEGRAM=off`, or power it off. Do not repeatedly resume both. If the cause may be token theft rather than the operator's own copy, replace the affected tokens (§ "A leaked token").
3. Once unintended polling is stopped, on the intended deployment run:

   ```bash
   tb resume
   since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
   hm restart gateway
   sleep 120
   hm logs --no-log-prefix --since "$since" gateway | grep 'telegram: '
   ```

   `resume` records that polling is allowed and requires the restart. An `on` line followed by `paused (polled-elsewhere)` means broad conflict was observed again. An `on` line alone is not proof of exclusive polling: verify the other deployment remains off, and check the intended deployment's per-link states and a test chat. Both deployments may already have sent messages, and a duplicate or unfamiliar button may need explaining to the affected person.
4. On the intended deployment, `tb status` reports `acts_paused` and each affected bot's `acts_paused_since`. After the other program is confirmed stopped, each owner settles that bot's pause on the web with **That was me**, or replaces its token. Neither `adopt` nor `resume` ends the pause. Review the affected conversations before resuming; the detector cannot merge actions made in divergent databases.

### A second program uses one bot's token

When one bot is polled by another program for 60 seconds without a single successful poll here, or has a webhook set, the product treats it as proof that somebody else holds that bot's token. It stops serving that bot, tells its chat once that another program is using the bot, and probes every 30 seconds for 24 hours. When the other program stops, the bot answers again by itself. From the first moment, and until its owner acts on the web, the bot stands under the pause: Allow on a blocked site's card answers that it is paused, and every other answer in a chat goes on. The pause records that somebody else held the token, and the owner settles it.

For a bot still being connected, the first observed polling conflict also invalidates connect links issued before that conflict, without waiting for the 60-second health threshold. The product records this guard durably, and it survives Gateway restarts. Replacing the token invalidates earlier connect links too. The person obtains a fresh link in the web app after the other program has stopped. This guard does not detect a token holder whose polling never causes an observed conflict; after a suspected leak the owner replaces the token and verifies the account shown on the web.

The owner ends the pause in the web app, never in the chat: by pasting a new token for that bot, or by confirming **That was me** once the other program has stopped. The operator cannot end it and does not need to: no restart, no `enable`, no `adopt` and no `resume` ends it.

What the operator sees: `tb status` lists the link under `attention` with `"health": "conflict"`, or with `"health": "ok"` and `acts_paused_since` set; the log has `telegram_bots health … to=conflict reason=second-poller` or `reason=webhook`.

**A conflict that does not end.** After 24 hours the product stops probing; the row in the web app then offers **Try now**.

1. `tb status --owner <account id>` shows `conflict_since`, `probe_until` and `webhook`. `"webhook": true` means the bot is connected to another service by a webhook; `false` means another program polls it.
2. Tell the owner what the web app tells them. For a webhook: press **Use it here**, which disconnects the bot from the other service. For another poller the owner knows: stop that program, then **Try now**. For one the owner does not know: replace the token in BotFather and paste the new one, which also ends the pause.
3. The row and `tb status` then read `connected` and `ok`. Nothing is asked of the operator.

### A leaked token

A bot's token gives no way into the deployment: only the Gateway fetches a bot's updates, only the bound account's messages are acted on, and a button does what the stored record says, not what the message above it says. Whoever holds a token can read what is sent to that bot from then on and can write and edit in the bot's name, so a token that may have leaked is replaced.

1. Only the bot's owner can replace it: in BotFather, which issues a new token, and then by **Paste a new token** on the bot's row in the web app.
2. The old token stops working at Telegram at once. Between the two steps the bot is rejected: `tb status` lists it with `"health": "token_rejected"`, and the row in the web app asks for the new token. The product counts a token as rejected only when Telegram has refused it twice, 30 seconds apart, so the state shows about half a minute after the old token stopped working; one refused call, or a "not found" answer to one call, never marks a bot rejected.
3. A leak of the secret together with a database backup exposes every token of the deployment. Rotate the secret (§ "Rotating the secret") and ask every person to replace each bot's token; `tb status` gives the number of links and people.

The Gateway never logs a token, and `tb` never prints one. If a token is found in a file or a ticket, treat it as leaked.

### Replacing a bot

Pasting the token of another bot requests a replacement under a required `operation_id`, reused for an HTTP retry of that paste. Token validation with Telegram precedes the local transaction. One SQL transaction validates the successor and connect-code allowance, revokes the old binding, removes its mapping, replaces the link, stores the encrypted successor and its code, and writes the receipt event with its `operation_id` column and `detail.old_link_id`/`detail.new_link_id`. A precommit refusal keeps the old link; no poller is stopped first. A lost HTTP response resolves the same receipt rather than deleting another bot. After commit the supervisor fences the old generation and starts the saved successor. A Telegram startup or webhook-takeover failure then appears as **saved, not available yet** on that successor, not as an unchanged old bot or a rollback. The operator checks the saved bot's state and helps the person complete its connection; no raw token belongs in a support message.

### A bot that Telegram limits

Telegram answers 429 when a bot sends too much. The product respects `retry_after`. A durable final answer, file or question remains pending after the immediate attempts are exhausted; it is retried automatically with delivery-only backoff from 5 seconds to a 300-second cap, or at Telegram's longer requested wait. No new user message, Gateway restart or model run is needed. A deferred send releases its worker so another bot can deliver. There are at most eight delivery workers across the deployment and one per link.

Each final message/file part has its own acknowledgement. Acknowledged parts are not sent again; if Telegram accepted a part but its acknowledgement was lost, that part can arrive twice. The journal cannot promise exactly-once delivery by Telegram. The row in the web app explains delayed delivery, and the full answer remains in the conversation. When sends have been refused for ten minutes, `tb status` reports `limited_since`; the mark clears after the next accepted final send.

1. Leave the persisted delivery queued while Telegram is reachable but rate limiting. It retries without another press from the person.
2. If the delay persists, check the VM's clock, network and the log's `retry_after`/`send_failed` events. A rejected token, blocked chat or disabled owner has its own repair path; restarting alone does not repair those causes.


### Backup and restore

The backup of record is the platform's snapshot of the data disk (§ "Storage and agents", "Backup and restore"). Bot links, encrypted tokens, bindings, buttons and the record of what was done from Telegram are rows of the same database, so the snapshot covers them, and no step on the guest is needed. The secret is not on the data disk and must be supplied to the restored stack.

**Restoring on the same VM** follows the five steps of that section unchanged. After step 5:

```bash
hm logs --no-log-prefix gateway | grep 'telegram: ' | tail -n 2
tb status
```

The last line that begins `telegram: ` is the state; after `telegram: on, …` wait 60 seconds more for a second line (§ "Another deployment polls the same bots").

**Restoring onto another VM** adds § "A copy of a deployment": `HARTMESH_TELEGRAM=off` first when the original still runs; `tb adopt` when the line asks for it.

What a restore does to chats. Telegram keeps its own copy of every chat, and the restored database is older than it:

| In the chat | After the restore |
| --- | --- |
| A question, a result or a notice that was waiting to be sent when the snapshot was taken | It is sent again, so a person can receive it a second time. |
| A message the bot sent after the snapshot | It stays in the chat. Its buttons answer "Nothing is waiting on this any more." and change nothing. |
| A token replaced after the snapshot | The database holds the old one, which Telegram rejects: `"health": "token_rejected"`. The owner pastes the current token again. |
| A bot connected after the snapshot | The link exists without its binding, or not at all. The bot answers the person as it answers a stranger, or not at all. The person connects it again in the web app. |
| A bot removed after the snapshot | The link is back. If the person deleted the bot in BotFather, it reads `token_rejected`; the person removes it again. |
| A reply, a decision or an acceptance made after the snapshot | It is gone with everything else the deployment did since, as with any restore. Nothing is replayed from Telegram: the record of events and the record of what was sent share the one database and are restored together. |
| A message a person sent while the stack was down | It is answered after the start if Telegram still holds it; Telegram keeps an update for at most 24 hours. |
| A person whose access was turned off after the snapshot | Their access is on again and their bots answer. Run `accounts disable` again before telling people that the service is back. |
| Bots removed with `tb remove` after the snapshot | The links are back, held or working. Run it again. |

Tell the administrators of the deployment that people may see a question twice and may have to answer again what they answered after the snapshot.

### Upgrading and rolling back

**Upgrading** to the first release that carries Telegram bots needs nothing in `.env`. Telegram is on after it unless `HARTMESH_TELEGRAM=off` is written first, and no bot can be added until the Gateway is started with `HARTMESH_PROVIDER_KEYS_SECRET`.

1. Snapshot the data disk at the platform. It is the only way back to the earlier release.
2. Replace `/opt/hartmesh` with the new bundle and `hm up -d --wait`, as for every upgrade.
3. Read the lines:

   | Where | Expected |
   | --- | --- |
   | `render_config: wrote` | `…; telegram=on; …`, or `telegram=on, bots cannot be added (HARTMESH_PROVIDER_KEYS_SECRET not set)` |
   | `telegram: ` | `telegram: on, awaiting the first bot connection`, or `telegram: not started (HARTMESH_PROVIDER_KEYS_SECRET is not set)` |
   | `tb status` | `"links": 0`, `"polling_state": "running"`, `"host_id": null` until the first bot is saved or the engine is explicitly adopted |

What the upgrade changes on the VM: the configuration format, 54 to 55, which the bundle's template carries and the Gateway renders by itself; and the database head, `0041_storage_host_replacements` to `0044_telegram_assistant_ids`, three additive migrations that the Gateway applies at its start: `0042_telegram_bots` adds fifteen new tables, `0043_telegram_inbox_chat_scope` scopes retained inbox message identities to their chat, and `0044_telegram_assistant_ids` retains opaque assistant-message ids. No existing table or column changes. The Gateway opens outgoing connections to `api.telegram.org:443`, one long-lived request per bot; a front door or firewall that filters outgoing traffic must admit it.

**Rolling back** has two ways, and the first is nearly always the right one.

*Turning the feature off* keeps the release and removes nothing (§ "Turning Telegram off and on").

*Returning to the earlier release* is a restore of the snapshot taken before the upgrade. An earlier Gateway does not start on a database whose head it does not know, which is this README's rule for every release that added a migration. Everything the deployment did since the upgrade is lost. The migration's own downgrade is not a way back on a tenant that used the feature: it refuses with `Refusing to erase Telegram bot links, tokens or history` while any bot link, bot event, act from a chat or queued message is on record, and drops the fifteen tables only on a database that holds none.

*Returning to an earlier release that already carried Telegram bots*, from one that carries more of the feature, needs no restore, because the database head is the same. The earlier Gateway does not know the records the later one wrote, so it may run on that database only with `HARTMESH_TELEGRAM=off`, and for no longer than needed, because its sweeps still run and know only its own records. Write the key before starting the earlier bundle, and turn Telegram on again only with the later release, or restore the snapshot taken before that upgrade.

After a rollback by restore every bot stays in its owner's Telegram account and answers nothing. Tell people so; the bots work again, with a new set-up, when the tenant is upgraded again.

### Removing the bots of a person who left

Turning a person's access off stops their bots and keeps their links, which still count toward the deployment's limit. Each bot itself belongs to the person's Telegram account, not to the deployment, and stays there.

1. Turn the access off, if it is not: `accounts disable` (§ "Sign-in"). Its document prints `"telegram_bots": 2` and, under `account`, the account's `id`.
2. Remove the links:

   ```bash
   tb remove --owner 1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c
   ```

   It prints `"removed": 2` and the note `2 bot links of account 1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c removed; the bots stay in that person's Telegram account and their tokens were not revoked`. The Gateway forgets the bots within 30 seconds. Nothing is written to any chat: each chat was already told that access is off.
3. `tb status --owner 1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c` prints `"links": []`.

The command refuses for an account whose access is on: a person who is still there removes their own bots in the web app, which also says goodbye in each chat. It deletes the encrypted tokens with the links, so nothing here can use those bots again; the copies in earlier snapshots follow the platform's retention. The person's conversations, settings and the record of what they did from Telegram are kept. If the person later returns and is enabled, they connect their bots again with the tokens BotFather shows them.

**On a deployment with local passwords** the same two steps work; name the account by `--email` or `--id` in step 1. There is also a form that leaves the account on:

```bash
tb remove --local-account pat@example.com
```

This form accepts only an account that has no identity-provider identity and needs no prior `disable`. It removes every bot link of that person exactly as `tb remove --owner` does, and its note begins `the account itself stays usable for whoever holds its password`. For an account that signs in through an identity provider it refuses with the reason `not-local-account`: "This account signs in through an identity provider; turn its access off with `accounts disable` first". The Gateway forgets the bots within 30 seconds and calls no Telegram method for them, so their chats are told nothing: tell the person, or the administrators of the deployment, that the bots no longer answer.

Deleting the account (`accounts release-seat`, or **Delete account** on the page) removes the bot links by itself (§ "What stands in the way of a deletion"). `tb remove --owner` is for a person whose account stays, turned off.

### The log

The Gateway writes one line per event about bots, each beginning with the word `telegram_bots` and the event's name, followed by `key=value` pairs. Every line of the Gateway begins with its own prefix, `<date> <time> - <logger> - <LEVEL> - `, for example `2026-11-03 09:14:02 - app.telegram_bots.polling - WARNING - telegram_bots poll_error …`; the examples here leave the prefix out, and the `grep` below matches the text after it.

```
telegram_bots poll_error link=4c1f0a9e2b7d4e6f8a1c3d5e7f9b0a2c bot=7512345678 error=Conflict http=409 streak=1 retry_in=1.0 desc=other-poller
telegram_bots health link=4c1f0a9e2b7d4e6f8a1c3d5e7f9b0a2c bot=7512345678 from=ok to=conflict reason=second-poller
```

`link` is a bot link's id and `bot` the Telegram bot id; with these two, `tb status --owner` and the queries of § "What is kept" tie a line to a person. One `grep` finds them all:

```bash
hm logs --no-log-prefix gateway | grep ' - telegram_bots '
```

| Event | It means | What to do |
| --- | --- | --- |
| `supervisor_start`, `supervisor_ready`, `supervisor_stop` | The supervisor read the links, finished the first attempt for each, or stopped. `supervisor_ready` carries `links`, `ok` and `failing`. | Nothing. |
| `polling_refused` | Nothing polls, for the `reason` printed: `off`, `auth-disabled`, `unbound-allowed`, `run-events-not-db`, `several-workers`, `channel-service-failed`, `gateway-not-ready`, `secret-missing`, `secret-invalid`, `host-changed` or `polled-elsewhere`. It is an error line, except `off` at INFO and `secret-missing` at WARNING, which is where a tenant stands until the secret is set. For `polled-elsewhere` it carries how many links were polled, how many answered only 409, and how many people own those. | The row of the same cause in § "Reading the start-up lines". |
| `bot_start`, `poll_first_ok`, `bot_stop` | One bot started, received its first answer from Telegram, or stopped, with the reason (`removed`, `held`, `token-stored`, `deployment`, `policy-off`). | Nothing. |
| `bot_start_failed` | Telegram could not be asked about one bot, for a cause other than a rejected token, or its first start failed with `cause`. It is tried again, after `retry_in` seconds when Telegram asked for a wait. The other bots go on. A token counts as rejected only after Telegram refused it twice, 30 seconds apart. | If every bot fails: the VM's route to `api.telegram.org`. |
| `poll_error`, `poll_recovered` | A poll failed; the first of a run is a warning and the rest are written at DEBUG. `poll_recovered` gives how long the run lasted. | A run on one bot with `http=409`: § "A second program uses one bot's token". Runs on every bot with `error=NetworkError`: the network. |
| `health` | One bot's health changed, `from` one value `to` another, with the reason: `second-poller`, `webhook`, `network`, `invalid-token`, `task-died`, `secret`, `agent`, `probe-ok`, `recovered`. | `to=conflict`: § "A second program uses one bot's token". `to=token_rejected`: the owner pastes a new token. `to=unreachable`: the network; it recovers by itself. `to=stopped`: the next row. `to=secret_unreadable`: § "The secret that protects bot tokens". `to=agent_unavailable`: nothing; what the bot is connected to cannot serve that person now. |
| `poll_task_died` | A bot's poller ended on an error the product did not foresee; the traceback follows. After five in ten minutes the bot is `stopped`. | Report the traceback to the product's maintainers. The owner's **Try now**, or `hm restart gateway`, starts the bot again. |
| `state` | A link's state changed: `held`, `restored`, `forbidden` on a current-token/current-binding send to the bound private chat, `inbound` when a message from that chat shows it was unblocked, `bound` when a person pressed Start, or `disconnected`. Only a refusal involving the bound chat can mark its link blocked; failures of stranger notices, group/profile operations and callback acknowledgements remain local to those operations. | Nothing. |
| `conflict_probing_ended` | 24 hours of probing passed without the conflict ending. | § "A conflict that does not end". |
| `notice` | The bot told its chat one of the once-only sentences, failed to, or held it back because the chat had it within 24 hours; `key` names it. | Nothing. |
| `webhook` | A bot's owner removed its webhook with **Use it here** (`deleted`). | Nothing. |
| `pending_dropped` | A bot dropped what Telegram held for it, after `enable --restore-held`. | Nothing. |
| `retry_after`, `send_failed` | Telegram slowed a bot down beyond the built-in waits, or a send gave up. | § "A bot that Telegram limits". |
| `retention_sweep` | The daily sweep ran, with the number of rows it deleted (§ "What is kept"). | Nothing. |
| `chat_turn_held`, `chat_observation_held`, `chat_dispatch_result_held`, `chat_retry_result_held`, `chat_final_unplanned`, `chat_preview_held` | Part of a chat's turn failed or is being tried again. `turn` and `run` name the message, and `cause` says why: up to four links, each the error's class, a fixed word when it has one, and the file and line that raised it. | Only one turn runs in a chat at a time, so one that does not end holds that chat. Report the line to the product's maintainers. |
| `chat_close_held` | A turn that could not finish could not write its ending, so the person heard nothing, or, with `state` and `reason`, it left that ending to recovery. The chat is free and the next message runs. | Report the line to the product's maintainers. |
| `chat_join_held` | A long message, album or forward could not go on after joining its parts, with `cause`. The person is offered Try again, or it stays in line if only the notice failed. A second line for the same chat means even that offer failed, and the next start of that bot or the Gateway closes it. | One line needs nothing. Report the line if it repeats. |
| `chat_startup_page_held`, `chat_startup_input_held` | A message left open by a stopped Gateway, or by a bot that was restarted or given a new token, could not be read back or closed, with `cause`. It stays held. | Report the line to the product's maintainers. |
| `chat_run_failed` | A run ended in failure and the chat was told so. `status` is the run's, and `outcome` names the sentence the person read. | Read the Gateway's lines for that `run`. |
| `chat_final_undeliverable` | A run finished and its reply could not be planned within two minutes, so the person read that the answer is on the web, with a link to it, or that something went wrong, with Try again, if the run wrote no answer. `output` and `inventory` give the state and reason of the run's proof. | Report the line to the product's maintainers. |
| `chat_turn_waiting` | A turn has gone on for ten minutes, with the run's `status` and `waited_s`. `worker=queued` means no run has started because every worker is busy; a message waits for a worker for as long as that takes, and a worker lets go once its run has started. Written once per turn. | Nothing while the run is doing long work. The person can send `/stop`. Many `worker=queued` lines mean runs are not starting: look at the Gateway. |
| `delivery_source_gone`, `delivery_source_unread` | A saved reply could not be sent because its answer is gone or changed, usually because the conversation was deleted, or because the answer could not be read just now. The first ends that delivery and tells the person. The second tries again later, with `attempts`, and later deliveries go on. | One line needs nothing. A run of `delivery_source_unread`: read the Gateway's lines around it. |
| `update_skipped` | One update kept failing for a minute, so the bot let it go and read on. Its sender is answered with "That message could not be read". `update` is Telegram's id and `cause` says why. | That message was not answered. Report the line to the product's maintainers. |
| `handler_failed`, `maintenance_failed`, `sender_worker_failed` | A message handler, the background job named by `job`, or one delivery failed, with `cause`. A job runs again at its next interval and a delivery is tried again. | One line needs nothing. The same line repeating: report it to the product's maintainers. |
| `publication_recovery_pass`, `publication_recovery_failed`, `publication_recovery_held` | The number of saved replies one recovery pass could not finish moved to `held`, of the `scanned` it read, or a pass failed with `cause`. A pass that scanned nothing looked at nothing, so its `held=0` says nothing. | `held` above 0 that does not fall: report it to the product's maintainers. |
| `updates_dropped` | This process met the broad-conflict condition and dropped the `n` updates held during startup without acknowledging them. It may be the original or a copy. | § "Another deployment polls the same bots". |
| `host_unreadable` | The local Docker engine ID was unavailable within the two-second startup check. See the accompanying startup line. An unused database with a recorded engine needs a readable ID for first setup; an existing host-change hold also stays in effect. | `docker info` on the VM; if this VM is a copy, § "A copy of a deployment". |
| `voice_unqualified` | A listed provider does not qualify for voice notes; `reason` names the provider and the field or variable. Written once per process for each value. | § "The keys", `HARTMESH_TELEGRAM_VOICE`. |
| `voice_note_failed`, `voice_note_held`, `voice_note_unanswered` | The service refused or could not transcribe a note, or the note could not go on, with the class of `error`. The person is told and the recording is never sent again. `voice_note_unanswered` means even that sentence failed. | Nothing unless it repeats. |
| `supervisor_check_failed`, `supervisor_start_failed` | The check of the deployment or the start of the bots raised, with the class of `error` and no traceback. Nothing polls, and the sweeps go on. | § "Reading the start-up lines", `channel-service-failed`; report the line if a restart does not clear it. |
| `claim_recovery_failed` | At a start, deliveries an earlier process left claimed could not be taken back, with `cause`. It is tried again, and the start fails after the last try. | If `supervisor_start_failed` follows, that row. |
| `copy_latch_write_failed`, `copy_latch_unpersisted` | The pause for `polled-elsewhere` could not be saved. The first is one failed attempt, retried. The second means the Gateway stopped first: that process stayed paused, and the next start decides again. | § "Another deployment polls the same bots". |
| `poll_death_write_failed`, `poll_restart_write_failed` | A bot's poller ended or was restarting and that could not be written, with `cause`. It is tried again every second. | Nothing unless it repeats; then the database. |
| `bot_stop_failed`, `bot_retirement_failed`, `profile_removed_failed` | Stopping or retiring a bot failed, or its last profile text could not be set, with the class of `error`. The bot stops either way. | Nothing. |
| `after_commit_failed` | A change on the web was saved, and what follows it, such as starting the bot, failed. The row's health shows what the bot is doing. | Nothing unless the row says so. |
| `token_check_failed` | Telegram could not be asked about a pasted token. The person reads that Telegram could not be reached. | Nothing unless it repeats; then the network. |
| `feature_unavailable` | `/api/features` could not build its `telegram` key, so the web says Telegram is switched off until a read succeeds. | Nothing unless it repeats. |
| `press_failed` | A button press failed after Telegram was answered, with `kind` and `cause`. The person is told to tap again, or that something went wrong where a saved answer has left its keyboard. | Report the line if it repeats. |
| `human_input_invalid` | A run's question could not be read, so the chat shows the fixed sentence instead of its buttons. `source` is `ask_clarification`, `sandbox_network` or `unsupported`. | Report the line to the product's maintainers. |
| `file_read_failed`, `file_write_notice_failed` | A file of a person's message could not be read from Telegram, or the sentence saying a file was not saved could not be written, with the class of `error`. | Nothing unless it repeats. |
| `skill_lookup_failed` | A slash word could not be checked against the person's skills, with the class of `error`. It answers as a failed message. | Nothing unless it repeats. |
| `profile_push_failed` | A bot's name, description, commands or picture could not be set. It is retried for 24 hours. | Nothing unless the row says so. |
| `notice_button` | A once-only sentence went out without its button, because building the address raised, with the class of `error`. A deployment with no public address leaves the button out with no line. | Nothing unless it repeats. |
| `managed_update_ignored`, `preview_cleanup_unavailable` | Telegram sent an update stage one does not use, or a temporary preview could not be deleted. Both at INFO. | Nothing. |

Lines at DEBUG (`poll`, `conflict_probe`, `offset_confirmed`) appear only when the Gateway's log level is lowered.

Lines about a run do not begin with `telegram_bots`. Search for the `run` of a `chat_*` line: `Run <run> output could not be confirmed: <cause>`, `Run output read failed run_id=<run> cause=<cause>` and `Run <run> was fenced and local execution stopped: <reason>` say why its reply cannot be proved.

**Never logged** by the code of the Telegram bots, at any level: a token or any part of one; a connect code; the id behind a button; a message's text, caption or file name; a voice note or its transcript; a webhook's address; a person's Telegram id, name or username; a chat id. An error from Telegram is logged by its class and one word for the description, from a closed list, never Telegram's own text; a network error by its class alone, because its text can hold a request address. The Telegram library's own logger is held at INFO, because at DEBUG it would print the answers of calls, which can include a token. A log level alone does not keep a token out, so two controls do, at every level: the Gateway logs only the class of an error the Telegram library raised and never its text, which can contain the whole token; and one log filter, `BotTokenLogFilter`, installed before the first bot is built on every handler of the root logger and of every logger that does not propagate to it, such as uvicorn's, replaces anything of a token's shape with `<bot token>` in every record of every logger and drops the library's record that carries raw updates. `<bot token>` in a line is that filter's mark. The supervisor sets the HTTP client's loggers `httpx` and `httpcore` to WARNING, so that a poll leaves no line. The channel manager, which every channel shares, names a bot's chat by its connection id (`connection=<id>`, the `connection_id` of `telegram_bot_links`) and a refused file by its place in the message (`file=#0`). It can log the text of a failed send's exception; the filter removes a token from that. A failed database statement is logged without its values, in every table. What a turn does after that is ordinary work of the product, logged as it is for a chat on the web: the upload route logs the name of a file it saves (`Saved file: <name>`), and the sandbox audit logs the commands the agent runs (`[SandboxAudit]`), which can hold a file's name.

### What is kept

| Record | Kept for |
| --- | --- |
| Bot links with their encrypted tokens | Until the person removes the bot or replaces it by the token of another bot, or `tb remove`. The deletion of a custom agent keeps the link. |
| Actions journaled from a chat, with the actor, bot and operation ID (`telegram_acts`). These include network decisions, voice notes, settings changes, instance file writes and Work actions. | 400 days (`ACT_RETENTION_DAYS`) for eligible settled actions. An unfinished delivery or continuation retains the records it needs. |
| What happened to each bot link: added, connected, token replaced, held, a conflict and its end, a rejected token, stopped, policy off/on and removal (including agent deletion) (`telegram_bot_link_events`) | 400 days (`LINK_EVENT_RETENTION_DAYS`); kept after the link is gone. |
| Durable replies (`telegram_outbox`), with ordered part/source references, acknowledgements, binding generation and claim ownership | At least 30 days after a row was sent, skipped or terminally failed (`OUTBOX_RETENTION_DAYS`), and longer while live callback dependencies, unfinished inputs or an unresolved attempt need it. Recoverable pending delivery is kept until settled; an immediate retry limit does not discard it. |
| Durable inbound classification, stable action ids, exact conversation/run/output references and joined-message membership (`telegram_inbound_marks`) | Pending until settled, then seven days (`INBOUND_RETENTION_DAYS`). The row holds the person's text so that **Try again** can resend it, so that button stops working after those seven days. No raw voice audio is stored. |
| Buttons (`telegram_callbacks`), which can hold the text sent with a file and what was typed into a form | Seven days after use, and 180 days at most. A closed prompt, which holds no typed text, stays the 180 days so that a late reply to it can be recognized. Authorization ends at 180 days or an earlier expiry. Unfinished delivery may retain bookkeeping longer without extending authority. |
| A voice note's audio | Never stored. |
| A voice note's transcript | As the person's message, in `telegram_inbound_marks`. The bot's echo of it stays in `telegram_outbox` for as long as a reply does. |
| A person's Telegram settings (`telegram_person_settings`) | Kept; nothing deletes them. |
| The Telegram account a person connected: id, first name, username (`telegram_accounts`) | Until that binding ends, or `tb remove`. |
| The Telegram id a bot is connected to, which finds the same conversation when that account reconnects (`channel_connections`) | Until the bot is removed or replaced by another bot, or `tb remove`. The name beside it goes when the bot is disconnected. |
| The chat id in the metadata of a conversation started under release 48 (`channel_source.chat_id` in `threads_meta`), which in a private chat is the person's Telegram id | As long as the conversation: removing the bot leaves it, and deleting the conversation removes it. Later conversations do not store it. |
| The Telegram id and chat id on each act (`telegram_acts`) | 400 days, also after the bot is removed. |
| A file sent without a caption, by name and Telegram file id (`telegram_pending_files`) | Swept after 24 hours (`files.pending_ttl_hours`). |
| The chat id and message id that recognize a message delivered twice (`webhook_deliveries`) | From ten minutes on, removed when the next message of any channel is admitted. |

Disconnect all on the web also revokes held bindings and old waiting codes; a later restore-held cannot undo it.

One sweep a day in the Gateway (`sweep_retention`, first one hour after a start) deletes what is past its time and writes one `telegram_bots retention_sweep` line with the four counts: inbound tombstones, outbox rows, acts and events. Buttons and files without a caption have their own sweep each hour. All of them run whether or not the bots do: while Telegram is off or paused, or its secret is missing, what is past its time still goes, and only what has not settled waits for the bots. Only a Gateway that is not running stops them. A conversation held in Telegram is an ordinary conversation of the product and is kept as every conversation is. Deleting one in the product does not reach the copies of its messages in `telegram_inbound_marks`, `telegram_outbox` and `telegram_callbacks`, which end at their own time above. Removing a bot deletes its rows in those three tables at once.

**Download all my data** (§ "Download all my data") gains one file, `telegram.json`, with three parts: `settings` (time zone, language, notification settings and the agreement to voice notes); `bots` (each bot's id, what it is connected to, username, origin, state, health, the Telegram name it is connected as, and its dates; never a token); and `acts` (each act's id, kind, state, reason, bot id, targets and date; never its content). The file is left out for a person who has neither settings nor a bot.

**What was done from Telegram, by whom and on which bot.** No screen shows this record; the database answers. Run a query with:

```bash
hm exec -T postgres psql -U deerflow -d deerflow -c "<query>"
```

The acts of the last seven days:

```sql
SELECT a.created_at, a.kind, a.state, a.reason, u.email AS person, a.owner_user_id,
       a.bot_id, a.instance_id, a.work_id, a.request_id, a.id AS operation_id
FROM telegram_acts a LEFT JOIN users u ON u.id = a.owner_user_id
WHERE a.created_at >= now() - interval '7 days'
ORDER BY a.created_at;
```

The channel journals `network`, `voice_note`, `settings` and `file_put`. Work journals `delegate`, `edit`, `cancel`, `respond`, `route`, `decide`, `accept`, `changes_requested`, `activate`, `activate_context` and `stop`. A combined decision and resume can have a primary decision and a separate activation. Inspect each operation’s `state` and `reason`. For a Work action, `done` records a confirmed effect, `pending` and `waiting` can still need reconciliation, and `uncertain` leaves the effect unconfirmed. `refused` and `conflict` record an unsuccessful action. The journal creation time is the admission time. To see when a decision took effect, match the `decide` operation ID, instance and Work ID to `agent_work_events` and read its `created_at` timestamp.

The history of one bot, by its `bot_id`, is in `telegram_bot_link_events` (`action`, `actor_id`, `created_at`), where the actor `system` is the Gateway and `host` an operator command. A bot's `conflict`, `conflict_ended`, `token_rejected` and `stopped` rows say when another program took it, when that ended, and when it stopped. The `policy_off` and `policy_on` events record employee policy availability changes. The `agent_removed` event records bot removal after confirmed agent deletion.

### What people should know about Telegram

Telegram is a service of its own, and some of what it does no setting of this product changes. The eleven sentences below are the statement a provider gives the people who use the bots. `{product}` stands for the product's name (`HARTMESH_PRODUCT_NAME`).

1. Telegram is a separate service. What a person exchanges with a bot, including files and voice notes, passes through Telegram's servers and is kept by Telegram in that person's account until the person deletes it there. Bot chats are not end-to-end encrypted. {product} cannot read or delete Telegram's copy.
2. Each bot belongs to the Telegram account of the person who created it. After it is removed from {product} it stays in that account until the person deletes it in BotFather.
3. A bot answers only the one Telegram account its owner connected, and only in a private chat. Anyone else gets, now and then, a fixed sentence that names no owner and no agent, and nothing more. The bot's name and picture are visible to anyone on Telegram who finds it.
4. A bot's token is a password for that bot. It is entered only in the web app, stored encrypted under the deployment's key secret, and never shown again. Whoever holds a token can read what is sent to that bot and write in its name, so a token that may have leaked is replaced.
5. Whoever can open a person's Telegram can write to that person's bots as that person. A lost phone is handled by ending its Telegram session from another device and pressing Disconnect all bots in the web app. From a chat nobody can change who has access or add a bot's token.
6. A notification can show the first lines of a message on a locked phone. Telegram and the phone can hide previews.
7. On a deployment that signs people in through an identity provider, when a person's access is turned off, their bots say so once and stop. On a deployment with local passwords the provider cannot turn one person's access off; it can remove that person's bots. What the person sends afterwards is not received.
8. Voice notes are turned into text by OpenAI or Google Gemini, and only when the deployment already offers that provider's models at the provider's own address, after the person agrees once. {product} does not store the recording; the provider's own terms govern what it keeps. Otherwise voice notes are not accepted.
9. Link previews are switched off on every message, so that Telegram does not fetch an address that appears in an answer.
10. A copy must have `HARTMESH_TELEGRAM=off` before its first boot while the original runs; cloned guests must not autostart a networked Gateway before that setting is applied. A full clone can pass the host check. The broad-conflict latch can pause either deployment and can miss interleaved successful polls, so it guarantees neither a silent copy nor an uninterrupted original. The operator keeps the unintended deployment off and checks both after a collision.
11. The operator's tool shows counts of bots and their states, never a token and never a bot's username. The log holds no token. The lines written for the bots hold no message text, no file name and no Telegram id of a person; they name a bot by its Telegram bot id and a link or a connection by its id. The work of a turn is logged as it is for a chat on the web, which can show a file's name and the commands the agent ran. The database holds each bot's username and the Telegram name and id it is connected as; the conversations held in Telegram, which are ordinary conversations of {product}; the content of what was done from a chat, such as the text of an answer; the text of a message kept for one tap of Try again; and a voice note's transcript, which is kept as the person's message is. Deleting a conversation in {product} does not reach the copies of its messages kept for delivery and for its buttons, which end at their own time. The provider that runs the deployment holds the secret that opens the tokens.

### What is not covered

- Files larger than 20 MB coming in and 50 MB going out are Telegram's limits for bots; the bot hands the person over to the web app for them.
- The other channels of this profile have no words for a person whose access is turned off (§ "Sign-in").
- On a deployment with local passwords no command turns one person's access off, so that person's bots are stopped only by removing them (§ "Removing the bots of a person who left").

## MCP connections

Personal chats, custom agents and schedules use the MCP connections configured for them. When company connections are enabled, a synth's owner switches a company connection on for that synth on that synth's **Settings** tab. That synth can use the grant in conversations, its tasks, work started by a package the operator has approved, and the final reply for an unattended large job. Each of those uses can call the service without asking for permission first. Anyone who has access to the synth can ask it to send information it can read, including conversations, attachments, its files and the company’s Shared folder. The synth can also act on information returned by an outside service. Give only the connections the work needs and use a service account with limited rights. The service sees that account regardless of who asked. Helpers have no connection of their own. The owner's changes apply from the next action. Telegram shows the synth's answers. Open the conversation on the web for connection activity.

A synth owner can grant a company connection made by sign-in on the synth's **Settings** tab in the same way as a company connection added by address.

In this profile the people who administer a deployment are tenants, not its
operator. `compose.yaml` says so to the Gateway with
`DEER_FLOW_TENANT_WRITTEN_ENDPOINTS: "on"`. It is a fixed value in the
Gateway's `environment:` block, so a line of the same name in the tenant
`.env` does not change it; only the exact value `on` counts.

With it, MCP connections made in the product follow two rules. They cover a
deployment connection on the Tools screen, a capability installed for the
deployment, and an administrator's own personal connection.

- **Values are sent as typed.** A value that begins with `$` is that text,
  not a reference: the `$NAME` substitution of `extensions_config.json` does
  not apply in this profile, for any field. Saving a deployment connection
  with such a value is refused: "Values that begin with `$` are not accepted
  for MCP connections on this deployment."
- **Addresses are public.** A connection's address, and the token address of
  its OAuth setup, must be a public HTTP(S) address, whether it is written as
  numbers or as a name. Saving another one is refused: "MCP connections on
  this deployment must use a public HTTP(S) address." The rule also holds
  each time a connection is used, whatever is stored: the address is checked
  again at every request and the request goes to the address that was
  checked, a redirect to another origin is not followed (one that stays on
  the connection's own origin still is), and the proxy and
  certificate-authority settings of the Gateway's environment are not read.

The checks at saving apply to a connection that a request creates, changes or
switches on. Switching a connection off and deleting it are always allowed,
and a connection that a request leaves exactly as stored is not checked, so
one earlier entry never blocks saving the others. A request that can carry
several connections (adding, installing a capability, the whole-file route)
begins its refusal with the connection it refused: `MCP server '<name>': `.

A person's own connection saved by someone who is not an administrator
already followed both rules and is unchanged.

**Allowing a service of your own.** `HARTMESH_PRIVATE_ENDPOINTS` in the
tenant `.env` lists private endpoints that are allowed all the same, as
exact `host:port` pairs separated by commas:

```dotenv
HARTMESH_PRIVATE_ENDPOINTS=mcp.internal.example:8443,10.0.4.7:9000
```

A host is a name or an address written as numbers (an IPv6 address in square
brackets), compared exactly and without regard to case. A name outside ASCII
is listed in its encoded form (`xn--…`). There is no wildcard
and the port is always written. A connection whose address has exactly that
host and port (the port `https` or `http` implies when the address writes
none) can be saved and is reached by ordinary name lookup; any other port on
the same host is refused. The same holds for an OAuth token address. Values
are still sent as typed and a redirect to another origin is still not
followed. A listed `https` endpoint needs a certificate from a publicly
trusted authority: certificate-authority settings of the Gateway's
environment are not read for listed endpoints either. The list
applies to deployment connections and to an administrator's own; a personal
connection of someone who is not an administrator cannot use a private
address at all. An entry that is not of this form is ignored, with the log
line `Ignoring entry <n> of DEER_FLOW_PRIVATE_ENDPOINTS: expected host:port`;
it allows nothing and never stops a start. The list is read at Gateway start
(§ "Applying a `.env` re-render").

**Upgrading a tenant that already has connections.** Nothing stored is
changed. A stored connection keeps working unless it relies on what the rules
exclude:

| A stored connection that | After the upgrade |
| --- | --- |
| has a value beginning with `$` | That text is sent as it is, which the service will most likely refuse. Edit the connection and type the value. |
| has an address, or an OAuth token address, that is not public | It no longer connects and shows no tools. List its `host:port` in `HARTMESH_PRIVATE_ENDPOINTS` before the upgrade to keep it. |
| is reached only through a proxy, or trusted only through a certificate authority, named in the Gateway's environment | It no longer connects. |
| starts a program and takes a value of its environment from a `$` name | The program is started with that text. |

Such a connection stays in the list, switched on and without tools, like any
connection that fails. Read `${HARTMESH_DATA_DIR}/home/extensions_config.json`
before upgrading to see which ones a tenant has.

Rolling back to a release without the rule restores the earlier behaviour for
every stored connection; the two lines are ignored by an older Gateway.

## Connections by sign-in

Before upgrading an installation with saved connections, switches, or client setups,
place a pack that contains those services in `operator/product/` under
`HARTMESH_DATA_DIR` (`/srv/hartmesh/operator/product` inside the Gateway).
Check it with `cn pack --candidate /srv/hartmesh/operator/product` on a Gateway
that supports packs. Review any preserved rows the new list leaves without a service.

From **Settings → Connections**, choose **Connect** and approve access at the
service. Administrators can connect company accounts and switch services on or
off. The installation's product pack defines each service. A new service
starts switched off. Use its setup guide for a client made by hand. Other
entries register automatically or take a credential through **Enter key**.
Administrators manage company definitions under **Add by address**.

### What the installation needs

#### The key

| Key | Consumed by |
| --- | --- |
| `HARTMESH_CONNECTION_VERIFY` | Verification mode, for a test installation of the provider only: `on` or absent. **Never set it at a customer.** With `on`, the catalogue entries whose `verified` is null are loaded and offered like the others, and `cn enable` switches them on, so that a person can run provider verification through them (§ “A pack that changes the list”). Absent, an unverified entry is not loaded, not offered, and refused by `cn enable`. Any other value refuses to render: ``render_config: refusing to render: HARTMESH_CONNECTION_VERIFY must be `on` or absent``. |

A change takes `hm up -d --wait gateway`, with the provider-keys secret in the command's environment, as every `up`. No key switches the feature itself off: every service is off until it is switched on, and `cn disable` switches one off (§ “`enable` and `disable`”). Which services are switched on, and the clients saved for them, are not keys: they are rows of the database, changed with `cn` (§ “The operator's command `cn`”) or by the customer's administrator on **Settings → Connections**.

#### The public host name, the secret and the database

The feature needs three things. The Gateway checks them once at start, in this order, and the first that fails is the reason `/api/features` and `cn status` give:

| Reason | When | What works | What is kept |
| --- | --- | --- | --- |
| `no-secret` | No `HARTMESH_PROVIDER_KEYS_SECRET`, or one shorter than 32 characters | Nothing works: no sign-in, no key, no check, no connection in any run. Disconnect deletes the connection, and nothing is cancelled at the service. The page lists only the connections already made. | Everything. A start with the secret brings them back. |
| `no-database` | The Gateway's database is neither PostgreSQL nor SQLite (never in this profile, which runs PostgreSQL) | Nothing; there are no tables to read. | Nothing is stored. |
| `no-public-host` | `HARTMESH_PUBLIC_HOST` is not a public host name | Connections already made keep working in runs, with renewal. Keys can be entered and checked; Check and Disconnect work; switches can be changed, but setups cannot be saved (the form and `cn set-client` refuse with `sign-in-unavailable`). Nobody can connect or reconnect by sign-in. | Everything. |

Connections added by address are not affected by any of the three.

1. **A public host name.** `HARTMESH_PUBLIC_HOST` gives the return address. A public host name contains at least one dot and at least one letter; an address written as numbers is not one, and with a port the proxy does not start at all. Use a public domain accepted by the service. The return address must reach this tenant's nginx through the front-door proxies by HTTPS from the person's browser; the outside service itself never calls it. Without such a name the reason is `no-public-host`; connections already made keep working, because renewing access does not use the return address.
2. **The provider-keys secret.** Access tokens, renewal tokens, client secrets and typed keys are stored encrypted under a key derived from `HARTMESH_PROVIDER_KEYS_SECRET`, as bot tokens are (§ "The secret that protects bot tokens"). Without it the reason is `no-secret`, as the table says.
3. **A database.** The connections are kept in the Gateway's database. This profile always runs PostgreSQL, so `no-database` means the rendered configuration was changed by hand; compare the bundle with the release.

**Changing the host name** changes the return address, which only a sign-in uses. Then every connection already made keeps working, and an automatic registration is made again at the next sign-in; a service set up by hand shows "address changed" until its setup is saved again. For a service set up by hand, give the new address to the client at the service, in the same place as at setup, and save the setup again with the same client ID, by the administrator's form with the secret left empty or by `cn set-client <client_key> --client-id <id> </dev/null`; until then `cn services` shows `"setup": "address-changed"`.

**A registration the service no longer knows.** When a service answers `invalid_client` to a sign-in or a renewal, the product marks the client refused. An automatic registration is then made again by the next sign-in to that service. A client made by hand shows `"setup": "refused"`, and its service is being set up until the client is made again at the service and saved. Either way each connection made under the refused client needs reconnecting with `client-replaced` when its next renewal is refused. The product learns of a refusal only from a sign-in or a renewal: a sign-in that the service stops at its own page, before anybody comes back, tells it nothing.

#### Reading the start-up lines

```bash
hm logs --no-log-prefix gateway | grep 'render_config: wrote'
hm logs --no-log-prefix gateway | grep 'connections: '
cn status
```

The renderer's summary carries, after the Telegram fragment and before the sign-in part, one of these, the first that applies. The renderer sees only `.env` and the command's environment, so it counts nothing and does not see the database.

| Fragment | Meaning |
| --- | --- |
| `connections=on, nothing can be connected (HARTMESH_PROVIDER_KEYS_SECRET not set)` | No secret in the Gateway's environment: no sign-in, no key, and existing connections cannot be used. |
| `connections=on, nothing can be connected (HARTMESH_PROVIDER_KEYS_SECRET is shorter than 32 characters)` | The secret cannot be used; the same. |
| `connections=on, no sign-in (HARTMESH_PUBLIC_HOST is not a public host name)` | No return address. |
| `connections=on` | Sign-in is offered. |

The Gateway writes one line of its own at each start, after the prefix `<date> <time> - app.connections - INFO - `, once the database is reachable. `reason` is what `/api/features` carries under `connection_sign_in.reason`, which `cn status` repeats. In a count the noun is singular when the count is 1.

| The line | `reason` | Meaning | What to do |
| --- | --- | --- | --- |
| `connections: on, return address https://acme.example.com/api/connections/callback; 4 services on, 1 being set up; 23 connections, 2 need reconnecting` | none | Sign-in works. `being set up`: switched on and waiting for a client made by hand. | Nothing, or `cn status` for the ones that need reconnecting. |
| `connections: on, no sign-in (HARTMESH_PUBLIC_HOST is not a public host name); 23 connections` | `no-public-host` | Nobody can connect or reconnect. | Give the tenant a host name (§ “The public host name, the secret and the database”). |
| `connections: not started, nothing can be connected (HARTMESH_PROVIDER_KEYS_SECRET is not set); 23 connections kept` | `no-secret` | No sign-in, no key, and no existing connection is used. | Start with the secret. |
| `connections: not started, nothing can be connected (HARTMESH_PROVIDER_KEYS_SECRET is shorter than 32 characters); 23 connections kept` | `no-secret` | The same. | Start with a valid secret. |
| `connections: not started (the database is neither PostgreSQL nor SQLite)` | `no-database` | Nothing of the feature. | A profile fault: compare the bundle with the release. |

When more than one cause holds, the reason is the first of `no-secret`, `no-database` and `no-public-host`. With `no-database` the line carries no count, because the connections cannot be read. When entries of the installation's pack have `verified: null`, each start also writes `connections: not offered until tested: <id>, <id>`, one line with the ids in catalogue order (§ “A pack that changes the list”). With `HARTMESH_CONNECTION_VERIFY=on` that line is replaced by `connections: VERIFICATION MODE (HARTMESH_CONNECTION_VERIFY=on): UNVERIFIED ENTRIES ARE OFFERED: <id>, <id>; this installation must not serve a customer`, written at every start while the key is set. Seeing it on a customer's tenant is a fault: remove the key and `hm up -d --wait gateway`. A start with a secret under which some stored values do not open adds `; 3 connections and 1 client unreadable under this secret` to the first line (§ “Losing the secret”).

**What people read.** On **Settings → Connections**, a person who is not an administrator reads, for every reason, that connecting services is not available and to ask an administrator. With `no-secret` the page lists only the connections already made, each with **Disconnect** alone; with `no-database` it lists none; with `no-public-host` the page stays whole with **Connect** and **Reconnect** disabled. An administrator reads what the reason means, "Ask {provider} to fix this." and "Reference for support: " with the reason.

### The operator's command `cn`

Use the `cn` shell function defined with `hm` and `tb` earlier in this guide.

`cn` runs inside the Gateway container with the Gateway's own authority, never as root, and needs no Docker socket. It reads `home/config.yaml`, the installation's pack and the database, and contacts no outside service. It is the operator's equivalent of the administrator's **Services** part of the page. It follows `tb` (§ "Telegram bots", "Output and exit codes") exactly: one JSON document on stdout per invocation, on one line, `json.dumps(document, sort_keys=True)`; fields `command`, `returncode` (0 or 1, equal to the exit status), `note`, and `error` with a refusal, whose note is `refused; nothing was changed`; a malformed command line or an unforeseen failure is a refusal in the same form, never a traceback; every verb is idempotent.

It never prints a token, a client secret, a typed key or a connected account's name; a person is named by their account id.

Every verb can return these refusals:

- `the configuration /srv/hartmesh/home/config.yaml cannot be loaded: <text>`
- `the database cannot be reached: <text>`
- `the database has no connection tables; start the Gateway to initialize them`

A verb takes effect at once, with no restart: switching a service off stops every connection to it at once, and a saved client is used by the next sign-in.

#### `status`

```bash
cn status
```

It reads the rendered configuration, the environment's secrets and every connection, and tries to open each stored value without printing it. It changes nothing and exits 0 whenever it can answer.

| Field | Type | Meaning |
| --- | --- | --- |
| `sign_in` | string | `ready` or `unavailable`, as `/api/features` reports it. |
| `reason` | string or null | With `unavailable`: `no-secret`, `no-database` or `no-public-host`. |
| `return_address` | string or null | The address to give a service; null without a public host name. |
| `secret` | string | `set`, `absent` or `invalid`. |
| `services` | object | `on`, `off`, `being_set_up`, `unreadable`, `refused`: counts of catalogue services; `unreadable` and `refused` count those whose `setup` is `unreadable` or `refused` (§ “`services`”). |
| `connections` | object | `company`, `personal`: counts. |
| `by_state` | object | `connected`, `needs_reconnect`, `switched_off`, `no_longer_offered`: counts. `app_unavailable` and `private_not_allowed` are there when they count something (§ “The provider's apps”). |
| `sign_in_service` | object | What is set for the provider's apps, and one line for each app (§ “The provider's apps”). Absent where neither the pack nor the settings have anything of it. |
| `values` | object | `current`, `previous`, `unreadable`: stored tokens, client secrets and typed keys by the secret they open under; all null when `secret` is not `set`. |
| `attention` | array of objects | Every connection that is not connected; at most 200, oldest change first. |
| `attention[].connection` | string | The connection's id. |
| `attention[].service_id` | string | The service. |
| `attention[].scope` | string | `company` or `personal`. |
| `attention[].owner` | string or null | The account id of a personal connection's owner. |
| `attention[].state` | string | `connected` or `needs-reconnect`, as stored. |
| `attention[].state_reason` | string or null | Why: `token-refused` (the service refused the access after one renewal and one retry), `renewal-refused`, `key-refused`, `client-replaced` (the service's registration or setup was replaced, so the connection was made under a client that no longer exists here, or the service answered a renewal with `invalid_client`, § “The public host name, the secret and the database”), or, computed and not stored, `secret-unreadable` (the values do not open under the secret), `app-unavailable` or `private-not-allowed` (§ “The provider's apps”). |
| `attention[].state_since`, `last_ok_at`, `last_error_at` | string or null | ISO 8601. |
| `attention[].service_state` | string | `on`, `off` or `no-longer-offered`. |

Example:

```json
{"attention": [{"connection": "6a1f3c9e2b7d4e6f8a1c3d5e7f9b0a2c", "last_error_at": "2026-12-03T08:12:40+00:00", "last_ok_at": "2026-12-02T17:55:01+00:00", "owner": "1f9b6a2c-4d3e-4f5a-8b7c-9d0e1f2a3b4c", "scope": "personal", "service_id": "sample-mail", "service_state": "on", "state": "needs-reconnect", "state_reason": "renewal-refused", "state_since": "2026-12-03T08:12:40+00:00"}], "by_state": {"connected": 22, "needs_reconnect": 1, "no_longer_offered": 0, "switched_off": 0}, "command": "status", "connections": {"company": 3, "personal": 20}, "note": "connections on: 23 connections, 1 needs reconnecting; sign-in ready", "reason": null, "return_address": "https://acme.example.com/api/connections/callback", "returncode": 0, "secret": "set", "services": {"being_set_up": 0, "off": 5, "on": 4, "refused": 0, "unreadable": 0}, "sign_in": "ready", "values": {"current": 47, "previous": 0, "unreadable": 0}}
```

#### `services`

```bash
cn services
```

Every service of the installation's pack, and every service no longer in it that still has connections. It changes nothing.

| Field | Type | Meaning |
| --- | --- | --- |
| `services` | array of objects | One per service, sorted by `service_id`. |
| `services[].service_id`, `name` | string | From the catalogue. |
| `services[].in_catalogue` | boolean | False for a service the current pack omits (§ “A pack that changes the list”). |
| `services[].status` | string | `on`, `off`, `being-set-up`, `no-longer-offered`, or `unverified`: an entry of the pack whose `verified` is null, so it has not passed provider verification and is neither loaded nor offered (§ “A pack that changes the list”). |
| `services[].kinds` | object | `personal` and `company`: `sign-in`, `key` or null. |
| `services[].client_key` | string | Services with the same key share one client. |
| `services[].client` | string | `registered` (automatic) or `provided` (made by hand). |
| `services[].enabled` | boolean | The switch. |
| `services[].enabled_by`, `enabled_at` | string or null | Who switched it last (an account id, or `host:operator` for `cn`) and when. |
| `services[].setup` | string | The service view's `setup.state`, or null for a service without sign-in: `ready` (a client made by hand is saved for the current return address, or people sign in with the provider's app), `needed` (none is), `registers` (automatic, not yet made), `registered` (automatic, made; a refused one is made again by the next sign-in), `address-changed` (made by hand, and its stored `redirect_uri` is not the current return address), `unreadable` (made by hand, and its secret does not open under the provider-keys secret), `refused` (made by hand, and the service answered `invalid_client` to it: make it again, § “The public host name, the secret and the database”). |
| `services[].set_by`, `set_at` | string or null | Who saved the client and when: an account id, `host:operator`, or `system:registration` for a client registered automatically. |
| `services[].connections` | object | `company` (0 or 1), `personal`, `needs_reconnect`: counts. |
| `services[].name_taken_by` | string or null | The company connection added by address whose name blocks `enable` (§ “`enable` and `disable`”). |

#### `enable` and `disable`

```bash
cn enable sample-mail
cn disable sample-mail
```

`enable` switches a service on for the installation and records the operator as who did it. A service that needs a client made by hand can be switched on before it has one: it then shows to the administrator as being set up, and to nobody else. `disable` switches it off: every connection to it stops being used at once and is kept; `enable` brings them back. Both work under every reason of § “The public host name, the secret and the database” except `no-database`, so an installation can be prepared before its secret or host name is in place.

| Field | Type | Meaning |
| --- | --- | --- |
| `service_id` | string | The service. |
| `verdict` | string | `enabled`, `already_enabled`, `disabled` or `already_disabled`. |
| `setup` | string | As in `services`. |
| `connections` | integer | Connections to the service, which this change made usable or unusable. |

Refusals, beside the common ones:

- `no service has the id <value> in the installation's pack`
- `name-taken: the company connection "<name>" added by address uses the name of this service; remove it or add it again under another name in Settings > Connections > Add by address, then run enable again` (`enable` only)
- `no-longer-offered: <id> is not in the installation's pack; its connections are kept until the service returns or they are disconnected` (`enable` only)
- `unverified: <id> has not been verified and is not offered` (`enable` only, and not in verification mode, § “The key”)
- `sign-in-unavailable: no-database`

#### `set-client`

```bash
read -rs SECRET && printf '%s' "$SECRET" | cn set-client sample-suite --client-id example-client; unset SECRET
cn set-client sample-suite --client-id example-client </dev/null
```

It saves the client ID, and the client secret when one is given, of a client made by hand, for every service with that `client_key`. The secret is read from standard input, with one trailing line break removed, so that it never stands in a command line or the shell's history. Empty standard input keeps the stored secret, and only when `--client-id` equals the stored client ID: the second form confirms, after the public host name changed, that the new return address was entered at the service. A new client ID needs its secret. Every save writes the client ID and the current return address, so the setup becomes `ready`, and `address-changed` and `refused` clear. It is the same as the administrator's setup form. After a client is replaced with another client ID, each connection made under the old one needs reconnecting, with `client-replaced`, when its access next renews.

| Field | Type | Meaning |
| --- | --- | --- |
| `client_key` | string | The key. |
| `services` | array of strings | The services that use it. |
| `client_id` | string | As saved. A client ID is not a secret. |
| `verdict` | string | `set`, `replaced` or `unchanged` (the same ID, secret and return address were saved already). |
| `connections` | integer | With `replaced` and another ID: connections made under the earlier client, which need reconnecting when their access next renews. |

Refusals, beside the common ones:

- `no client key <value> in the installation's pack`
- `<value> registers itself automatically; it has no client to set`
- `setup-needed: standard input is empty and <value> has no stored secret that can be read for this client ID; give the secret on standard input` (another client ID than the stored one, or no stored secret that opens)
- `the client ID and the client secret must each be one line of printable characters`
- `sign-in-unavailable: <reason>`, under every reason of § “The public host name, the secret and the database”: `no-secret`, `no-database`, and `no-public-host`, because a setup is saved with the current return address

#### `clear-client`

```bash
cn clear-client sample-suite
```

It deletes the saved client of a `client_key`. Use it after a service deleted a client or registration and no sign-in or renewal has shown it yet (§ “The public host name, the secret and the database”), or to retire a client made by hand. Afterwards, for a client made by hand, the setup is `needed`: its services are being set up again and nobody can connect them until `set-client` or the administrator's form saves a client. Where the provider's app is offered, people sign in with that instead. For an automatic registration, the next person who connects makes a new one. Either way, each connection made under a cleared client made by hand needs reconnecting with `client-replaced` when its access next renews; connections of an automatic registration keep renewing with their own client ID.

| Field | Type | Meaning |
| --- | --- | --- |
| `client_key` | string | The key. |
| `services` | array of strings | The services that use it. |
| `verdict` | string | `cleared` or `already_clear`. |
| `connections` | integer | Connections made under a cleared client made by hand, which need reconnecting with `client-replaced` when their access next renews. |

Refusals, beside the common ones: `no client key <value> in the installation's pack`; `sign-in-unavailable: <reason>` under `no-secret` and `no-database`.

`status` and `services` change nothing and answer under every reason.

### The product pack

The Gateway reads the Connections catalogue at startup from
`operator/product/` under `HARTMESH_DATA_DIR`. The Compose template points
`product_pack.path` at `/srv/hartmesh/operator/product` inside the container.
Copy [the example pack](examples/product/) as a starting point. It uses
fictional services on `example.com`.

| File | Contents |
| --- | --- |
| `pack.json` | Format 2, optional revision label and optional `sign_in_service` |
| `access/teams.json` | Optional [team permissions](#team-permissions) awaiting a separate operator decision |
| `connections/connections.json` | Ordered categories in the format 1 index |
| `connections/services/<id>.json` | One service's connection settings, optional display information and optional `omitted` rule |
| `connections/clients/<key>.json` | Optional vendor label, setup guide, disconnect notes, `blocked` rule, `approvals_address` and `shared` for a client registration |
| `connections/pictures/<name>.png` or `.jpg` | Optional picture used by a service |
| `roles/roles.json` | Optional jobs a new synth may begin with (§ "Roles and the provider's name") |
| `themes/themes.json` | Optional ordered categories and default theme |
| `themes/<id>/theme.json` | English and Chinese names, drawing settings, dark palette and optional light palette |
| `themes/<id>/*.svg` and `*.woff2` | Background artwork and typefaces referenced by that theme |

**Upgrade and rollback.** Save the old pack. Move its three catalogue
directories under `connections/` and put the categories in
`connections/connections.json`. Set the label to format 2. Replace the pack
and application in the same maintenance window. Restore both to roll back.
The previous version reports this layout as unreadable, and this version
ignores legacy directories. During a mismatch the list is empty, existing
entries are unavailable and the saved setup stays on disk. Restart with
the matching files to recover it. Other pack areas load independently.

Omit `connections/` entirely to provide no services. A malformed label
leaves the revision blank. The catalogue hash excludes the label.
An unreadable index causes `cn pack` to report attention even on a fresh
installation. The offline check skips service comparison when the older
pack still uses top-level service folders. Review the transition manually.
On subsequent upgrades use `--notes <file>` to acknowledge each removed
service ID or change of host, client key, token endpoint, credential field
name, header or prefix. Check the shared model list too. A list rejected
at startup also fails the offline check.

The pack holds connection definitions. Store client IDs and secrets through
the existing Connections setup or `cn set-client`. Use stable service IDs,
client keys and key-field names when editing the catalogue.

#### The provider's apps

A provider may have one app of its own at a vendor, and a sign-in service that
keeps the app's secret. A company then sets nothing up: an administrator
switches the service on, and people sign in. Four things must be there. While
one is missing, everybody but the operator sees what they saw before, and the
company can still make a client by hand.

- `sign_in_service` in `pack.json`: `{"address": "https://sign-in.example.test"}`,
  an HTTPS address with a lower-case host name and no path.
- `shared` in a client file, for a client set up by hand: `verified` (the test
  day, or null), and optionally `trouble` (help for administrators, `en` and `zh`) and
  `work_account_claim` (present in a work account's `id_token` only; every
  service of the client must then ask for `openid`). One bad value is one
  problem line, and only the provider's app is left out.
- `HARTMESH_SIGN_IN_SERVICE_ID` and `HARTMESH_SIGN_IN_SERVICE_SECRET`, which the
  sign-in service gave this installation for its return address.
- The test day in `verified`. Without one the app is offered in verification
  mode only. Test it as in § “A pack that changes the list”.

The pack may also hold a Slack app of the provider's own: see "The provider's
Slack app" below.

Earlier releases report the additions to the pack as unknown fields and ignore
them.

Where any of these is there, the start log, and `sign_in_service.lines` in
`cn status` and `cn pack`, say which are set, `missing` or `unreadable`:

```
sign-in service: address https://sign-in.example.test, ID set, secret missing
sample-works: the provider's app (tested 2026-12-01) is not offered: secret missing
chat app slack: the provider's app (tested 2026-12-01) is not offered: secret missing
```

An app that is offered has a line such as `sample-works: the provider's app is
offered (tested 2026-12-01); new sign-ins use it`, and with the word the sign-in
service last gave. The ID and the secret themselves are never printed. The
renderer's summary adds `sign-in service ID set, secret missing` when one of
them is set.

**A company with an app of its own** keeps it until an administrator presses
**Switch** in **Change setup**. Nobody is disconnected: each connection goes on
with the app it was made with, until its person signs in again. **Remove the old
app** ends the connections that still use it within about an hour. After
`cn clear-client` they go on until their access next has to be renewed, which
can take longer: if the old app's secret has leaked, withdraw it at the vendor
too. **Use your own app instead** goes the other way, as does
`cn set-client`.

**The word of the sign-in service.** The Gateway asks for it at the start, every
five minutes and before a sign-in. Without an answer the last word holds for the
connections there are, and nobody can sign in anew.

| Word | What it means here |
| --- | --- |
| `open` | People sign in. |
| `stopped` | Nobody signs in anew. Connections go on and renew. |
| `ended` | No connection of this app is used. All are kept, and work again without a sign-in once the word is `open`. An app the service does not name counts as ended. |

**Private accounts.** With `work_account_claim`, only accounts whose `id_token`
has the claim can connect. An administrator allows others under **Details**.

**Changing the pack.** A new `address` needs a new sign-in from everybody who is
connected with the provider's app: nothing made at the old address is sent to the
new one. An app, its day or a setting that goes missing keeps the connections and
leaves them unused until it is back.

#### The provider's Slack app

With an app of the provider's own at Slack, an administrator adds the product
to the company's Slack with one button and handles no keys. A company's own
Slack app stays possible where its day in `verified` is set, and stays as it
is where a company has one. The app is offered when all of this is there:

- `sign_in_service`, `HARTMESH_SIGN_IN_SERVICE_ID` and
  `HARTMESH_SIGN_IN_SERVICE_SECRET`, the same three as for the services above.
  The sign-in service must know the app `slack` and hold Slack's line for it:
  no Slack address or key is set at this installation.
- `HARTMESH_PROVIDER_KEYS_SECRET` and a public `HARTMESH_PUBLIC_HOST`, as for
  every sign-in. The key that encrypts channel credentials must be readable.
- `shared` on Slack's entry in `channels/channels.json`:
  `{"verified": "2026-12-01"}`, or `{"verified": null}` until tested. Without a
  day it is offered with `HARTMESH_CHANNEL_VERIFY=on` only, marked "Not tested
  yet".
- `settings.oauth_config.scopes.bot` in `channels/slack.json`: the permissions
  it asks for. They must be those the sign-in service allows.

People come back from Slack to this installation's own address, as from a
service. Restart the Gateway after a change. It must be able to reach the
sign-in service on port 443, also with a WebSocket, which stays open. Slack
itself needs no way in.

The operator reads these lines in the same three places:

| `chat app slack: …` | Meaning |
| --- | --- |
| `the provider's app (tested 2026-12-01) is not offered: secret missing` | What to set, each by its name. `no usable list of permissions`: correct `channels/slack.json`. |
| `the provider's app is not offered until tested` | `verified` has no day, and this is no verification installation. |
| `the provider's app is offered (tested 2026-12-01)` | Administrators see the button. |
| `the pack has the provider's app, left out for a fault that cn pack names` | `shared` has a bad value. |
| `the pack does not have the provider's app any more` | The company uses it, or it still has to leave a sandbox. |

After it may follow: `the sign-in service last said open at …`; `the company
uses it in sandbox T1`, with `but it was removed in Slack`; `still to be taken
out of 1 sandbox (T1)`, which the Gateway repeats by itself for 30 days; and
`the sign-in service was asked and has not confirmed it for T1`.

**What an administrator sees** under **Settings → Channels → Apps for the
company**:

- Without Slack: **Set up**, then **Add to Slack**. Slack asks, and its
  **Allow** is all there is. **Use your own Slack app instead** is below, where
  that is offered.
- With an app of the company's own: "There is a simpler way" above its keys.
  Until Slack has said yes, the old app answers. Its keys are kept, so
  **Switch back** under **Details** works until **Remove its keys**.
- With the provider's app: **Details**, with **Disconnect Slack**, which takes
  the app out of the company's Slack first and changes nothing if that fails.
- An app that was removed in Slack, a line that is down for a minute and a word
  of `ended` are told on the row. Others only read that Slack does not work at
  the moment.

One installation uses one Slack sandbox, and a sandbox belongs to one
installation.

**Turning it off again.** To let nobody new in, have the sign-in service say
`stopped`: a company that has the app goes on. `ended` silences the app
everywhere and keeps every account. To take it out of one installation, let the
administrator press **Disconnect Slack** or **Switch back** first, and then
remove `shared` and restart. Without that step the app counts as ended there: the
row says so, the accounts are kept, and everything works again once `shared` is
back.

#### What a synth may do with a service

A service entry may sort its tools with `actions`. Whoever switches the service
on for a synth then chooses between two amounts. An administrator chooses the
same for the company's connection, and that holds for everything that uses it:
chats, custom agents, chat apps, tasks and synths. A synth gets the smaller of
the two. A person's own connection is limited only in a synth, not in their chats.

```json
"actions": {
  "critical": ["water_beds"],
  "ordinary": ["count_leaves"],
  "sorted": "2026-12-02"
}
```

- All three are needed, and no tool may be in both lists; otherwise the service
  is not offered. `sorted` is the day somebody last compared the lists with the
  vendor's tools. A tool in neither list counts as critical.
- A new switch starts with the smaller amount, which holds the critical tools
  back. So does a new connection of the company. Whoever connects may pick the
  other one while connecting. What was connected or switched on before `actions`
  was added keeps everything until somebody chooses less.
- `display.choices` may word the two amounts: `without` and `with`, each with a
  `name` (40 characters) and a `text` (160), and an optional `note` (300). Each
  is `{en, zh}` and may use `{service}` and `{product}`. Without them, or with
  one mistake in them, general words are shown.
- A service without `actions` works as before and shows no choice.
- An earlier release leaves a service with `actions` out of the catalogue: add
  the field only after the upgrade.
- Do not take `actions` away again to undo a limit. Whatever has the smaller
  amount then gets nothing of the service, and nobody can choose any more. Put
  `actions` back and it works as before. The only other ways out give
  **everything, critical tools included**: switching the service off and on for
  the synth, and for the company's connection disconnecting and connecting it
  again, after which each synth has to be switched on again.

#### What a service leaves out and blocks

Three optional fields let the pack say what a company's service does with an
answer. The example pack shows each with fictional values.

- **`omitted`** (service entry) points at the list in an answer that counts
  held-back items: `field` is the dot-path of the list, `reason` and `count`
  the dot-paths inside each item. `reasons` maps up to 32 reason codes
  (capital letters, digits and `_`) to a sentence; `other` covers every other
  code. A sentence is `{en, zh}`, or `{one: {en, zh}, other: {en, zh}}` when
  one item reads differently, and may use `{n}` and `{vendor}`. The optional
  `admin` sentence, with `{vendor}` only, replaces the closing request to ask
  an administrator when an administrator reads it. People see one line per
  reason under the answer; the assistant reads those sentences in English.
- **`blocked`** (client entry) recognises a refusal by the company's own
  administrator: `match.text_starts` lists 1 to 4 texts of 8 to 200 characters
  that start an error result, and `match.codes` lists JSON-RPC error codes. At
  least one is needed. `admin` is the sentence an administrator reads, with
  `{vendor}` only. The conversation then shows "Blocked at {vendor}".
- **`approvals_address`** (client entry) is the host and optional path,
  without `https://`, of the vendor page that lists actions a person set to be
  allowed every time. With it, a person's own connection window, the disconnect
  confirmation and the company connect dialog mention that page.

A mistake in one of these fields drops that field with a diagnostic and keeps
the service. A release older than the one that reads `omitted` leaves a
service with the field out of the catalogue: add it only after the upgrade.
An older release keeps the client, and drops its `blocked` and
`approvals_address` fields with a warning in the Gateway log at start.

The Gateway runs as user 1000. Give that user read access to every file and
search and read access to each directory. Before upgrading, use the backend
image pinned by the **incoming** bundle to inspect the replacement offline.
Set `IMAGE` to the complete image reference under `gateway.image` in its
`compose.yaml`. From the operator directory, run the following command with
the old pack in `product` and the candidate in `product.next`. Omit the
`--previous` option and its argument for a first installation.

```sh
docker run --rm --network none --user 1000:1000 \
  --mount "type=bind,src=$PWD,dst=/operator,readonly" \
  --workdir /app/backend --entrypoint /app/backend/.venv/bin/python \
  "$IMAGE" -B -m app.connections.pack_report /operator/product.next \
  --previous /operator/product --tenant /operator/tenant --name-today "HartMesh"
```

Use the current sign-in name in place of HartMesh. Do not mount your settings
file. A different name requires a second check with `--new-name` after you
confirm the change. A missing current name or an unusable identity directory
also fails the check. Check `cn pack --candidate /srv/hartmesh/operator/product.next`
for the installed comparison and resolve any unexpected `attention` result.

To give all installations the same product name, add `identity/identity.json`
as in [the example](examples/product/identity/identity.json). See
[identity settings](../../docs/RUNTIME_PRODUCT_IDENTITY.md) for picture limits.
Older versions ignore the directory. Upgrade with the old settings in place.
Without a payload, keep `HARTMESH_PRODUCT_NAME` aligned with the installed name
for fallback. Restart the Gateway after a change and reload any open pages.

Once the new pack supplies a provider, move `provider.json` out of the tenant
directory to private operator storage. The tenant directory is visible to
sandbox processes. Keep the file in place if the pack omits the provider.
Before restoring an older pack or release, put the file back and check the
previous settings together. The old validation rules return when the identity
directory is absent.

This needs neither the Gateway nor its database. Read the output even on a
successful exit. A bad theme does not fail the command. Each removed theme
line identifies a choice that will disappear.

The separate theme summary reports `none` when no theme folder exists and
`unreadable` when the index cannot be used. Either leaves the built-in
appearance available. A ready index prints the format, revision, digest,
theme and category counts, omissions, font count, default and problem count.
The digest covers the index and accepted files. A default needs both light
and dark palettes. Keep theme IDs stable across revisions.

Check the file and field on each diagnostic. A rejected theme does not affect
its neighbours or services. A warning can also indicate an ignored setting,
a simpler drawing, unused files or an unrecognized top-level folder. After
200 theme diagnostics the report counts the rest. In `cn pack`, the
`themes.not_offered` counts show up to 20 unavailable choices without
identifying people. A candidate also lists lost options and how many people
chose each. An unreadable index, omitted themes, an unavailable default or
newly lost choices call for attention. Previously retired choices alone do
not change the verdict.

1. Place the replacement under `operator/product.next/`.
2. Run `cn pack --candidate /srv/hartmesh/operator/product.next`. Review the
   diagnostics and any stored connections, switches or clients that the new
   catalogue would leave without a service. The check is read-only.
3. From the operator directory, rename the existing pack by its old revision
   (for example, `product.fixture-1`). Stop if that destination exists and
   choose a unique suffix before proceeding. Move `product.next` to `product`.
4. Run `hm restart gateway` and check the startup log for the new revision
   and digest. Keep the revision directory until the new catalogue is verified.

The configuration renderer's `--check` output shows the file diagnostics.
`cn pack` also checks the database. `cn status` and `cn services` include the
revision and digest read by the command. If those differ from the Gateway
startup log, restart the Gateway to pick up the current files.

With no pack, the Gateway reports `none` and offers no listed services. An
unreadable pack also offers no services. **Add by address** remains available. A readable pack can leave out a service with invalid
connection settings, or omit an invalid text or picture while keeping the
service. Other services continue to work. Saved connections to a missing
service stay in the database and work again when the entry returns. To roll
back the files, move the new directory aside, restore the saved revision as `product` and restart the Gateway.

### Team permissions

The database holds the rules for team records across this installation.
Fresh databases use format 3 at revision 1. Upgrading through `0107_teams`
uses the original format 1 defaults. Existing databases keep their active
rules and revision. Updating, removing or restoring the pack and restarting the Gateway
leave the active rules alone. This workflow gives nobody access to a chat,
file or tool. No administrator role or team appointment authorizes it.

**Prepare the proposal.** Review [action meanings](../../backend/docs/TEAM_POLICY.md).
The [format 3 table](../../backend/packages/harness/deerflow/access/team_policy.json)
lets both roles reply to questions and take on tasks by default.
Review each role's `answer` and `accept_work` independently. Check
who can gain those powers by joining or changing roles. Even with both off,
new members may see earlier questions and work within their read permissions.
Carry forward any custom settings you still need.

Format 3 adds `change_note` and `remove_note`. Each requires independent
`member` and `manager` values. Both start enabled only for managers.
These permissions cover ordinary notes kept by a team's main or specialist
bot and require separate read access. They do not enable live team memory.
Consider new members and role changes across every team. A change can
replace everything in a note, including what readers outside the team see.
Withholding deletion cannot guarantee retention. Storage limits also matter.
Under the planned pinning rules managers could still pin a note, then
change or remove the rule.

**Upgrade all workers first.** Drain workers that cannot read the proposed
format before applying it. This includes earlier workers that understand
only formats 1 and 2. Those formats grant neither note action. Upgrades
need a complete format 3 proposal and explicit approval to grant either.
Keep a matching snapshot of the installation before the upgrade.

Format 1 remains valid. Applying it withdraws both response permissions for
everyone and preserves existing answers and tasks. For example,
a workshop that wants either role to rename a crew can propose this file
at `operator/product.next/access/teams.json`.

```json
{
  "version": 1,
  "actions": {
    "create": {"member": false, "manager": true},
    "rename": {"member": true, "manager": true},
    "add": {"member": false, "manager": true},
    "remove": {"member": false, "manager": true},
    "promote": {"member": false, "manager": true},
    "promote_self": {"member": false},
    "demote": {"member": false, "manager": true},
    "move": {"member": false, "manager": true},
    "receive": {"member": false, "manager": true}
  }
}
```

Use UTF-8 JSON with no links in the path or hard links to the file. The
16 KiB limit leaves room to indent the 17, 21 or 25 true/false settings. Include
each field exactly once and no other data. The offline `pack_report` command
above checks the file even when another area has a problem. Omitting
`access/` needs no action. An empty directory or invalid file gives a
diagnostic and exit 1. Unexpected entries are reported and ignored. Record
the accepted format and SHA-256 separately from the database backup. This
digest covers the complete table with sorted keys and no optional spaces.
Keep the intended rules and approval history in trusted operator storage.

**Check the installation.** Install the pack under `operator/product` as
above. Use a private terminal on the deployment host. The operator needs
access to the backend configuration, the pack and the existing database.
On PostgreSQL this includes connection, schema usage and read access to
`team_policy`. Applying also requires update permission and the account
transaction's advisory lock. On SQLite allow access to the database and
its journal files, including directory write access for updates. Keep
credentials in the deployment environment. Never pass them as arguments.

```sh
hm() { docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env "$@"; }
team_rules() {
  hm exec --user 1000:1000 --workdir /app/backend gateway \
    /app/backend/.venv/bin/python -B -m app.team_policy "$@"
}
team_rules
```

For a backend installed directly, use the Gateway's environment, including
`DEER_FLOW_CONFIG_PATH`, and its working directory. For example, in
`backend/` run `.venv/bin/python -B -m app.team_policy`. Both commands
show the rules without making changes. Neither creates a database, migrates it or
reinstalls the initial rules.

Compare `target` with the intended host, volume and database. The command
uses its own environment and the current configuration file. The running
Gateway can still have earlier settings. Check what it started with,
including `config.effective.yaml` if it uses provider keys from the product.
Resolve any discrepancy before approving. For file coordinates, compute
SHA-256 over each absolute path inside the container without a newline,
for example `printf %s /srv/hartmesh/operator/product | sha256sum` and
`printf %s /srv/hartmesh/home/config.yaml | sha256sum`. On SQLite also
check the resolved file and its device and inode with
`stat -Lc '%d %i' /path/to/deerflow.db`. On PostgreSQL compare the database,
server address and port, table schema and object number in an independent
session with the same search path. Compare `host_sha256` and `configured_port`
with the endpoint the driver selected, including any query or environment
settings. In this profile use `printf %s postgres | sha256sum` and port 5432.
For a local socket such as `/run/postgresql/.s.PGSQL.5433`, check
`printf %s /run/postgresql | sha256sum` and 5433 even when the server
reports no network address or port. Unusual database or schema names
appear as SHA-256 values.

```sql
SELECT current_database(), inet_server_addr(), inet_server_port(), n.nspname, c.oid
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.oid = to_regclass('team_policy');
```

**Decide.** Check the active revision and both tables and digests.
`differs` compares the rules, independently of any revision label in
`pack.json`. A missing or invalid proposal leaves the active table visible
and gives no comparison. Check the location and readability if invalid.
Review gains and losses as pairs of action and role. In the example the
only gain over the defaults is `["rename", "member"]`. Applying this
format 1 example to a fresh database also withdraws both response grants
from both roles and both note grants from managers. Compare the possible
effects under `before` and `after`, including role changes, transfers,
readmission and the last manager's duties. Warnings describe what people
could do. They leave the decision to you.

```sh
team_rules --apply
team_rules
```

Read the full review again. **Press Enter with no code to cancel** or
type the newly displayed code and press Enter to approve. A private
terminal is required for both input and output. It cannot establish who
controls it. In a direct install use the same Python command with
`--apply`, then without it. Cancellation, an invalid proposal or a stale
review gives exit 1. A successful check or an already active proposal
gives exit 0. Matching rules use no new revision.

The command reopens the installed path after confirmation and checks the
reviewed rules against the active row under the same lock as team edits.
If either changed, start over. The last validated file supplies this
update. The pack may already differ by the time the result appears. Check
the reported revision and digest and inspect again, especially after an
interruption or lost response. To reverse a change, install an earlier
valid table and approve it the same way. The revision increases again and
completed team edits stand.

**Before restarting older workers**, use the current command to approve
and verify a format they understand. For a return to
[format 2](../../backend/packages/harness/deerflow/access/team_policy_v2.json),
review all eleven actions again. Both format 2 and format 1 revoke all direct
note changes and removals. Replacing the pack alone cannot do this.
Check schema compatibility separately. Downgrade past `0107_teams` is blocked by team
records or a changed policy, even after returning to the initial grants.
Downgrade past `0114_team_responses` requires empty response, task, work
permission and response claim tables. It preserves valid format 1 rules.
Only an unused installation with the exact format 2 or 3 defaults at revision 1
and no teams, stays, activity periods, questions or claims can return directly
to the original format 1 defaults during downgrade. Otherwise review and
apply format 1 before attempting rollback.
If the target cannot preserve the current data, keep the new software and
fix forward. Returning to that older release requires the matching
pre-upgrade snapshot. Preserve later work separately and reconcile it
before resuming service. Never delete history to force a downgrade.

#### Recover team permissions

A backup can contain valid rules that still
allow a revoked action. A crash can also lose a recent acknowledgement
with [asynchronous commits](#durability). Neither a valid proposal nor a
successful inspection can detect that loss on its own. Stop or isolate
every writer first.

For Compose, use the `hm` function above with the matching bundle and
restored configuration. Choose the starting point that applies.

- After `hm down`, complete the [disk restore and preflight](#backup-and-restore).
  Verify the existing PostgreSQL data directory and rendered
  `home/config.yaml` on the mounted disk. Start only the restored database
  with `hm up -d --no-deps --wait postgres`. Leave the Gateway and all
  other application services down.
- If the stack still exists with PostgreSQL running, stop the Gateway
  with `hm stop -t 120 gateway` and keep it stopped.

In either case, run only the operator command in a separate container.

```sh
recovery_rules() {
  hm run --rm --no-deps --user 1000:1000 --workdir /app/backend \
    --entrypoint /app/backend/.venv/bin/python gateway -B -m app.team_policy "$@"
}
recovery_rules
```

Check the grants, revision and digest against the independent
record. Missing, damaged or unsupported active data blocks policy changes
and dependent team edits. Restore trusted compatible database data and
inspect again. Never fill a missing row from the pack. When valid older
rules need a correction, install the intended proposal, then run
`recovery_rules --apply` and `recovery_rules`. For SQLite use the direct
commands above with the isolated database and its matching journal.
Verify the resulting rules and record the new revision before resuming
writes. After `hm down`, recreate the stack with `hm up -d --wait`, with
`HARTMESH_PROVIDER_KEYS_SECRET` in the environment where required. If only
the Gateway was stopped, use `hm start gateway`. For a direct installation
use its normal service manager.

### Setting a customer up

#### Switching on the services

Before the customer's people start, switch on the services the customer uses, and only those. The customer's administrator changes the list later on **Settings → Connections → Services**.

```bash
cn status          # "sign_in": "ready" and the return address
cn services        # the catalogue, with what each needs
cn enable sample-notes
cn enable sample-calendar
cn enable sample-mail
```

`cn services` lists installation entries and their setup state. Verification mode is required to enable an undated entry. Depending on its definition, a service uses automatic registration, a client made by hand, or a company key.

#### Setting up a client made by hand

The example pack's Sample Mail and Sample Calendar share `sample-suite`. Make
one client at that service using the setup guide that **Change setup** shows.
Give it the return address from `cn status`, including the exact host and path.
Save its ID and secret using the form or `cn set-client sample-suite`. Switch
the two services on separately. If the return address changes, update it at
the service and save the same ID without entering the secret again.

### The first start after the upgrade

The upgrade adds the tables of migration `0060_connection_sign_in`, which follows `0059_synths`. Every service starts switched off and no client is saved, so nobody sees a service until the operator or an administrator switches one on. Nothing changes for connections added by address: their definitions, their tokens, their switches (whether each connection is on or off) and the synths they are switched on for stay as they are, and they keep working.

Four things do change at once:

- People who are not administrators can no longer add or change a connection by address. The ones they saved keep working; no screen lists them, as before the upgrade. Tell the customer's administrator before the upgrade.
- `POST /api/capabilities/installations` with `scope: "user"` becomes administrator-only for the same reason. No screen of the product calls it; a customer's own script that did gets a 403.
- **Settings → Tools** is gone; its list is under **Settings → Connections → Add by address**, for administrators.
- A company connection added by address whose name is a service's id (for example `sample-mail`) or `my_` followed by it (`my_sample-mail`) blocks switching that service on (`name-taken`). `cn services` names it under `name_taken_by`. The administrator removes it, or adds it again under another name, and the owner of each synth that had it switched on switches it on again.

Rolling back to the earlier release is a restore of the snapshot taken before the upgrade, as for every release that adds tables; connections made after the upgrade are lost with it.


### A pack that changes the list

Check a replacement with `cn pack --candidate`, place it as described under
**The product pack**, and restart the Gateway.

- **Changed entry.** Changed scopes take effect when the account reconnects. If an address moves to a different host, arrange new credentials for that host and reconnect. A setup made by hand also needs replacing.
- **Removed entry.** Stored connections, switches, and client setups stay. Affected connections read **Not available** and are unused until an entry with the same ID returns. Review the retained counts in the startup log and `cn pack`.
- **New entry.** It starts switched off.
- **Entry awaiting its test.** An entry with `verified: null` is absent from the list people see. The startup log names it, `cn services` calls it `unverified`, and `cn enable` refuses it outside verification mode.

To [review tool instructions](../../backend/docs/REVIEW_COMMAND.md) separately,
use the interactive form of `cn review <service_id> personal` or
`cn review <service_id> company` on the provider test installation.
Use a private terminal with `hm exec` and omit the usual `-T`.
The command needs your own test session and verification mode.
It lists tools without calling them and saves the selected reviews in a
separate candidate file. Follow the same pack checks and restart process.

Verify each entry using authorized service accounts on a dedicated test
installation before setting its verification date. Record authenticated
service results separately from local fixture results.

1. On the test installation, set `HARTMESH_CONNECTION_VERIFY=on` in `.env` and `hm up -d --wait gateway`. The start line reads `connections: VERIFICATION MODE …`.
2. `cn enable <service_id>`, which works for an unverified entry only in this mode. If the client is made by hand, follow its setup guide. To test the provider's app instead, leave `verified` in `shared` null and save no client; after step 3 write its day there.
3. For an entry offered by sign-in, do the following checks on **Settings → Connections**, for each kind of connection the entry offers: a person's with **Connect** under **Add a connection**, the company's with **Connect** on the service's row under **Company connections**. The buttons **Check** and **Disconnect** are in a window: a person's opens from the service's row, the company's from **Details** on it:
   1. sign in to the service through the entry;
   2. press **Check** and read the names of every tool the service lists in the answer of `POST /api/connections/<service_id>/check`, which carries them as `tool_names` in this mode only, for example in the browser's developer tools; keep them for step 6. Then call one of its tools from an ordinary chat;
   3. let the access expire (wait out its lifetime, or set `access_expires_at` of the row in the past);
   4. call a tool again and see in `cn status` that the access was renewed and the connection stays connected;
   5. make the service refuse the access: at the service, remove the product from the apps the account has allowed. Call a tool; if the call still succeeds, let the access expire as in step 3.3 and call again. See the row show **Needs reconnecting**, press **Reconnect**, sign in again, and call a tool;
   6. **Disconnect**, and see that the service no longer lists the product's access where it offers cancellation.
4. For an entry offered only with a typed key, do the steps of a key under **Company connections**:
   1. **Enter key**: type a key made at the service and press **Save and check**;
   2. press **Details** on the row, then **Check**, and read `tool_names` as in step 3.2, and call one of its tools from an ordinary chat;
   3. withdraw the key at the service, call a tool, and see the row show **Needs reconnecting**. If the row stays connected, because the service answers the withdrawn key with a refusal that changes no state (a 403), press **Details**, then **Disconnect**, then **Enter key** on the row, type a new key made at the service, press **Save and check**, call a tool, and go on with step 4.5;
   4. press **Reconnect**, type a new key made at the service, press **Save and check**, and call a tool;
   5. press **Details**, then **Disconnect**.
5. Test both disconnect orders for two services that share one client, using the same service account. Connect and call a read-only tool on each. Disconnect Sample Mail and renew Sample Calendar. Connect Sample Mail again, disconnect Sample Calendar, and renew Sample Mail. Confirm each surviving call succeeds and its connection stays connected. If the service cancels both grants together, set both entries' `revocation_endpoint` to null and repeat; remove their shared access at the service only after both checks.
6. Correct the candidate pack's tested values and tool lists, install it on the test installation and restart the Gateway. Repeat the affected checks.
7. Write the verification day in the entry's `verified`, check the candidate pack and restart with the updated files.
8. Remove `HARTMESH_CONNECTION_VERIFY` from `.env` and run `hm up -d --wait gateway`. Confirm the verification line is gone.

### Offering chat apps

Add `channels/channels.json` to the installed directory. See
[the example](examples/product/channels/channels.json). Use a format number
of 1 and an ordered `apps` array. Each entry has a unique `id` from
`slack`, `discord`, `feishu`, `dingtalk`, `wecom`, `wechat` or `qq`.
A calendar date in `verified` (YYYY-MM-DD) makes the app available.
Omit the date or use null until someone tests the integration. An optional
`picture` names a PNG or JPEG in that directory under the same limits as
a service picture. Telegram accepts a picture entry too. Its date has no
effect and its own switch still applies. Slack's entry may also give a
`shared` app of the provider (§ "The provider's Slack app").

#### An app's guide

`channels/<id>.json` beside `channels.json` may say how one app is set up and
opened. Without it the app has the plain form, and nothing links to the bot.
An older release ignores the file.

```json
{
  "format": 1,
  "intro": { "en": "…", "zh": "…" },
  "steps": [
    {
      "title": { "en": "…", "zh": "…" },
      "text": { "en": "…", "zh": "…" },
      "link": { "label": { "en": "…", "zh": "…" }, "url": "https://chat.example.com/new?settings={settings}" },
      "do": [{ "en": "…", "zh": "…" }],
      "note": { "en": "…", "zh": "…" },
      "paste": { "label": { "en": "…", "zh": "…" }, "text": { "en": "…", "zh": "…" } }
    },
    { "title": { "en": "…", "zh": "…" }, "do": [{ "en": "…", "zh": "…" }], "key": "bot_token" }
  ],
  "settings": { "name": "{product}" },
  "keys": { "bot_token": { "begins": "abc-", "again": { "en": "…", "zh": "…" } } },
  "refusals": { "bot-token-refused": { "en": "…", "zh": "…" } },
  "open": "https://chat.example.com/go?app={app_id}&team={team}&bot={bot_user}",
  "find": { "en": "…", "zh": "…" },
  "channel": { "title": { "en": "…", "zh": "…" }, "text": { "en": "…", "zh": "…" } }
}
```

- Only `format` (1) and `steps` (one to twelve) are needed. Beside its
  `title`, a step needs `text`, a `link` or `do` (one to eight texts). The
  page puts `text` first, then the link, `do`, `note`, `paste` and the input
  for `key`.
- A key name is a field of that app's form: `bot_token` and `app_token` for
  Slack, `bot_token` for Discord and WeChat, `app_id` and `app_secret` for
  Feishu, `app_id` and `client_secret` for QQ, `client_id` and `client_secret`
  for DingTalk, `bot_id` and `bot_secret` for WeCom. `begins` is how that key
  starts.
- `refusals` may name `bot-token-refused`, `app-token-refused`,
  `app-token-scope`, `no-connection` and `link-disabled`. For Slack, saving
  keys answers with the first four, and an administrator's row says
  `link-disabled` while Socket Mode is switched off. Keys that do not start as
  `begins` says are refused before anything is sent to the service.
- Every text has `en` and `zh`, on one line, with `**bold**` as the only mark.
  `{product}`, `{app}`, `{provider}` and `{bot}` are filled in; before the
  service has named the bot, `{bot}` is the product's name.
- A step link's `{settings}` becomes `settings` as JSON, encoded, with its
  texts filled. Only such a step may have `paste`, which offers the same JSON
  to copy.
  A link takes `{settings}` once. `settings` nests at most 20 deep, has finite
  numbers and no placeholder in a name. A link that could pass 8000 characters
  with the longest names is left out, and the copy stays.
- Links are `https`. `open` may also use `slack:` for Slack. Its `{team}`,
  `{bot_user}` and `{app_id}` are what the running app learned from the
  service; while one it needs is unknown, there is no link.
- `intro`, the steps, `keys`, `refusals` and `channel` go to administrators;
  `open` and `find` also to people who connect an account.

A wrong field is left out; where the guide cannot do without it, such as a
step's title, the whole file is not used. The app is offered either way. The
start log and `pack_report` name what was left out, and each app's line ends
`with a guide` or `no guide`. They also name a file whose app `channels.json`
leaves out; it has no effect.

Restart the Gateway after changing files. Without the directory, existing
channel switches work as usual. With it, the list determines which shared
apps can run even if a switch disagrees. A broken file makes those apps
unavailable. Compare the start log and `pack_report` with `cn pack`.
Before switching, check `cn pack --candidate <directory>` for apps with
accounts or keys that would become unavailable. The database keeps the
bindings and encrypted keys until disconnected. Preserve the credentials
key across upgrades. Restoring the entry restores access.

To qualify an app in a test workspace, follow these steps.

1. Set `HARTMESH_CHANNEL_VERIFY=on` and recreate the Gateway. This also works
   on a customer installation and exposes **all** listed undated apps there.
   Service verification has a separate switch. Check the startup list.
2. Try invalid credentials and confirm the bot stays offline. Supply working
   credentials and confirm the connection.
3. From a phone, redeem separate codes in direct messages using both
   `connect` and `/connect`. Send a normal message privately and in a channel.
4. Confirm a second, unlinked account cannot use the bot. Unlink the first
   account, verify refusal and link it again.
5. Interrupt network access, check the displayed state during loss and
   recovery, then restart the Gateway and confirm it reconnects.
6. Disable the bot for all users. After the checks succeed, record the date
   in the file. Remove the flag and recreate the Gateway. Any apps still
   lacking a date stop running, including ones already configured.

### Backup, restore and the secret

#### Backup and restore

Connections, switches, clients and their encrypted values are rows of the same database, so the snapshot of the data disk covers them (§ "Storage and agents", "Backup and restore"). The provider-keys secret is not on the data disk and must be supplied to the restored stack. After the restore, read the lines of § “Reading the start-up lines” and `cn status`.

| What changed after the snapshot | After the restore |
| --- | --- |
| A service renewed a connection's access and replaced its renewal token | The database holds the old renewal token. Services that replace it on each renewal refuse the old one at the next renewal: the connection needs reconnecting, and its owner, or an administrator for the company's, presses **Reconnect**. |
| A connection was made | It is gone. The person connects again. |
| A connection was disconnected | It is back, and its access was cancelled at the service where the service offers that: it needs reconnecting. The person disconnects it again. |
| A service was switched on or off, a client saved or cleared | As it was at the snapshot. Run `cn services` and repeat the changes. |

Tell the customer's administrator that some people may have to reconnect.

#### Rotating the secret

Keep the previous secret in place until `cn status` reports both `values.previous` and `values.unreadable` as zero.

Stored tokens, client secrets and typed keys are rewrapped with provider keys and bot tokens, at the same start (§ "Provider keys in the product", "Rotating the secret"). Start with the new value in `HARTMESH_PROVIDER_KEYS_SECRET` and the old one in `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS`; drop the previous value only when `cn status` prints `"values": {"current": <n>, "previous": 0, "unreadable": 0}`. A start without the previous value leaves the values unreadable: connections wait with `secret-unreadable`, and sign-in to a service whose client made by hand does not open is refused with `setup-needed`. A start again with both opens them, and nothing has to be signed in again. Rotating the secret replaces nothing at the services.

#### Losing the secret

A start under another secret opens no stored value. Nothing is deleted from the connections: each shows as needing reconnecting and gives no tools, and `cn status` counts the values under `values.unreadable`. A start with the right secret, or with it as the previous value, brings every one back without anybody signing in. If the old secret is lost:

1. Clients made by hand show `"setup": "unreadable"`. Make a new secret for each client made by hand and save it with `cn set-client` or the setup form. Automatic registrations hold no secret and need nothing.
2. The customer's administrator enters again each company key again, and reconnects each company connection.
3. Each administrator reconnects his own connections; the mark on **Connections** tells him. A person who is not an administrator sees each of their connections with "Ask an administrator", no **Reconnect** and no mark: tell the customer's administrator to ask each person to press **Disconnect** and then **Connect** for each such connection.

#### A person who leaves

A person's own connections follow their account. While `accounts disable` keeps it turned off, none of them is used. `accounts release-seat` deletes them in its transaction and then asks each service that offers it to cancel the access, best effort. Its document gains two counts beside `synths` and `conversations`: `connections.deleted` (personal connections deleted) and `connections.cancelled` (cancellations the services accepted). A difference between them means that some services keep a record of the access; the person, or the company, can remove the product there. A company connection the person made stays, and its page row still names who connected it.

### When a connection does not work

Start with the lines of § “Reading the start-up lines” and `cn status`, then find the case.

| What the customer says or `cn` shows | Why | What to do |
| --- | --- | --- |
| The page says connecting is not available | `reason` is `no-secret`, `no-database` or `no-public-host`; under `no-secret` people can only disconnect what they have, and under `no-public-host` only signing in stops | The table of § “The public host name, the secret and the database”. |
| A service is missing from a person's page | It is switched off, or its client made by hand is missing or not usable (`"setup"` is `needed`, `unreadable`, `refused` or `address-changed`) | Run `cn services` to see the setup state. Follow [Switching on the services](#switching-on-the-services) or [Losing the secret](#losing-the-secret) as appropriate. |
| A connection shows "Needs reconnecting" | `state_reason` says why: the service refused its access after a renewal and a retry, refused to renew it, a key was refused, the service's client was replaced or refused (`client-replaced`: a new client ID with `set-client`, `clear-client` of a client made by hand, or the service answered `invalid_client`, § “The public host name, the secret and the database”), or its values do not open under the secret (§ “Losing the secret”) | Its owner presses **Reconnect**; for the company's, an administrator. For `secret-unreadable`, only an administrator is offered **Reconnect**; everybody else is told to ask an administrator, because the repair is a start with the right secret (§ “Losing the secret”). For a personal connection whose service is being set up, whatever its reason, a person who is not an administrator is also told to ask an administrator and offered no **Reconnect**: the administrator saves the service's setup again, and the person then presses **Reconnect**. A refusal of one action for lack of permission does not change the state. |
| "Switched off by an administrator" | The service is off | `cn enable`, if the customer wants it back. |
| "Not available right now" | The provider's app is `stopped` or `ended`, or the pack or a setting no longer has it | Read `sign_in_service.lines` in `cn status`. Nobody has to sign in again afterwards. |
| "Private accounts are not allowed" | The account has no `work_account_claim` | The person connects a work account, or an administrator allows private ones under **Details**. |
| Signing in "does not work right now" | The sign-in service does not answer, or does not accept this installation's ID and secret | Look for `sign-in service` in the Gateway's log. Connections are kept and renew once it answers. |
| After sign-in the page says the person declined, the service refused, the sign-in took longer than 15 minutes, the service could not be reached, or the service is not set up | The stored sign-in outcome identifies the cause. An administrator also sees the service's own message. | Read the service's message. Not set up: § “Setting a customer up”. Could not be reached: check that the tenant reaches the service by HTTPS. |
| A connection shows `service-moved` | The service now uses a different host | For a setup made by hand, save credentials for the new host. Reconnect the account or enter a new key. |
| The service refused the return address before coming back | The client at the service has a different address | Copy the exact address from `cn status` to the client. |
| Registration or a client made by hand is refused | The service rejected its registration or replied `invalid_client` | Read the service's message and check the pack against its documentation. Save replacement client credentials if needed. Use `cn clear-client` to let the next sign-in register again. |
| Sign-in to one service is refused with `setup-needed`, and the administrator reads that the provider must restore a setting | Cause `secret-unreadable`: the stored client made by hand does not open under the provider-keys secret this start has; `cn services` shows its `setup` as `unreadable` | Start with the right secret, or with it as `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS`; everything comes back without signing in. If it is lost, make a new client secret at the service and save it with `cn set-client` or the setup form (§ “Losing the secret”). |
| A service is in the catalogue but never offered, and `cn enable` refuses it | `cn services` shows `unverified`: the entry's `verified` is null, it has not passed provider verification | Nothing at the tenant; it is offered after the operator installs a pack with a verified entry (§ “A pack that changes the list”). |
| `cn set-client` or the setup form is refused with `sign-in-unavailable` under `no-public-host` | A setup is saved with the return address, and there is none | Give the tenant a public host name first (§ “The public host name, the secret and the database”). |

### Large jobs in conversations

Set `HARTMESH_BATCHES=on` in the tenant environment and recreate the Gateway to enable personal batches and large jobs in conversations with synths. An absent setting means `off`. Other values fail configuration rendering. The renderer owns `subagent_batches.enabled`. The shared template sets limits for agent jobs separately from the existing personal worker.

In Ultra mode a large job starts after the requesting reply ends. The conversation stays busy until the job ends. One job occupies a workspace execution slot. It has up to 50 checks, 15 minutes of work, and one hour to start. If the checks reach their deadline, Batches shows how many missed it and marks the affected checks. The final reply uses the available results. The requester can stop the job from Batches or with Stop in the conversation. The synth's owner can stop a running turn through the conversation's Stop control, and the requester sees that the owner stopped it. Personal background batches retain their existing limits and tools. Both kinds can consume additional model tokens. Telegram, synths' tasks and schedules do not start agent jobs.

The checks use the synth's Home and permitted web tools. People in the conversation can ask about files in that Home. The final reply can use the company connections the owner switched on for the synth, including sending information to an external service while the requester is away. Check results, including text from the web, reach that reply. Setting `HARTMESH_AGENT_CONNECTIONS=off` removes those connection tools.

Before switching off or downgrading, pause new submissions and list outstanding jobs. Run these commands in the bundle directory with the current Gateway still running:

```sh
docker compose exec -T gateway python -m app.subagent_batches.operator list
docker compose exec -T gateway python -m app.subagent_batches.operator list --after CURSOR
docker compose exec -T gateway python -m app.subagent_batches.operator cancel BATCH_ID
```

Follow each non-null `next_after`, including on an empty page. Cancel each selected job and repeat the list to catch concurrent admissions. Cancel revokes future work and preserves finished results. Exit status 2 reports a live follow-up or started checks whose stop could not be confirmed. A sent external action can already have taken effect. Recheck before changing the deployment.

Restore the previous bundle and images together. On the next startup with large jobs unavailable the Gateway cancels recognized outstanding agent work; a database error or startup time limit can defer cancellation to a later start. Ordinary personal batches retain their state. The earlier Gateway offers the batch panel for reading and export. When unfinished checks lose their run, one replacement is possible within an hour of the lost lease. An interrupted final reply leaves the finished checks available. The person can request a new summary.

### Agent connection grants

In bundles that include `HARTMESH_AGENT_CONNECTIONS`, the published default is `on`.
Set it to `off` in the deployment `.env` and [apply the re-render](#applying-a-env-re-render) to stop both company and personal connection calls by synths. Company grants stay in `extensions_config.json`. Personal grants stay in the database. Set it back to `on` to resume eligible grants. Personal chats continue to use their configured connections with either setting.

On the synth's **Settings** tab, each person can enable their own service connections individually. Every switch starts off. Only a reply to that person's message can use their enabled accounts. People in a shared conversation can see the information returned. It can also enter the synth's shared memory. Losing access to the synth, disabling the person's account, deleting the synth or disconnecting the service removes the affected personal grants. Changing the synth's owner preserves them.

Start the upgrade from `v2.2.0+hartmesh.66`, which includes the endpoint restrictions
introduced in `.61` and the personal-chat tool-list fix in `.65`. For a downgrade,
follow the [rollback procedure](#rolling-back) and use the preceding `.66` bundle.
It ignores the grants. On upgrade, grants apply again to the same installations;
a connection deleted and added again through the older UI needs a fresh grant.
An older embedded client replacing a definition without its installation metadata
can also retire its grants. A trusted restore of the raw configuration can restore
credentials, installation identities and their grants together. Review restored
grants before enabling agent connection calls.

### Custom model addresses

The same line governs the address of a custom OpenAI-compatible model, which
an administrator adds through the managed-model API (`PUT
/api/managed-models`; this profile's web app has no form for it). Its address
must be a public HTTP(S) address or a pair listed in
`HARTMESH_PRIVATE_ENDPOINTS`, which is reached by ordinary name lookup:

- Saving a model switched on, testing, discovering and importing refuse
  another address: "Custom model endpoints on this deployment must use a
  public HTTP(S) address." A model can still be saved switched off.
- Every request to such a model is checked again and goes to the address that
  was checked. No redirect is followed, and the proxy and
  certificate-authority settings of the Gateway's environment, `OPENAI_PROXY`
  included, are not used, so a listed `https` endpoint needs a certificate
  from a publicly trusted authority.
- Each request opens a connection of its own, so a custom model pays a name
  lookup, a TCP connection and, over `https`, a TLS handshake on every
  request.

The models this profile renders from `config.yaml` and `providers/`, an
operator's own models file (§ "Operator-managed models") and the models of
the fixed provider list are not affected, whatever their address, unless a
profile sets `endpoint_policy: public` (see `backend/docs/CONFIGURATION.md`).
One thing is the same for every model: one that cannot be built shows "This
model could not be built", and the Gateway log line `Model '<name>' could not
be built (<error type>)` says what failed; for a validation error it also
names the fields, `(<error type>: <fields>)`.

**Upgrading a tenant that already has custom models.** Nothing stored is
changed: a custom model saved earlier at a private address stays in the list
with its address and key. Every chat that uses it fails as when a model
cannot be reached, and if it is the tenant's only or default model nobody in
that company can chat, until an administrator gives it a public address or
its `host:port` is listed for that tenant. An administrator can still open
the list, edit such a model or switch it off; saving it switched on at the
same address is refused. A custom model reached only through a proxy, a
certificate authority of the Gateway's environment or a redirect fails the
same way. Before upgrading, read each tenant's models as an administrator
(`GET /api/managed-models`) and write the `host:port` of every private
address you mean to keep into that tenant's `HARTMESH_PRIVATE_ENDPOINTS`.

## Durability

Deliberately relaxed, because the guest's disks sit on a replicated tier that
acknowledges every write it has journaled and the recovery point the product
quotes is one hour: PostgreSQL runs `synchronous_commit=off` with
`wal_writer_delay=200ms` (a crash can lose recent acknowledged writes,
including [team permission changes](#team-permissions)) and Redis uses `appendfsync
everysec`. This keeps the tenant's fsync rate near one per second, and the
storage tier's write budget is the density ceiling, so do not "fix" it upward.

## Deployment profile

The Gateway migrates the database itself at start; no migration job is
needed. Every store is PostgreSQL, and run events are kept in the database
(`run_events.backend: db`) so they survive a Gateway restart.

The Gateway runs exactly one worker. `DEER_FLOW_INTERNAL_AUTH_TOKEN` is
generated per process when unset, so a single worker is what keeps it coherent
without a second configuration key. The login lockout no longer depends on
that: its counters are in Redis (§ "Login lockout").

## Search catalogue

`cn models` reports the available sources and current choice under
`web_search`. It reads stored state without sending a query. A refused or
exhausted installation key or an unavailable built-in search adds to
`failing` and causes exit status 1. A company key in trouble is reported
without changing the exit status on its own. So is a search key an upgrade
could not move, with why.

In `cn pack`, the `searches` section lists the test date, limit detection
and picture availability for each entry. A rejected file produces a diagnostic
and sets the pack verdict to `attention`. Inspect a proposed directory with
`cn pack --candidate /srv/hartmesh/operator/product.next` before restarting.

The bundled descriptions in `backend/packages/harness/deerflow/config/searches/`
follow the same order as the YAML fragments in `providers/tools/`. The catalogue
reader accepts additional descriptions in `models/search/` inside a pack.
It validates them locally. A description adds a search administrators can
choose. It does not change how the deployment renderer reads YAML.

Use one JSON object per file, with the ID as its filename stem. For a file
named `delta.json`, its `id` is `delta` and its optional `picture` is
`delta.png` in the same directory. Supply a PNG of at most 1 MiB with each
dimension between 64 and 4096 pixels. Keep the JSON within 64 KiB.

* Set `format` to 1 and supply a display `name`. Reserve `builtin` for the
  keyless service. Use `verified: null` until a test justifies an ISO date.
  `HARTMESH_MODEL_VERIFY=on` includes undated entries for testing.
* Use `key.settings` for environment variable names and `key.starts_with`
  for optional prefix suggestions. Use `key.found` with `en` and `zh` for
  instructions, and `key.page` for an HTTPS link. Keep credentials out of JSON.
* `check.address` uses HTTPS. Match `check.key_in` to the installed adapter:
  `bearer`, `x-api-key`, or `x-subscription-token`. This describes the
  service and does not change the tool's own destination.
* Start `tools` with the native `web_search` implementation. Copy its
  `name`, `use` and supported options from the bundled description. Extra
  tools must belong to that adapter. Each tool name can appear once.
  Leave out `group` and `api_key`. The renderer supplies them.
* Use an empty object for `signs` until failure conditions are known.
  The lists `limit_reached` and `key_refused` support a numeric HTTP
  `status`, a JSON field path `where` with accepted values `is`, and
  message fragments in `message_has`. A bare HTTP error has no implicit
  meaning for the search key.

An invalid file has no effect on its neighbours or on a bundled entry
with the same ID. The reader identifies the file and failure location.

## Model provider catalogue

Run `cn pack` to inspect provider names, test dates, artwork and whether a
spending limit can be identified. Try a replacement directory first with
`cn pack --candidate /srv/hartmesh/operator/product.next`. Restart the Gateway
to load edits. This catalogue supplies metadata only. It does not modify
saved calls, the active model list or retries.

Start with [Harbor](examples/product/models/providers/harbor.json) and
[Orchard](examples/product/models/providers/orchard.json). Under
`models/providers` put one JSON file per provider. Use a lower-case ID as
the filename stem and the same ID inside. A valid description overrides its
bundled counterpart. Invalid files are reported separately. Omit the picture
for a letter instead, or supply a matching PNG or JPEG filename in the same
folder, up to 1 MiB and 64 to 4096 pixels per side.

* Use format 1. Give a display name and a verification day in YYYY-MM-DD
  form, or null for an untested provider. Set `passes_on` for a relay.
* Choose a supported chat adapter in `use`. Give the HTTPS API root, the
  adapter's address argument (`base_url`, `api_base` or null for SDK routing)
  and key argument, which is `api_key` for every supported adapter (Google's
  adapter ignores `gemini_api_key` and would read the process environment
  instead). The bundled Gemini row sends `GEMINI_API_KEY`, even where
  `GOOGLE_API_KEY` is also set; earlier releases sent `GOOGLE_API_KEY` then.
  In `key.settings` list environment variable names only.
  Never put credentials here. Prefix hints, bilingual help and an optional
  HTTPS account link assist administrators.
* For listing, give a relative path beginning with a single slash, a header
  mode (`bearer`, `x-api-key` or `x-goog-api-key`) and a selector like
  `data[].id`. Keep adapter options in `entry` at provider or model level.
  These options cover capabilities, reasoning, output format, token limits,
  sampling and Gemini tool IDs. A model can refer to a direct equivalent in a
  different catalogue record using `same_as` and a provider ID followed by
  a colon and the remote model ID. An absent destination drops that mapping
  with a diagnostic. Chaining mappings invalidates the file.
* Upgrade HartMesh before installing descriptions with these options. Older
  readers reject the whole file. Use `cn pack --candidate` to check a staged
  directory and `cn pack` to inspect the installed catalogue. Invalid models
  exclude their provider file. A bundled version, when available, remains active.
* Set `leaves_out: [temperature, top_p]` on a list row or inside a JSON entry
  (using JSON syntax there) to omit those controls even when supplied by an
  agent or client. The list also accepts `top_k` and `top_logprobs`. A relay
  uses its own exclusions.
* For the native Gemini adapter, `tool_call_ids: true` preserves the identifiers
  on tool requests and replies. Omit this option for other adapters.
  The `reasoning.effort.path` for provider settings can be `thinking_level`
  with Gemini or `effort` with Claude. Use levels that the adapter accepts.
  A model with optional reasoning omits this setting when thinking is off.
* A failure rule matches an HTTP status and, when supplied, an exact JSON
  field and one of its values, and a substring of the message. Supply rules
  only for observed failures. Where a description has no rule of one of
  the three kinds, the built-in one applies: 401 is a refused key and 404
  during a model call is a missing model. A rule written for a reached
  limit leaves both in place; a rule written for a refused key replaces the
  401 rule only. Nothing general means a reached limit, and 403 alone is
  never one of the three. A missing model is always of that model with
  that key, whatever the rule's `of` says.

Only administrator sessions can read `GET /api/provider-keys/catalog` and its
picture URLs. The server keeps adapter settings and failure rules private.

### Checking a model provider

1. On a test system, add `HARTMESH_MODEL_VERIFY=on` to its `.env`
   and recreate the Gateway. Check its startup log and `cn pack` for the
   provider name on the verification line.
2. In an administrator session, check the provider label, image, account
   link and instructions. Use a disposable credential to list its models,
   choose one and save it. Confirm that a chat receives an answer using it.
3. Verify that an invalid credential is rejected and that replacing a
   credential and refreshing its models both work. Check failure rules
   against actual responses without recording keys or private message text.
4. Remove the flag and recreate the Gateway. Confirm the saved credential
   still works and the undated entry is absent from the choices for new
   keys. Remove the test credential and revoke it at its issuer.
5. After successful checks, set `verified` in the provider JSON to the
   test date, reinstall the pack and restart the Gateway. Check that the
   provider appears without the flag.

### Model artwork

To distinguish models sold through a common relay, add JSON records under
`models/makers/`. The [sample record](examples/product/models/makers/tideglass.json)
uses `format` 1, an `id` matching the filename stem, a display `name`, optional
`picture` and a nonempty `models` array. Artwork follows the provider image
rules above. Put the image next to its JSON file.

Each array item starts with a provider ID and a colon. The remaining text
matches the start of a remote identifier. For instance, `harbor:` covers
everything at Harbor and `harbor:wave` is more specific. Matching follows
`same_as` first, covers unlisted models and favors the longest prefix.
Equal matches use the alphabetically first maker ID.

For a match without artwork, use the provider image registered under the
maker ID, then the maker's initial. Unmatched models retain their provider's
image or initial. Key listings always use provider artwork. Run `cn pack`
to see each accepted record and its prefix count. An invalid record gets
a diagnostic and is skipped independently.

### Recipients of messages

Files in `models/companies/` describe the businesses behind the models: their
seat, their processing locations and their stance on training. For the format see
[Where text goes](../../backend/docs/WHERE_TEXT_GOES.md). Mistakes there show up
as gaps and don't affect the models on offer. `cn pack` lists the files with
their mistakes; `cn models` lists the recipients per model and what is still
undescribed.

Run `cn pack --candidate` on a pack before installing it. Under `marks` you find
the models it would disable on this installation, each with its number of recent
users and of custom agents. All of those would fall back to the default, unless
an administrator enables the model under AI models beforehand. Releases without the
new AI models page print the same numbers, but keep the models on until that page
is there. To exempt one in such a release, an administrator disables it and enables
it again.

## Models and tools

`config.yaml` in this directory is a template; the Gateway never reads it
directly. At every start `gateway/run.sh` renders the effective file into
`home/config.yaml` (`gateway/render_config.py`) and points
`DEER_FLOW_CONFIG_PATH` at it; a set-but-missing path fails loudly, and the
Gateway image ships no `config.yaml` that could win silently.

The catalog under `providers/` holds one fragment per provider key, derived
from `config.example.yaml`: `models/` carries the models upstream's example
lists for that key (entries needing a second key, a regional endpoint or a
local endpoint the contract cannot supply are omitted), `tools/` carries the
key-bearing `web_search` / `web_fetch` / `image_search` backends. A fragment is
included only when its variable is present and non-empty, and it writes
`api_key: $NAME` (the reference, never the value), so the Gateway still expands
the secret itself and no secret lands on disk. Fragment tools replace the
template's keyless defaults (the profile's own SearXNG for search and image
search, § "Web search"; the Gateway's own fetch, § "Web fetch") by name; when several present
keys provide the same tool, the first fragment in file order wins, which is
why the files are numbered. That is the rendered file. When a search or a page
is asked for, the one chosen under **Web search** answers, and the profile's own
tool does what it does not offer (§ "Provider keys in the product").

Every `web_search`, `image_search` and `web_fetch`, keyed or keyless, is held
to one rule by the Gateway when it assembles the tools, whichever company is
behind it. A refused key, a reached limit, a failing or silent service, or a
reply it cannot read gives the model one fixed sentence: answer from what it
already has, say that the web (or the page) could not be checked, do not retry
this turn. Nothing the company wrote reaches the model, and the Gateway logs one
line, `<tool> (<provider>) failed: <kind> <status or code>`, without the
question. A search that finds nothing is not a failure. A search may take 20
seconds, its own retries included, and a page read 60. The page read runs four
reads at once in a process, and a read's limit counts from when it has its place;
`timeout: <seconds>` on the tool entry changes the limit, from 1 to 120, and a value outside that range
stops the Gateway from starting with an error that names the entry's field.
The fragments set no `timeout`.

**The keyless search default is best effort.** Without a key, search is the
profile's own SearXNG (§ "Web search"), which asks public engines from the
tenant's own address. An engine may refuse that address for a while; HartMesh
treats a refusal as what it is, an access control, which it does not solve,
evade or route around. When every source refuses, the search fails: the model
reads one sentence telling it to answer from what it already knows and to say
that it could not check the web, rather than an empty result it would read as
"nothing exists", and the Gateway logs `web_search (SearXNG) failed:
no_answer; sources: …` with each source and its reason. **A tenant that needs
dependable web search needs a search-provider key**, in `.env` or added
under **Web search**. The chosen service then answers first, and the keyless
search takes over in the same call when it fails. Everything else in the
profile — uploaded documents, the sandbox, reports — works without one.

A tenant with **no** model key starts, logs `provider keys found: none`, and
serves a frontend that reports no model configured (unless an administrator
has since set one in the product: that line is the `.env` view, § "Provider
keys in the product"). That is the correct
failure for the profile; refusing such a tenant belongs in the operator's
onboarding verb.

### Web search

`web_search` and `image_search` without a search-provider key are the
profile's own SearXNG: the `searxng` service, one instance per tenant,
reachable only on `app`, called by the Gateway alone and only for JSON. Both
replaced DuckDuckGo on 2026-09-17. Its HTML endpoint answers a server
address with an anomaly challenge on every query (HTTP 202 and an image
puzzle) and its image endpoint refuses this address outright, so a tenant
whose model reached for either got an error where an answer should have
been; this profile does not solve, evade, or endpoint-shop around such
challenges, so both providers had to change.

`searxng/settings.yml` names exactly three engines and `keep_only` makes
them the whole registry: a query goes to Google's search element, Bing and
Yahoo, from the tenant's own address, and nowhere else. They were chosen by measurement rather than
reputation. Each candidate was isolated behind SearXNG's own parser (the
engine name stamped on every result checked, since an unregistered engine
silently falls back to the whole set) and asked six questions of the kind a
small business asks: a plain fact, a VAT rate, an accounting-software how-to,
a central-bank rate, a library API, a public grant. A question counts as
answered when results came back, and as authoritative when the institution,
the vendor's own help centre or the standards body was in the top three.
Measured 2026-09-17 from a server-class host, a few dozen queries per engine
across one afternoon:

| Engine | Answered | Authoritative in top 3 | Median | Why it is or is not here |
| --- | --- | --- | --- | --- |
| Google, search element | 18/18, then gated | 18/18 | 0.26 s | best ranking of any keyless engine; leads at weight 2 |
| Yahoo | 18/18 | 15/18 | 0.6 s | never gated; the ranking fallback, full weight |
| Bing | 18/18 | 9/18 | 0.15 s | never gated; the availability floor at half weight, see below |
| Google, results page | 17/18 | 6/18 | 0.33 s | answers a server only with the degraded no-JavaScript page |
| Yandex | 18/18 | 12/18 | 0.6 s | excluded; a tenant's questions do not leave for it |
| Qwant | 12/18 | 10/12 while answering | 0.66 s | a challenge on every query after about 24 |
| Mojeek | 6/6 | 4/6 | 1.4 s | SearXNG ships it inactive; slowest and weakest |
| Brave | 6/24 | 5/6 while answering | 0.6 s | rate-limited after about 6, still closed 30 min later |
| Startpage | 6/6 | 6/6 | 0.4 s | answers only by solving its proof-of-work challenge, which SearXNG marks inactive for that reason; excluded on principle |
| DuckDuckGo, html and lite | 0/12 | none | none | a challenge every time |

Merged as configured: 12/12 answered, 12/12 authoritative while Google
answers and 10/12 once it gates, seven results per query at 0.7 s.

Google leads and is the first to go. Its ordinary results page answers a
server only with the degraded no-JavaScript page, so SearXNG's `google cse`
engine instead calls Google's embedded-element endpoint using a publisher
engine id that ships in SearXNG's own source rather than any key of ours.
That is the engine most likely to stop working without warning, either
because the address gates (about 54 queries here, not lifted by a pause) or
because Google changes the scheme. Bing and Yahoo are what the tool keeps
answering with when it does, which is why all three are configured rather
than the best one alone.

Bing carries half weight because it is the one engine measured returning
results unrelated to the question: a tree-service directory for the
central-bank rate, a game forum for the VAT rate. It never gates and it is
the fastest, so it stays as the floor that keeps search answering, but at
half weight it cannot outrank Yahoo. With that weighting and Google gated,
the same twelve questions answer 12/12 with 10/12 authoritative in the top
three.

`image_search` reaches a separate set of engines in the same instance, and
the two groups do not mix: a web query reaches only the general engines, an
image query only the image ones. The image engines were measured the same
way on six reference-image queries, counting a query as usable when a result
in the top five carried a direct image address a generator could be handed:

| Engine | Answered | Usable address | Results | Median | Why it is or is not here |
| --- | --- | --- | --- | --- | --- |
| Google, element images | 6/6 | 6/6 | 20 | 0.34 s | leads at weight 2, as on the web side |
| Unsplash | 6/6 | 6/6 | 20 | 0.16 s | a photo library that publishes for this use |
| Openverse | 5/6 | 5/6 | 17 | 0.11 s | openly licensed images, fastest of the set |
| Wikimedia Commons | 5/6 | 5/6 | 5 | 0.38 s | fewer and smaller, but covers public-domain subjects the others miss |
| DuckDuckGo images | 0/6 | none | none | none | refused this address on every query; the endpoint being replaced |
| Flickr | 6/6 | 0/6 | 25 | 1.16 s | answers, but its results carry no direct image address |
| Pixabay | 4/6 | 0/6 | 29 | 0.18 s | parsing errors, and no usable address when it answers |
| Startpage images | 6/6 | 6/6 | 50 | 0.62 s | answers only through a challenge and ships inactive upstream |

Several image engines share an outgoing network with their general-search
namesake, so naming one in `keep_only` without the other refuses to start:
Qwant, Mojeek, Brave and Startpage images all failed that way while the set
was being chosen.

Nothing keyless is both best and reliable. Gating is by address reputation,
so a tenant may meet different thresholds, and every engine here reads a
page or endpoint meant for a browser rather than an API with terms. A search
key (`providers/tools/`: Tavily, Serper, Brave, Exa, Firecrawl, Serply,
GroundRoute, Tencent WSA, FastCRW) is the supported upgrade; once it is the
one chosen, it answers first and this tool stands behind it.

The engine set is release content, not a tenant setting: `settings.yml` is
mounted read-only from the bundle and the next upgrade restores it, and no
`.env` key changes it. An operator who wants different search buys a key.

When SearXNG is down, answers with an error, answers what is no search
reply, or takes longer than the call's limit, the model reads one sentence it
can act on (answer from what it already knows, tell the person the web was not
checked, do not retry this turn) rather than an exception. A search that comes
back empty is told apart by the engines the instance names as not having
answered on its first page, against the engines it asks for that kind of
search (its `/config`, kept for five minutes):

The built-in search shares four slots. A call that times out in the queue
logs `busy`. Check local demand before investigating the search server.
After dispatch, an unanswered call logs `no_answer`. The same deadline
covers both stages. A failed tool step tells the model to answer without
trying the search again.

| Empty result, and | The model reads | The log |
| --- | --- | --- |
| every engine answered | nothing found (`[]`) | nothing |
| some did not answer | no results, with a note that the search was incomplete | nothing |
| none of that kind answered | the unavailable sentence | `web_search (SearXNG) failed: no_answer; sources: <engine>: <reason>, …` |

The last line is the same line as an instance that is down, and it is the
operator's signal: `access denied` and `Suspended: access denied` mean the
engines refuse this address, and a search-provider key is the remedy. Results
are results whichever engines were silent. The question stays out of the log
at every level: the search is a POST, so it never appears in a request line
httpx logs at INFO or in any access log, and the failure line carries the kind
and the status, never the exception text, which would carry the URL. Four searches
per Gateway process run at once: a research fan-out that asked dozens of
questions in a minute is what gets an address gated. Results are bounded
before the model sees them: web addresses only, and a title, address and
snippet each capped, because a result page is text somebody else wrote.

`image_search` returns only results carrying a direct image
address, bounded the same way, and says so plainly when the service is down
rather than when a query simply found nothing.

The service: `searxng/searxng`, pinned by digest in `images.txt`; uid 1000; a
read-only root with `/etc/searxng` a 1 MiB tmpfs, `/tmp` a 16 MiB one and
`/var/cache/searxng` a 4 MiB one (the image declares that path a volume;
without the mount, Docker would put an anonymous volume on the root disk at
every `up`). The image's start script insists on `/etc/searxng/settings.yml`
and ignores its arguments, so `searxng/run.sh` replaces the entrypoint: it
copies the bundle's settings into that tmpfs, mints the instance secret from
`/dev/urandom` (it signs HTML cookies nothing sets, and lands nowhere: no
`.env` key, and the contract is unchanged) and execs the image's script.
256 MiB, taken from the Gateway (§ "Memory budget"); `pids_limit` 128. That
figure was 192 MiB until 2026-09-18, sized against one near-idle sample
(92 MiB resident after a turn), and the tenant class then found the cgroup at
exactly that ceiling: `memory.peak` 201,330,688 bytes, `memory.events max`
170, no OOM kill, search still answering with thirteen linked sources.
`scripts/measure-searxng.sh` replays those two turns' own 22 queries through
this container at the Gateway's concurrency of four, with the same image,
limits, mounts, read-only root, `pids_limit` and CPU count; across 90 queries
in three shapes (uncapped, capped, and with image queries mixed in) it peaks
at 145 MiB, holds an anonymous working set near 110 MiB with 9 MiB of file
cache, answers every query, and never reaches the ceiling. So the tenant's
pressure is real and unreproduced here, and the limit is set against what the
tenant was observed to need rather than against that replay: 256 MiB clears
the observed ceiling by 64 MiB and the measured peak by 111 MiB. Reclaim with
no OOM kill is the cgroup working, not a failure, but a service sitting on
its ceiling has no room for the next engine change, and the figure it had was
chosen from what another service could spare rather than from this one's
demand. SearXNG's own limiter is off (it needs a
Redis this instance does not have and guards an HTML surface nothing
reaches), as are metrics and the image proxy; `safe_search` is 1. The
healthcheck is the instance's `/healthz`, which reports the process, not
whether an engine still answers: a tenant whose engines all gate looks
healthy everywhere, and the signal is the Gateway's `web_search (SearXNG)
failed` line plus SearXNG's own per-query engine errors. Its start prints an
ownership warning for the root-owned tmpfs and a missing-`limiter.toml`
notice, both expected.

The service's start asks nothing of any outside address: it becomes healthy
with no network, and a search then reports its engines as unreachable.
SearXNG's own `tracker_url_remover` plugin is replaced for this. It downloads
the ClearURLs rule list while the worker starts, and a 403 from that address
killed the worker, which left the container restarting and `hm up -d --wait`
failing. `searxng/hartmesh_tracking.py` does its work from a short list written
in the file: `utm_*` and the usual click and campaign identifiers (`srsltid`,
`gclid`, `fbclid`, `msclkid`, `msockid` and the like). As before, it cleans
each engine's addresses before the results are merged, so one page reported by
two engines counts once. Everything else in an address is left exactly as the
engine wrote it. What is lost: the rarer and site-specific parameters that only
the ClearURLs list names now stay, and two addresses that differ only in how a
query is encoded (`%20` and `+`) are no longer rewritten to one. `settings.yml`
writes the whole `plugins` table, which replaces the image's own.

Compose does not notice a change inside a mounted file, so the service carries
a `hartmesh.searxng-config` label, the digest of the files in `searxng/`. The
first `hm up` after they change recreates the search service once, and the next
one leaves it alone.

### Web fetch

`web_fetch` without a fetch-provider key is
`deerflow.community.direct_fetch.tools:web_fetch_tool` since 2026-09-17: the
Gateway reads the page itself. It replaced the hosted reader (`r.jina.ai`),
which answers a tenant's server address with HTTP 401
`AuthenticationRequiredError` for every page unless a key is sent; on the
tenant class one research turn made three such calls and a report turn
thirteen, each to a different address, before answering from search snippets
alone. Probed from a development host on 2026-09-17, the seventeen exact
addresses those turns asked for: fourteen answer a plain `GET` with
`200 text/html`, two refuse with 403 (a reference site and a blog platform
that gate automated readers, which the profile does not solve, evade or shop
around), one timed out. The hosted reader answered none without a key.

What the fetch does, in order: the address must be `http` or `https` with a
host; every address the host resolves to must be public (the same never-allowed
set as the sandbox egress policy: private, loopback, link-local, carrier NAT,
multicast, documentation and cloud-metadata ranges); the connection is made to
the checked address with the name on `Host` and on TLS SNI, so the certificate
is still verified against the name and a resolver that answers differently the
second time gains nothing; redirects are followed by hand, each hop checked and
pinned again, eight at most; only HTML, XHTML and plain text are read, to
2 MiB; one 10 s budget (`timeout` on the tool entry, which is also the
call's limit) covers the chain, ending half a second inside that limit so a
slow site is reported as the site. No
cookies, no credentials, no retries. The page is reduced to its article and
handed to the model as Markdown, 4,096 characters at most, as before.

A refusal is typed by who refused. A page's own 401, 403, 404, 429 or 5xx is
the *origin's*: the model is told to use another source and nothing else
changes. A refusal by the fetch path itself, which the direct fetch has no
way to produce but a keyed provider fragment does (a bad key, a spent quota,
a rate-limited deployment), is the *provider's*: it holds for every address,
so the Gateway withdraws `web_fetch` from the model's tools for the rest of
that turn and tells it once to answer from search results and say that
sources could not be fetched. The next turn tries once more. This is the
typed `error_scope` on the tool result, never the wording of it.

Four pages are read at once, no more. The work now lands on the Gateway
rather than a hosted reader: up to 2 MiB buffered per fetch and an article
extraction that spawns a Node subprocess, inside the same memory, CPU and pid
budget this profile gives the Gateway. Search has carried the same bound for
the same reason; a model that issues several fetch calls in one step would
otherwise have no ceiling at all.

`web_fetch` runs from the Gateway's own address, like search: the sandbox
allowlist (§ "`SANDBOX_EGRESS=allowlist` (the default)") does not govern it, and a site that gates
that address gates it for every tenant behind it.

### Preparing the company model key store on upgrade

Before the first start of an upgraded installation, preserve any existing
`HARTMESH_PROVIDER_KEYS_SECRET`, including a value supplied separately from
the data disk. Pass that same value to the upgrade and future Compose
commands. Do not generate a new one to replace a lost value. Restore the
original from your secret backup.

On a host without an existing wrapping secret, run the following as the
owner of the installation environment file, while other writers are stopped.
Include this step in the host upgrade procedure before `up`.

```sh
python3 /opt/hartmesh/scripts/ensure-model-secret.py /srv/hartmesh/.env
```

The helper leaves an existing secret alone. Otherwise it restricts the
file to its owner and appends a generated value without printing it.
Protect this file like the database, keep a separate secure backup of
the secret and preserve the setting on subsequent environment renders.
Keeping the secret off the disk and injecting it into Compose is preferable.
If the file cannot be updated, supply the secret directly to Compose.
Without it the company key store refuses additions. Run `cn models` to
check readiness and inspect key labels without exposing the values.

The new administrator API at `/api/company-model-keys` supports discovery,
model selection, priority changes, replacement and removal. It accepts
only interactive administrator sessions. Checks and changes that inspect a
provider share five listing attempts per minute across the installation.
Confirming a reduced selection during replacement repeats its tests
without consuming another attempt.
Check an address carefully before submitting a key. The address must be
a public HTTPS base URL for a service that understands OpenAI chat requests.
Changing the destination requires a separate key entry.

The Gateway records the actor and time of each change. Back up the
database and wrapping secret before upgrading. Rolling back to a schema
without this store requires the pre-upgrade snapshot once a key or an
audit event exists. Saved models and model keys saved under Provider keys
move into this store at the first start with the secret, with the exceptions
§ "Keys and models an earlier release saved" lists.

A company key answers model calls from the next message, with no restart,
for the models chosen from it. When such a model is already in the model
list (the same provider and model, or one the provider description maps to
it), the list still shows it once, with its name and place, and its keys
are tried in turn: company keys marked to be used first, oldest first; the
model's own key from the list; the remaining company keys, oldest first. A
key is tried only when the one before does not answer, and nobody is told
which key answered. When its keys cannot answer, the other models stand in
(see **Backup models** below). A model that is not in the list is shown
after the others as `{provider}:{model}`, or as `{model}@{digest}` (a short
hash of the address) for a key at a typed-in address. Calls with a key at a
typed-in address use only the HTTP clients that refuse private addresses.
Removing a key applies to the next message; a run under way finishes with
the key it started with.

### Switching models off and choosing the default

Two session-only administrator routes take a model out of the list or put
it back (`/api/ai-models/switch`, body `{"name": ..., "on": false}`), and
pick the default model (`/api/ai-models/default`, body
`{"name": ..., "from": ...}`). `from` is optional: the default as displayed
when the administrator acted; if another administrator has changed it
since, the request is refused. Changes take effect from the next message,
need no restart, and record the administrator and the time. Taking a model
out keeps its keys, and adding another company key for it later leaves it
out.
A model taken out, and the default picked, keep to their list entry, also
when the lists point that entry at another model. When a key saved under
**Provider keys** joins or leaves a company key, their shared models take
the setting's names (or get their own back); a model taken out stays out
under its new name, and a default picked stays the default. A model taken
out never takes out another model of the lists.
Run one Gateway per database while you use these choices: a second Gateway
process keeps offering a model taken out until it restarts.

The default model, in order of precedence: one an administrator
picked, while it is in the list; the default the model lists name; after
an upgrade, the one that was the default at this release's first start;
the first model in the list. While model keys are stored and the wrapping
secret is missing, that start cannot serve the earlier default, so it keeps
nothing: the first start with the secret does, and meanwhile `cn models`
reports it. Neither the default nor the only model left
can be taken out. Removing a company key, or unticking its models, is
refused while it is the only way to the default and other models stay
in the list: make another model the default first. When it would leave
every model off, the company keys request must carry the acknowledgement
(`DELETE ...?last_model=1`, or `"last_model": true` with the models).

A saved model an earlier release left disabled moves as a model taken out
of the list, unless the model lists name it; `cn models` credits that to the
move. `cn models` prints every model as on or off, names the default and its
source, and shows the ten most recent choices; when every model is off it
says so and exits 1. `cn models --check FILE` warns when the file, with
today's switches, would leave every model off, or drops the default an
administrator picked.

The migration that removes these choices refuses to run while any model is
out of the list or the record holds an administrator's act. To roll back,
put the models back and restore the pre-upgrade backup.

### Keys and models an earlier release saved

**Take a backup of the data disk before the upgrade, and keep it.** At its
first start with `HARTMESH_PROVIDER_KEYS_SECRET`, before it builds anything
from the configuration, the Gateway moves into the company model key store:

- each model provider's key saved under **Provider keys**: it is written as
  a company key at each provider the setting's rows name, marked with the
  setting and carrying those rows with their names and fields. Where `.env`
  also has a key for the setting, the company key is marked used first, the
  order the earlier release applied. An earlier-form `HARTMESH_MODELS_FILE`
  never applied stored keys, so under one the company key carries no rows.
  The company key names the administrator who saved it as its adder;
- each search key saved there: it becomes the company's key for that service,
  so the same search goes on answering. A key whose service this
  installation changed or no longer describes stays, unused, and still keeps
  the `.env` key for its setting out;
- each saved model (`/api/managed-models`): it keeps its name, its place
  and every setting it was saved with, so people's and agents' chosen
  models still name it. Its company key names no adder, as the earlier
  release recorded none. A disabled saved model remains disabled and unlisted;
  a disabled preset model saved with no key is dropped, as there is no key to
  move (a disabled `openai-compatible` model moves, still disabled);
- a key the current secret cannot decrypt: it is kept and marked, and is not used;
  the `.env` key for its provider answers instead. A later start with the
  secret it was saved under, as `HARTMESH_PROVIDER_KEYS_SECRET` or as
  `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS`, reads it again. While such a key
  is left, or any key saved under Provider keys (search keys included) or
  company key that neither secret decrypts, the saved models stay in the
  saved-models file, so their keys are not sealed under a secret that may be
  the wrong one, and `cn models` says so. If the upgrade started with the
  wrong secret, start again with the one the keys were sealed under as
  `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS` to let the next start finish the
  move. To deliberately discard an obsolete company key, open **AI models**,
  or **Web search** for a search key. Only a key still
  in the old store needs the DELETE endpoint described below.

A key or saved model whose provider this installation's catalogue no longer
describes is not moved: the key stays under Provider keys, where it can be
removed by API but not replaced (`409 moved`), and the model stays in the
saved-models file. So does a saved model this release cannot build; the
Gateway log names it. A setting whose value is already another setting's
company key at one of its providers stays under Provider keys too, as a
company key stands for one setting.

The keys are written in one database transaction, and the earlier rows are
deleted in it only after every key has been read back from the database. The
same transaction records each saved model written, by name and revision. The
moved models then leave the saved-models file
(`home/managed-models/catalog.enc`), which is removed once it is empty, and
its key file after it. If the move fails or is stopped, nothing is lost: what
has not moved stays where it was, and the following start completes it; the
Gateway log says why it stopped. Until then a model key or saved model there
keeps working, and a search key there is unused. Keys are matched by decrypted value,
so a later start writes no second key for a value, and a recorded model still
in the file is only taken out of it: a change an administrator made since to
its key is kept, and until then the file does not serve that model. In a
rolling upgrade, a model that a Gateway still on the
earlier release saves meanwhile is kept and moved at the next start; a
Provider keys row it changes or removes while the move writes rolls the whole
transaction back, and the next start moves what is stored then.

**Without the secret nothing moves.** The saved-models file keeps serving its
models, and no model key can be added
until the secret is set. The saved-models routes answer `409
saved_models_moved` to every save and import in that state too. The next start
with the secret moves what the list above moves.

**After upgrading**, open **Settings → AI models** to manage company
credentials. The previous list, history, PUT and test endpoints under
`/api/provider-keys` return `409 moved`, so a page left open says where the
keys are now. DELETE on `/api/provider-keys/{provider}` returns
that conflict too, unless a row remains in `provider_keys`. In that case,
an administrator can remove the leftover value without changing any
company key. The original audit log stays in the `provider_key_events`
table. Changes to company model keys appear
at `/api/company-model-keys/events`.

`PUT /api/managed-models` and `POST /api/managed-models/import` refuse every
save, edit and import with `409 saved_models_moved`; listing saved models,
testing a connection and discovering models still answer.

**Rolling back.** Once the move is done the old Provider keys rows and the
saved-models file no longer exist; only a backup taken before it has them. To return to the earlier release,
restore the pre-upgrade backup; keys added after the upgrade are lost.
Downgrading migration `0069` is not a way back: it drops the marks the move
wrote (`setting`, `unreadable` and `own_first` in `company_model_keys`,
`setting` in `company_model_events`) and its record of moved models
(`company_moved_models`), so a saved-models file still on disk would be moved
again at the next upgrade, over any change made since to those models' keys.
Whoever downgrades anyway deletes `home/managed-models/catalog.enc` first once
the move has committed.

**`cn models`** shows the result under `company_keys`: each key with the
setting it came from (`no key` for a custom model saved with none), any key
the current secret cannot decrypt, each key saved under Provider keys and each
saved model not moved, with why (its model provider is not in the catalogue,
another setting's company key holds its value, this release cannot build it,
no secret, a Provider key or company key neither secret decrypts, a
saved-models file that cannot be read, or a move the Gateway log explains), a
saved-models file the move left on disk that is no longer served, and, once a key has moved, that this
installation no longer keeps what the move took in the form the earlier
release stored it in, and the copy taken before the upgrade does. A row that the company's key for its setting carries says so,
and `cn models reach SETTING` lists what that key reaches. A row a later
release adds for that setting is not served by the moved key: `cn models` says
so. Review the selected models in **AI models**.

`cn models` also lists, under `states`, each key or model the Gateway holds in
a state (at its limit, refused, not answering, no longer offered) with the time
it began: a key by its setting, or as `a company's key` with its last four
characters. It exits with status 1, naming why under `failing`, while a
setting's key is used up or turned away, or while not one model is able to
answer. A state written while `HARTMESH_PROVIDER_KEYS_SECRET` was not set, or
whose key could not be read then, is marked: it does not survive a Gateway
restart. A model's own key that no setting names is shown as `the key of`
that model.

The same list shows each key marked `refuses, reason unknown`: the
provider refused a message and then the Gateway's probe, with no sign its
entry recognises. Each such line carries the HTTP status, the provider's code
(add a sign for it to the entry) and since when. A note sets
nothing aside, and the Gateway keeps sending messages through the key. While
a setting's key has one, `cn models` exits with status 1. The note ends with
the next reply to a message through the key (a title, summary or memory call
the key answers does not end it), a successful check, or a new value of the
key; it leaves nothing in the states' history. A key gets at most one such
probe every ten minutes, and a probe that sent nothing does not count.

A message held for a due probe holds for the model it names, else its
custom agent's own model, else the default, and for 90 seconds at most; the
probe of a whole key may go through another model of that key.

Once a quota is raised or credit added, run `cn models check SETTING`; this
picks the same key `cn models reach` uses (a company key saved for the
setting comes first), sends the Gateway's fixed probe prompt through the
earliest row of that setting, and reports the outcome: the key is usable, or
when it was probed and what it found: the state it met ("still" only when
that is the state already held), or, for a refusal no sign explains, its
status and code. A usable key is cleared, along with its note,
and the Gateway sends the next message through it; a failed probe records
nothing. Output never includes a key or the provider's message; the code it
prints is the provider's error code with anything shaped like a key removed,
cut to 64 characters. Probes from this command and from the administrators'
"Check again" share a budget of five per minute. Exit status is 1 when the
probe fails.

### Operator-managed models

#### Shared models and customer overrides

Put the shared list in `models/models.yaml` under the installed pack.
Use `HARTMESH_MODELS_FILE` for a customer override. Either document can
stand alone. Start each with `format: 2`. Without either document the bundle
supplies the models. Keep every saved `name` stable. Changing it breaks the
link to previous model choices.

The following file works with the fictional provider descriptions in the
example directory.

```yaml
format: 2
models:
  - name: harbor-chat
    display_name: Harbor Chat
    model_provider: harbor
    model: wave
    api_key: $HARBOR_ACCESS_KEY
    max_tokens: 3072
default: harbor-chat
try_again:
  not_answering: {first: 4, longest: 16}
```

`try_again` gives, per state (`at_limit`, `refused`, `not_answering`,
`gone`), the first and the longest wait in whole minutes before a key or
model in that state is tried again; the wait doubles between them. A customer
file's values replace the shared list's, which replace the built-in ones.

The setting must be listed in the provider description. Leave its value
in the deployment environment. If empty, that row is omitted. The first
available row takes over if the selected default drops out, and `cn models`
and `--check` say which default was left out and which model took its place.

Give the key as `api_key`. A row for Google's adapter may still give it as
`gemini_api_key` or `google_api_key`; a versioned list takes either as
`api_key`, the field the adapter reads.

A row's other fields are taken from its provider description where the row
does not give them. Thinking is one exception: where a row gives any of
`supports_thinking`, `supports_reasoning_effort`, `reasoning`,
`when_thinking_enabled`, `when_thinking_disabled` or `thinking`, none of
these is taken from the description. So a row copied from the bundle or from
an earlier file keeps the thinking it had, and a row for a model the
description does not know can say how that model thinks. A row may name
its own `use` only where the provider description gives an address field
and the class is a subclass of the description's, so the key still goes to
that address. A row is refused if it sets another address, endpoint, proxy
or client option, or Google's Vertex settings (`vertexai`, `project`,
`location`, `credentials`). This applies to the row's own fields, to both
thinking templates, to the setting a `reasoning` effort `path` writes, and
to the keys of `model_kwargs` that the client takes as its own fields. In
the same places a row may not give a key field of its client (such as
`api_key` inside a thinking template, even as `null`): its key is only the
setting its own `api_key` names. A row whose class and address match no provider
description, and that names none, is refused. These rules hold for rows of
a `format: 2` file; a file of the earlier form is the whole list and its
rows may point anywhere, as before. They govern where the Gateway sends a
request and its key. A setting that asks the model provider itself to reach
another service, such as an MCP server address in a tool definition, is sent
as written.

A refused row is reported by file, position, field name and broken rule;
the report leaves out the values written in the file, and a key it cannot
tell from typed text is shown as `(key)`. A customer file with `format: 2`
and no `models` is refused when the pack's list has no `models` either, or
there is no pack list; write `models: []` for no models.

Both files also accept descriptive keys. They affect the interface and never
appear in requests:

- `starts_off: true` (row) lists a model without offering it. Administrators
  enable it with its switch, as the default, or for a company key. Existing
  installations are affected as well, except for models already enabled in one
  of these ways. The default is exempt, and combining both on one row of a file
  is an error. In releases without the new AI models page the flag has no effect;
  `cn models` says so.
- `good_for` (row, or model in a provider description, where the row has
  precedence) assigns a group, `most_work` or `harder_work`. The groups are shown
  in this sequence, followed by ungrouped models, and fallbacks are chosen
  accordingly. Lists without groups keep their sequence.
- `listed` (inside `pricing`) dates the price, as `YYYY-MM-DD`.
- `included` (top level) is a line about the included usage, with `en` and `zh`,
  200 characters each.

Install this release before using them. Older ones refuse to start with such a
list and skip such a provider description.

In the customer file, repeat a name to replace its entire row in place.
Additional names follow the shared rows. Only this file can set
`leave_out` (a list of names) or `company_keys` (two switches,
`allowed` initially true and `first` initially false). Choose a new default
if removing the shared default. The selected default runs first.
Both documents accept `web_search.default` and retry settings. The default
names a search by its ID, or `builtin`, and applies until an administrator
chooses one. Without it the first search with a key is used, in catalogue
order, a company key before one in `.env`. Per-state first and maximum waits in minutes start
at 10/60 for `at_limit`, 60/60 for `refused` and `gone`, and 2/15 for
`not_answering`. Each value is an integer from 1 through 1440.
A customer can override individual times. Keep `longest` at least `first`.

Run `cn models` for the current order, setting availability, default,
provider capabilities and timing sources. Run
`cn models --check /srv/hartmesh/operator/proposed.yaml` to see a
candidate beside that snapshot. The command does not apply the candidate.
If a list on disk would now be refused, `running` ends with a line saying that
it cannot be used and which command names the fault. The exit status does not
change for this.
Use `cn models reach HARBOR_ACCESS_KEY` to list remote model identifiers
with an environment setting used by the installation. This contacts the
configured provider directly, through the same checks as an administrator's
key check: public addresses only, no `HTTPS_PROXY`, at most 20 pages and
2,000 identifiers. It follows every page and prints identifiers that can be
pasted into a row's `model` unchanged (Google's `models/` prefix is
removed). It does not display the key. Restart the Gateway after editing
either file. Restarting interrupts active work.

#### Bundled models replaced in 2.2.0+hartmesh.130

The companies shut these models down, or now serve them under a new name, so
the bundle's rows changed. These rows are what an installation offers when
neither a model list nor `HARTMESH_MODELS_FILE` supplies its models. An old
name is not given to the new model:

| File | Name that went | Takes its place |
| --- | --- | --- |
| `10-openai.yaml` | `gpt-4`, `gpt-5-responses` | `gpt-6.1-terra` (now the first row), `gpt-6.2-sol` |
| `30-gemini.yaml` | `gemini-2.5-pro` | `gemini-3.8-flash` |
| `50-moonshot.yaml` | `kimi-k2.5` | `kimi-k3.1-pro` |
| `60-volcengine.yaml` | `doubao-seed-1.8` | `doubao-seed-2.0-lite` |
| `60-volcengine.yaml` | `glm-5.2-cp` | `glm-5.3-cp` |
| `80-mimo.yaml` | `mimo-v2.5-pro` | `mimo-v2.6-pro` |
| `90-novita.yaml` | `novita-deepseek-v3.2` | `novita-deepseek-v4.1-flash` |
| `95-atlascloud.yaml` | `atlascloud-qwen3-thinking` | none: `atlascloud-deepseek-v3.2` stays |

Where the bundle supplies the models, write the new name in a custom agent's
or a subagent's model that named an old one, and in a role's model allow or
deny list where `authorization` is turned on (this profile leaves it off):
a role allowed only old names may use none of the new ones, and a deny list
of old names denies none of them. Until you do, a conversation, a custom agent or a scheduled task that names an
old model is answered by the default model. A subagent set to one uses its
conversation's model, or the default where there is none or that one went too,
and the Gateway logs a warning. A model someone chooses expressly for a new
run or for a subagent is refused, as for any model that is not configured. A
batch submitted before the upgrade runs its remaining items as such a subagent
does. A key saved under **Provider keys** for an earlier model is called as
before.

A model list or `HARTMESH_MODELS_FILE` supplies its own rows, and the bundle's
rows are not among them: nothing above changes them, and `default` and
`leave_out` name only rows of these lists. A row whose `model` is one of
the shut-down models above keeps asking for it, and its company refuses it.
Change that row's `model`, and its values if the new model needs others.

The new OpenAI rows set no address, so `OPENAI_BASE_URL` still redirects them.
They speak the Responses API, as `gpt-5-responses` did, so a service reached
that way must answer `/responses`. Through a `format: 2` list,
`claude-sonnet-5-5` now gets the adaptive thinking its provider description
gives. The Volcengine and MiMo replacements carry no thinking switch yet, and
`doubao-seed-2.0-lite` no picture setting, which the rows they replace had: no
provider description has values for these models, so they think as their
companies do by default, and Doubao is not sent pictures.

Novita's provider description and rows use `PatchedChatStepFun`, the client
for OpenAI-style requests that also sends a model's earlier reasoning back
with its tool calls and sends a token cap as `max_tokens`. In a `format: 2`
list, a Novita row names that class, or gives `model_provider: novita` and
leaves `use` out. A row that names `langchain_openai:ChatOpenAI` at Novita's
address refuses to render and the Gateway does not start. Novita may pass a
conversation on to the company whose model it serves.

#### Earlier files without a format number

The catalog above is release content: it is mounted read-only from the bundle,
and adding a model to it means editing fork source and cutting a release. That
is the wrong shape for a decision that belongs to whoever runs the tenant --
which model a provider has just published, which of them this customer is
allowed to use, what they now cost.

In this earlier format one optional `.env` key, `HARTMESH_MODELS_FILE`, may name a YAML file on the
tenant's own data disk. When it does, that file's `models:` list is the whole
rendered `models:` section, and the bundled catalog contributes none. Nothing
else about the profile changes: tool providers are still selected by key the
way they always were, and every other setting still comes from the template.

```bash
install -d -o 1000 -g 1000 -m 0750 /srv/hartmesh/operator
$EDITOR /srv/hartmesh/operator/models.yaml
```

```yaml
# /srv/hartmesh/operator/models.yaml -- operator-owned, not release content.
models:
  - name: novita-kimi-k2                     # stable identity; threads keep it
    display_name: Kimi K2
    description: Long-context general model
    use: langchain_openai:ChatOpenAI         # a client class this release installs
    model: moonshotai/kimi-k2-instruct       # the provider's own id
    base_url: https://api.novita.ai/openai   # the provider's endpoint
    api_key: $NOVITA_API_KEY                 # a reference, never a value
    context_window: 131072
    max_tokens: 8192
    pricing:                                 # read only by the cost display
      currency: USD
      input_per_million: 0.57
      output_per_million: 2.30
  - name: claude-sonnet-5-5
    display_name: Claude Sonnet 5.5
    use: langchain_anthropic:ChatAnthropic
    model: claude-sonnet-5-5                 # thinks by default; rejects budget_tokens
    api_key: $ANTHROPIC_API_KEY
    context_window: 200000
    max_tokens: 16000
```

Then, in `/srv/hartmesh/.env`:

```
HARTMESH_MODELS_FILE=/srv/hartmesh/operator/models.yaml
```

The first entry is the tenant's default model. Several providers and several
models may share one credential, and nothing requires a `$NAME` to be a key the
bundled catalog knows about.

**Backup models.** Every model people can choose has a line of up to
eight models that answer for it: its other keys first, then the default
model (the first entry), then the other entries in the file's order. The
Gateway builds the line itself; a `fallbacks:` list on an entry no longer
does anything, and a file that still has one loads as before.
`render_config.py --check` (and `cn models --check`) prints one note for each
entry that has the field, naming the entry. The note is not a fault, but a
name in the field that the file does not hold still refuses it. Adding or
removing a company key, or moving it to first or backup, rebuilds every line
from the following message on. A key that misses the cut
gets an empty slot while the line is shorter than eight, else the rearmost
slot of a key that appears twice; the selected model's own key counts as
appearing already. When no two slots share a key (ten entries on ten keys,
say), the keys left over get none, and one line of the Gateway log names
each. Each backup must be available to the caller.

The next model in the line answers when a key has run out or is turned away, a
model is gone, a model did not answer, or the message was rejected. Only
a rejection by the selected model's listed provider, through one of that
model's keys, ends the message; a different provider's key that `same_as`
joins to the model may refuse what the listed one would take, so the next
model is asked. People read a sentence naming a model only when the selected
model's listed provider rejected, or every model tried rejected (the first
one's name); after any other failure they read that no model can answer.
Whichever model answered stays for the rest of the run, and a new run starts
with the selected model again. Each model has its own circuit breaker; an
open breaker skips that model at once. Once a key is found used up or turned
away, neither that run nor its subagents call it again. The run's events
hold `llm.stand_in` with both models' display names, why, and the id of the
reply's message, a subagent's included. A failed call through one of a
model's keys, made while another of its keys was next, is listed in
the run's events to administrators only; the person sees nothing of it when
that next key answers.

How long a person waits: each call gets the Gateway's usual attempts, a 503
included, with three exceptions. While another model is left, a silent call,
or one whose provider asks for a wait above 10 seconds, is tried once. Once
two models failed to answer from one address, each further model there is
tried once. With none left, a retry waits 30 seconds at most. After a call
at an address went silent, each later call there with another model behind
it must start its answer within 30 seconds of its pacing slot or is cut off;
a chunk with only the role in it is not a start, and after the start only the
model's own time limit applies. The last model, a model at another address,
and the Codex client, which sends its answer whole, keep their own time
limit, so a wait can last a full time limit more than once. A model with
others in its line is built with no retries in its client.

What a run finds is held in the Gateway's memory until the run ends. This
behaviour is designed for one Gateway process, which is what the profile
runs.

Choose compatible context windows. The selected model's own rejection of a
long conversation ends the message, and people are told it was not accepted;
when every model rejects it, they are told the same.

**Credential references.** A credential is written as the reference the Gateway
expands itself, exactly as the bundled fragments do, and the render enforces
it rather than trusting it:

- The only accepted form is a **whole-string** `$NAME`: `api_key: $NOVITA_API_KEY`.
  `${NOVITA_API_KEY}`, `$NOVITA_API_KEY-v2` and `sk-...` are all literals, and
  a literal is refused. The Gateway's own expansion is whole-string too, so a
  form it would not expand is one that would reach the provider verbatim.
- `NAME` must be a variable the tenant `.env` actually carries. An unset one is
  refused by name -- never by value.
- A field is treated as credential-bearing when the last `_`/`-` segment of its
  name is `key`, `apikey`, `token`, `secret`, `password`, `credential`,
  `credentials` or `authorization`. That catches `api_key`, `gemini_api_key`,
  `azure_ad_token` and an `Authorization` header nested in `default_headers`,
  and leaves `max_tokens` and `budget_tokens` alone.
- **Omitting one is fine.** A client that needs no credential simply carries no
  such field; the rule is about the form of a credential that is configured,
  not about requiring one. A provider that wants a placeholder (some local
  OpenAI-compatible servers want a literal `EMPTY`) gets one through a variable
  in `.env` like any other value.

So no secret is in this file, in the rendered `config.yaml`, in a refusal, in a
log line or in `GET /api/models` -- and the render refuses instead of writing
one there.

**What a model entry may contain** is the Gateway's own `models[*]` schema,
unchanged and undocumented here on purpose: `config.example.yaml` at the repo
root is the worked reference, and `ModelConfig`
(`backend/packages/harness/deerflow/config/model_config.py`) is the contract.
`name`, `use` and `model` are required; `display_name`, `description`,
`context_window`, `supports_thinking` / `thinking` /
`when_thinking_enabled` / `when_thinking_disabled`, `supports_vision`,
`supports_reasoning_effort`, `use_responses_api`, `output_version`,
`stream_chunk_timeout` and `pricing` are understood; anything else is passed to
the client constructor, which is how endpoints (`base_url`) and ordinary
request settings (`temperature`, `max_tokens`, `extra_body`, …) are set.

**The four answers.** These are distinct, and the render says which it took in
the Gateway's first log line (`models from bundled catalog` /
`models from operator file /srv/hartmesh/operator/models.yaml`):

| The key is | The file | Result |
| --- | --- | --- |
| unset or empty | -- | The bundled catalog, by provider key. Unchanged behaviour. |
| set | `models:` with a list | Exactly that list, in that order, whatever keys the tenant carries. |
| set | `models: []` | This tenant has no models, key or no key. A deliberate choice, not an absent source. |
| set | empty, unreadable, missing, or refused below | The Gateway refuses to start. It never falls back to the bundled catalog. |

An empty file is a refusal precisely because it is ambiguous: an operator who
means "no models" writes `models: []`, and one whose editor truncated the file
gets told so. `models:` with nothing after it is YAML null and is refused the
same way.

**What is refused:** a path that does not exist or that uid 1000 cannot read;
a document that is not a mapping; any top-level key but `models:` (this is a
model list, not a second copy of `config.yaml` -- `auth:`, `sandbox:`,
`database:` and the rest stay with the profile and cannot be reached from
here); **any entry the Gateway's own `ModelConfig` would reject**, which is
where a missing `name`/`use`/`model`, a `context_window: 0`, a
`supports_vision: banana` and every other schema rule land; a `use` this
release cannot import or that is not a `BaseChatModel`; two entries with the
same `name`; a credential field that is not a `$NAME` reference; a `$NAME` the
tenant `.env` does not carry.

The schema check is the backend's own `ModelConfig`, called on each rendered
entry -- not a second schema kept in the profile, which would drift from it.
It runs on the bundled catalog as well as the operator file, so a fragment that
ever drifts out of the schema is caught here rather than at Gateway load. It is
deliberately **not** a full `AppConfig.from_file`: that applies a dozen
unrelated process-wide singletons, and validating a model list has no business
doing that. What it cannot tell you is whether the provider will accept the id
or the settings -- see the boundary below.

**What a refusal says.** The source, the entry's **position** (`models[0]`),
the field, and the rule that was broken (`context_window: greater_than`). It
does not say what the value was, and it does not say what the *key* was
either: a paste lands in a mapping key as readily as in a value, and a refusal
is written to the journal, where it is kept and shipped. So, uniformly:

- **A location is structure, never text.** Locations are built from path
  components -- a top-level key of the template, then list indices this
  renderer generated -- and stop at the first operator-typed key. So
  `models[0].api_key` and a credential nested three levels down under keys the
  operator invented both locate `models[0]`, a bracket typed into a key cannot
  be mistaken for an index, and an index below an operator key is dropped with
  it, because it means nothing without the key above it.
- A **YAML syntax error** reports where the parser stopped and withholds the
  parser's own message, which quotes the source line.
- A **schema rejection** reports the field and the rule, and drops any message
  that quotes what it rejected. Only field names the schema itself declares are
  printed -- they are its vocabulary, not the operator's. Anything else, such
  as the rejected key an `invalid_key` error carries, prints as `(key)`:
  `models[0] is not a model the Gateway will load: (key): invalid_key (Keys
  should be strings)`.
- A **client-class refusal** reports the field and the *category* of failure --
  not a path, not a class name, and never the resolver's own message, which
  quotes the value it was handed: `models[0] field `use` names a module this
  release does not install`. The categories are a malformed path, a module the
  release does not install, a module that failed to import, a module with no
  such attribute, and an attribute that is not a `BaseChatModel` subclass.
- A **duplicate name** reports the colliding positions, never the shared name:
  `these entries share one: operator model file … models[0], models[1]`.
- A **credential-form refusal** counts the offending fields per entry
  (`models[0]: 1`) rather than naming them, because a field *name* is
  operator-typed content as much as a value is. Likewise, top-level keys other
  than `models:` are counted, not listed.
- **Entries are named by index**, never by their `name`.

Nothing an operator typed is echoed back, and the exception chain is broken at
each of these so no traceback can restore it. `--check` obeys the same policy
as the start-time render, because it is the same code path. The one operator
value that is deliberately printed is the *path* of the model file itself: it
is the locator, and the successful-render log line prints it too.

**Who can change it.** Only whoever has write access to the tenant's data
disk -- the operator, root on the guest. The Gateway mounts the directory
read-only and exposes no route that writes it: `GET /api/models` is read-only
and this profile mounts no configuration-writing endpoint, so a tenant
administrator signed into the application cannot add a model and neither can an
agent, whose reach is `home/` and the sandbox. Whatever is edited into the
rendered `home/config.yaml` by hand is discarded at the next start, as it
always was -- that file is generated output, not a source.

The **client-class** check, unlike the schema check, is the operator file's
alone: import-checking the bundled catalog would turn a provider package the
image happens not to carry into a new start requirement for a tenant who never
selected that model. It is a check that the class exists and is a chat model,
not that the provider will accept the id: a syntactically valid `model` the
provider rejects is a provider error on the first message, visible as itself,
with no substitution of some other model.

**Applying a change.** The render happens once, at Gateway start; there is no
hot reload. Validate first, while the Gateway is still serving the previous
list:

```bash
docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env \
  exec --user 1000 gateway sh -c 'cd /app/backend && PYTHONPATH=. uv run --no-sync \
  python /opt/hartmesh/gateway/render_config.py --template /opt/hartmesh/config.yaml \
  --catalog /opt/hartmesh/providers --check'
```

`--check` runs the whole render, including every refusal above, and writes
nothing. `--user 1000` is not optional: the Gateway container drops every
capability, so its root has no `CAP_DAC_OVERRIDE` and cannot read the
uid-1000-owned data directory the render reads and writes. The check sees the
*running* container's environment, so the first time the key is turned on --
before the restart that gives the container the new `.env` -- pass it
explicitly with `exec --user 1000 -e HARTMESH_MODELS_FILE=/srv/hartmesh/operator/models.yaml ...`.

Then restart the one service. Which command depends on what changed, and the
difference matters:

```bash
# the file changed, .env did not -- Compose sees no configuration change, so
# `up -d` would do nothing at all and report the container as already running
docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env restart gateway

# .env changed (turning the key on, off, or moving it) -- the container's
# environment must be replaced, which is a recreate
docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env up -d gateway

docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env logs gateway | grep render_config
curl -s localhost:2026/api/models | jq '.models[].name'
```

Restarting the Gateway is a visible interruption: it is one replica, so
in-flight streams end and users reconnect. Nothing else is touched --
PostgreSQL, Redis, `home/` and running sandboxes are not part of this.

If a change is applied anyway and turns out to be invalid, the previous
rendered `home/config.yaml` is still intact: `render_config.py` writes to a
temporary file and renames it into place, so a refusal never truncates what
last worked. What does happen is that the Gateway exits, and `restart:
unless-stopped` retries it; `docker compose ps` shows it restarting and
`logs gateway` shows one line beginning `render_config: refusing to render:`.

**Rolling back** is the same restart with the previous input: restore the
previous `models.yaml` (keep a copy before editing), or comment
`HARTMESH_MODELS_FILE` out of `.env` to return to the bundled catalog.

**What survives.** Both inputs live on the tenant's data disk, which is what a
release replacement keeps: `docker compose down`, swap `/opt/hartmesh` for the
new bundle, `up -d`, and the same `.env` and the same `models.yaml` render the
same list against the new release's template and catalog. Container recreation
is the same story -- the file is a bind mount, not image content.

**Prices are configuration too.** `pricing` is read by the console's cost
display (`currency`, `input_per_million`, `output_per_million`, optional
`input_cache_hit_per_million`) and by nothing else: the model factory excludes
it from what it hands the client, so it never reaches an outbound request. The
profile makes no price lookups -- there is no price feed here, at boot or ever;
the numbers are whatever the operator wrote. They are an **estimate**, computed
at display time from recorded token counts and today's configured prices, so
repricing a model changes the figure shown for runs that already happened.
Nothing here is a billing ledger, and it should not be read as one. One
currency per tenant: if two priced models disagree, the console logs that and
shows no cost at all. A model with no `pricing` simply has no estimate.

**Identities are yours to keep.** `name` is the identity threads, agents and
subagent references store. Removing or renaming a model does not remap anything
onto a survivor -- a thread that asks for a name the file no longer carries
gets an error naming it. Rename only when you are ready to update the
references too; to retire a model, prefer leaving the entry in place until the
threads that used it are done with it.

**Where the boundary is.** A new model id, a compatible provider endpoint, a
supported request parameter, a capability flag and a price are all
configuration: this file, a restart, done. A provider that speaks a wire
protocol none of the installed clients implement, one that needs an SDK this
release does not ship, or a feature the client class does not expose, is a
software change -- an adapter or a release -- and no amount of configuration
substitutes for it. Accepting an entry here means the shape is valid and the
client class exists, not that the provider will honour the id or the setting;
that answer comes from the provider, on the first message.

### Provider keys in the product

Administrators choose the installation's search, and manage the company's own
search keys, from **Settings → AI models → Web search**. See “Keys and
models an earlier release saved” for model credentials.

**With nothing chosen and no company key**, the first search with a key in
`.env` answers, or the profile's own search without one.

**An upgrade changes this if `.env` holds more than one search key.** Earlier,
each tool took the first key that provides it: with keys for Tavily, Serper
and Exa, Tavily searched, Serper found pictures and Exa read pages. Now one
search is the chosen one, and the profile's own tools do what it does not
offer. In that example Tavily goes on searching, while picture search and page
reading move to the profile's own tools. To keep a service for one of them,
choose a search that offers it, under **Web search** or as
`web_search.default` in the lists: Serper or Brave for pictures; Exa,
Firecrawl, GroundRoute or FastCRW for pages. It then answers every search too,
and none of these offers both. The other keys stay in `.env`, unused until
their search is chosen.

**Which search answers.** The administrator's choice, then the lists'
`web_search.default`, then the first search with a key, then the profile's
own. An `.env` key and a company key for one service are two entries, and
each keeps its own state:

| After | The search is |
| --- | --- |
| a Gateway restart, or a `.env` re-render and `up -d` | the one chosen |
| a database restore | the one chosen when the backup was taken |
| a start under a different `HARTMESH_PROVIDER_KEYS_SECRET` | the next in that order: a company key that cannot be read is shown as one to replace |
| removing the chosen key, there or in `.env` | the next in that order |

**How a change takes effect, without a restart.** Every search asks for the
current choice as it starts, so the next one uses it, in work already under
way too. When the chosen service fails or reaches its limit, the profile's
own search answers in the same call, with its own time limit. It also covers
picture search and page reading where the chosen service offers neither. A
service known to be at its limit or refusing its key is left out until a
check finds it back. The keys never enter the configuration files or the
Gateway's environment.

**Nothing reads a key back.** The key is write-only: the page shows its last
four characters, who added it and when, and every other route, error and log
line leaves it out. A write is refused unless it comes from an administrator's
interactive session; a personal access token is refused even for reading.

**Settings and leftover keys, for the deployer.** `cn models` names the
searches and the one chosen. For the `.env` settings, and any key still in
the store of an earlier release, inside the deployment:

```bash
docker compose --project-directory /opt/hartmesh --env-file /srv/hartmesh/.env \
  exec --user 1000 gateway \
  sh -c 'cd /app/backend && PYTHONPATH=. uv run --no-sync python -m app.gateway.provider_keys.status'
```

reports search and fetch settings in JSON with `source` --
`product`, `environment` or `none` -- plus `product_key` (`absent`, `set`,
or `unreadable`), `wrapped_with` (`current` or `previous`), `changed_at`
and `changed_by`, and `refusal`, the reason an administrator cannot set
keys now (null when they can), and `wrapping_key`: `set`, `absent` (the
Gateway started with no `HARTMESH_PROVIDER_KEYS_SECRET`: an `up` that did
not carry it) or `invalid` (one shorter than 32 characters). `absent` or
`invalid` beside an `unreadable` key means the key is intact and the secret
is what is missing; `set` beside one means the secret is not the one it was
stored under. It never prints a key. It exits `1` with
`error` and `message` when it cannot answer; the document is the answer
either way. Company keys are not in it. The
`render_config: wrote ... provider keys found: ...` start line is the
`.env` view alone.

**At rest.** A key set in the product is stored in PostgreSQL
(`company_model_keys`), Fernet-encrypted (AES-128-CBC with HMAC-SHA256) under a
key derived (HKDF-SHA256) from `HARTMESH_PROVIDER_KEYS_SECRET`, together with its
own ID and address, so a row copied onto another service does not become its
key. A database backup therefore holds only ciphertext. The same secret,
under separate labels, protects catalogue connection tokens, client secrets
and typed keys (§ “Connections by sign-in”) and the tokens of Telegram bots (§ "Telegram
bots"). Without the secret the product refuses to store a key and says why; with one shorter than 32
characters it refuses too. The secret must not live on the disk the
database does: `/srv/hartmesh/.env` shares the data disk with
`/srv/hartmesh/postgres`, so a snapshot of that disk would carry both the
ciphertext and the key that opens it. Supply it from the environment of the
`docker compose` command instead (`compose.yaml` interpolates it, and the
shell's value wins); Docker keeps a container's environment with the
container, so a restart keeps it, but **every** later `up` must carry it
too, or the Gateway starts with no secret and uses none of the stored keys
(the command says `wrapping_key: "absent"`). Removing a key on the page
discards it, so do not use that to recover from a missing secret. Keep the secret durably somewhere other than the data disk:
losing it is the "different `HARTMESH_PROVIDER_KEYS_SECRET`" row above for
every stored key, and the only remedy is setting each key again.

**Rotating the secret.** Start the stack with the new value in
`HARTMESH_PROVIDER_KEYS_SECRET` and the old one in
`HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS`. Keep both values in place while
checking each store after a successful Gateway start.

- Check `company_keys` and `web_search` in `cn models`. Startup rewraps
  readable company keys, for models and for search. Resolve any secret
  warning, unreadable key and entry marked `needs replacing` or
  `Not moved` before retiring the old value. This report can read with
  either secret and does not identify which one opened a key.
- Check the old store as well. Account for every variable name from
  `SELECT variable FROM provider_keys`: the command above must show
  `wrapping_key: set`, and `wrapped_with: current` for a search or fetch
  key still there. A model key left here
  is missing from that command. Startup only rewraps keys in this
  table when their settings belong to the active profile and it applies
  stored keys. Keep the previous value until any remaining keys have
  moved or you have verified their recovery under the new secret.
- Check that `cn status` reports zero previous and unreadable connection
  credentials. For Telegram, check the same counts in `tb status`.
  Bot tokens are rewrapped only on a start that logs `telegram: on`.

Once all checks pass, start again without the previous value and repeat
the checks. If a key is unreadable, restore both values and start again.
Keep a secure copy of the old secret for backups made under it.

**The record.** Every choice, add, replace and remove is kept in
`web_search_changes` -- which service, which action, the administrator's
id and name, when. The value is never part of it. Earlier changes stay in
`provider_key_events`.

**What is refused.** A key is sent once to the service it is for and saved
only if that search succeeds. A key that is not one printable token is never
sent. Each installation has a limited number of checks per minute. With
`company_keys.allowed: false`, the provider keeps the keys: administrators can
still choose among the searches there are and remove a company key, but not add
or replace one. Under an earlier-form `HARTMESH_MODELS_FILE` they can only
choose: a company key is kept, but it is unused and not shown, so it cannot be
removed there. An earlier-form file resolves its settings against the
environment alone.

**Rolling back, and a stored key that stops rendering.** A release earlier
than the one that added this has no record of its database table, so its
Gateway does not start on a database this release migrated; roll back by
restoring a backup taken before the upgrade. A key left in the earlier store
is still rendered at start; when a changed catalog no longer renders it,
the Gateway logs the refusal and does not start. Start it once without
`HARTMESH_PROVIDER_KEYS_SECRET` -- the stored keys are then unreadable and
not rendered -- clear that key with the DELETE endpoint, and start it again
with the secret. No Telegram bot is polled during that start.

### Login lockout

The rendered `config.yaml` departs from the Gateway defaults in exactly two
places: `auth.local.lockout_store: redis` and
`auth.local.source_max_failures: 600`. Three facts about this profile explain
both, and the rest of the numbers being left alone.

**One tenant is one company.** Five to twenty staff, all behind one office NAT
address. A lockout keyed on the client address therefore locks the company, not
the guesser: five failures by anyone lock everyone, remote staff included, and
five failures in a five-minute window is a median Monday morning with a tool
nobody's password manager has learned yet. The lock is keyed on the **account**
instead — five failures against one email address lock that address for five
minutes, from any address — so the tenant's shared egress address is irrelevant
to it. A much looser per-source guard still catches spraying: 50 distinct
accounts, or `source_max_failures` in total, within a 15-minute window.

**The office's own retry budget reaches the generic volume limit exactly.**
The account lock is silent by design — a locked account answers exactly what a
wrong password answers, so nothing tells a person to stop retrying. Allow
twenty staff five wrong attempts each to reach their own lock, then ten further
retries each during it, and the arithmetic is 20 × 15 = **300 failures**, which
is the standalone default for `source_max_failures` to the failure. One such
morning would land on the limit and lock the office's shared address for 15
minutes — the whole failure this profile's account-keyed lock exists to avoid,
re-entering by the other door. The profile therefore sets **600**: that
allowance doubled, leaving 299 further failures before the limit trips. These
are design allowances, not measured customer behaviour.

The tradeoff is real and is not hidden here. This source may now cause twice as
many counted failures before the volume block, and every one of them still
costs the Gateway one password-equivalent verification. Neither this limit nor
the 50-account guard makes an office immune to a malicious user who shares its
address — the account lock is what bounds guessing at any one account, and the
source guard only bounds volume and breadth. Submitted addresses are what the
50-account guard counts, so mistyped ones count as distinct accounts too. A
legitimate office **can** reach either threshold; 600 is headroom, not a
promise.

The window these counts live in is **fixed, not sliding**: it opens on that
address's first counted failure and closes 900 seconds later, after which the
next failure opens a new one. Nothing decays inside an open window (in Redis
the counter simply carries that TTL from its first increment). And raising
`source_max_failures` does not release an address that is already locked —
unlike the per-account lock, which is re-derived against the live threshold on
every check, a source lock is a written sentence. It runs out after
`source_lockout_seconds`, or an administrator clears it.

**Clearing a lock must not be an outage.** The stack is one replica with a
recreate-style rollout, so restarting the Gateway to drop an in-process counter
interrupts everyone still working. Redis is already running here for the stream
bridge, so the counters live there and an administrator clears one account with
`POST /api/v1/auth/lockouts/clear` (admin role, interactive session, not a PAT);
`GET /api/v1/auth/lockouts` lists what is currently locked. The two clears are
separate on purpose: clearing the office's **source** lock releases the address
and nothing else, so every account that locked itself behind it stays locked
until it is cleared or expires. A Redis outage fails the login path closed with
a 503 — on this profile Redis is already load-bearing for every SSE stream, so
it is not a state the tenant is working in anyway.

A locked account returns exactly what a wrong password returns, including the
cost of one password verification, so the lockout cannot be used to discover
which addresses have accounts. Only the source guard answers 429, and it says
nothing about any account.

## Moving the `app` subnet on a running tenant

A tenant already running carries a `hartmesh_app` network the daemon created
from the bundle it started with. **Editing the profile does not move it.**
The bridge, its subnet and its route belong to the daemon, not to the file; the
file is only what the next `docker network create` reads.

Nor is an in-place `up -d` enough. On Compose v2.39.4 / Engine 28.4.0 it
recreated the network with the new subnet **and left the stack broken**:
Compose reattached the containers it merely restarted without their compose
service aliases, so `postgres` and `redis` stopped resolving inside the guest's
network (`gateway`, which Compose did recreate, still did), the Gateway
crash-looped on `socket.gaierror` from `asyncpg`, nginx exited, and the command
returned `dependency failed to start`. The stack does not recover on its own.

Allow about a minute for a **full-stack outage**. The Gateway and its
dependencies share the application network and must move together.
The private embeddings network keeps its own subnet.

```bash
cd /opt/hartmesh
ENV=/srv/hartmesh/.env

# 0. Record what you are changing away from.
docker network inspect hartmesh_app --format '{{(index .IPAM.Config 0).Subnet}}'
ip -4 route show | grep br-

# 1. Stop the stack and let the daemon drop the old bridge. `down` removes the
#    containers and the networks Compose created -- nothing else. The profile
#    declares no named volumes, so there is no volume for it to touch even in
#    principle; PostgreSQL, Redis and home/ are bind mounts on the data disk
#    and are not part of what `down` removes. Never `down -v`, and never
#    `docker network prune`: the sandbox networks are not Compose's, and a
#    prune would take live ones with it.
docker compose --project-directory /opt/hartmesh --env-file "$ENV" down

# 2. Bring it back up on the new bundle.
docker compose --project-directory /opt/hartmesh --env-file "$ENV" up -d --wait

# 3. Verify. The first two must agree -- that is the whole point of the single
#    interpolation -- and the third must show the route on the new bridge.
docker network inspect hartmesh_app --format '{{(index .IPAM.Config 0).Subnet}}'
docker inspect hartmesh-gateway-1 --format '{{range .Config.Env}}{{println .}}{{end}}' | grep AUTH_TRUSTED_PROXIES
ip -4 route show | grep 10.201.26
docker compose --project-directory /opt/hartmesh --env-file "$ENV" ps
```

Then two functional checks. A real login through nginx must return `200`. And
the trust must actually have taken, which the account lockout says out loud:
fail a throwaway account past `auth.local.account_max_attempts` through nginx
and read the line the Gateway logs.

```bash
docker compose --project-directory /opt/hartmesh --env-file "$ENV" logs gateway | grep 'Login lockout'
# ... Login lockout: account <email> locked after 5 failed attempts for 300s (last source <client>)
```

`last source` must name the client address the front door forwarded. If it
names nginx's own address on the app network, the Gateway is counting the proxy
rather than the client -- that is what a subnet and an `AUTH_TRUSTED_PROXIES`
that disagree look like from outside, and it collapses the per-source spray
guard onto one address for the whole world. Clear the lockout afterwards with
`POST /api/v1/auth/lockouts/clear` (§ "Login lockout").

**Rollback** is the same two commands with the old value restored, and needs no
edit to the bundle: append `HARTMESH_APP_SUBNET=<the old subnet>` to the
tenant's `.env` and run `down` then `up -d --wait`. Because the network and the
Gateway's trust are the same interpolation, one line moves both back together.

**Active sandboxes.** No sandbox is ever on `app`, so none can hold
`hartmesh_app` open or be stranded by its removal, and `down` removes only
`hartmesh_app`: `hartmesh_sandbox` is unlabelled and survives, along with
anything attached to it (verified with a stand-in container across a `down`).
What does depend on the sandboxes is the Gateway's own shutdown: it releases
them during its 90 s `stop_grace_period`, which `down` honours (§ "Stopping
the Gateway"). A `down -t 0`, or a guest that loses power mid-move, leaves sandbox containers and per-sandbox
networks with no owner; remove those by name afterwards
(`deer-flow-sandbox-*`, `deer-flow-netproxy-*`) rather than with a prune. Do
the move when the tenant is idle: any turn in flight dies with the stack.

## Stopping the Gateway

`stop`, `restart`, `down` and an `up` that replaces the container all end the
Gateway the same way. It takes no new connections and gives the open ones 10 s
(`--timeout-graceful-shutdown` in `gateway/run.sh`): an answer still streaming
is cut off then. After that it ends the runs still in flight, saves the memory
it has not written yet and removes its sandboxes, in this order. Runs get 5 s,
and memory is saved then even if one has not ended. The steps
with a limit of their own add up to 79 s, so `compose.yaml` gives the Gateway
90 s before Docker kills it. Most stops take far less. With `-t`, give at least 90; `hm stop -t 120
gateway` is fine. A few steps have no limit of their own, removing sandboxes
among them.

Releases up to `2.2.0+hartmesh.137` waited for open connections without a
limit and had 60 s in all. One open page could use that up, and the Gateway was
then killed with its runs unfinished and its latest memory unsaved.

**If you keep your own copy of `compose.yaml`**, or an override that sets the
Gateway's `stop_grace_period`, set it to `90s` there. `gateway/run.sh` comes
from this directory; a copy of that file needs the new option too. The two
belong together: the option alone leaves too little time for a slow shutdown,
the longer time alone still waits for the open page. Any tool around Compose
that gives up on a stop sooner needs more than 90 s as well.

Docker keeps the time a container was created with. The first stop of a Gateway
that an earlier release started therefore still follows the old behaviour, even
from the new directory. Do that upgrade while nobody is working, and use
`down`, which ends nginx and with it the browsers' connections first.

**Before you reboot or shut down the VM, run `hm down`**, and start the stack
with the usual `up -d` afterwards: `down` removes the containers, so they do not
come back by themselves. Without it, Docker stops every container at the same
time. PostgreSQL can then be gone before the Gateway has recorded how its runs
ended, and they stay unfinished until the next start settles them. systemd also
gives Docker itself only 90 s by default, too little for a slow Gateway stop.
For reboots nobody prepares, raise that limit with `systemctl edit
docker.service`:

```ini
[Service]
TimeoutStopSec=150
```

`systemctl show docker -p TimeoutStopUSec` prints the value in force. The longer
limit does not change that PostgreSQL stops at the same time; only `down` keeps
the order.

## Applying a `.env` re-render

To rotate a key in `.env`, re-render it and run the same `up -d`. For
search and fetch, check the source in **Web search** or follow the
deployer instructions in § "Provider keys in the product".
For models, review the settings and company keys in `cn models` to see
which rows use the setting and which have a company key.
Where any key is stored in the product, that `up -d` carries
`HARTMESH_PROVIDER_KEYS_SECRET` in its environment like every other `up`;
without it Compose sees the value change to empty, recreates the Gateway,
and the stored keys are not applied.
Setting or unsetting `HARTMESH_MODELS_FILE` is the same operation (the file it
names is not `.env` and needs only the Gateway restart § "Operator-managed
models" describes). Compose recreates only the services whose configuration
changed: the Gateway
(which re-renders `config.yaml` on start), never PostgreSQL unless its
password changed, and it must not: `POSTGRES_PASSWORD` is used by `initdb`
once and authenticates every later connection.

## Logging

No service carries a `logging:` block. The guest's daemon sets
`log-driver: journald`, so every container's stdout already lands in the
journal, which the VM caps and ships; a `logging:` block would override that
with `json-file` on the root disk.

### Reading a turn's timing

Every turn ends with one `turn phase timings` line from
`deerflow.runtime.turn_phases`, which carries the reading an operator needs
(the structured record behind it is the complete one). One turn, one line —
wrapped here only to fit the page. This one is from the repository's own
end-to-end test, with a model stub and no sandbox, not from a tenant VM:

```text
turn phase timings run=<run id> correlation=<id> total=3959ms outcome=success model=1/936ms busy=936ms \
phases=admission@0ms assembly@13ms agent_build@13ms+35ms checkpoint_preflight@48ms graph_start@49ms \
model_request@71ms first_provider_text@672ms first_stream_text@673ms model_completion@1006ms terminal@3959ms \
unobservable=browser_first_text(requires_a_browser_measurement_through_public_ingress)
```

`@` is an offset from the turn's start and `+` the phase's own measured
duration, both in milliseconds, so a phase carrying both **ends** at
`@ + duration` and the questions are arithmetic on one line. A span is printed
when it *ends*, so an enclosing span appears after the spans it contains.

- `total` and `outcome` are the turn's wall time and how it ended.
- `model=<calls>/<time>` and `tools=<calls>/<time>` say how much of the turn
  was the provider and how much was tools; `busy` is their sum, and the rest
  of `total` is the turn's own bookkeeping and persistence.
- `queue` appears when the run waited to start.
- `acquisition` appears when the turn took a sandbox, and says where it came
  from: `in_process` (the thread already held it), `warm_reclaim` (a parked
  container, which is also what a prewarmed first turn reads), `discovered`
  or `rediscovered` (a container another process or an earlier Gateway
  started), `created` (a cold start). A cold start carries the phases
  `sandbox_create` and `sandbox_readiness`; their durations are the wait
  § "Sandbox readiness budget" is about.
- `first_stream_text` is when the first text left the Gateway. What the
  person saw is later by the path through nginx and the browser, which this
  line cannot observe and says so (`unobservable=browser_first_text`).

A first turn whose sandbox was built when the chat opened logs `Sandbox <id>
was built <n>s ahead of this turn and reclaimed warm` beside its timing line.
A turn that is slow before `model_request` with `acquisition=created` paid a
cold start; one that is slow between `model_request` and
`first_provider_text` waited for the provider.

## Release pinning

At release the `image:` references in `compose.yaml`, `sandbox.image` and
`network.proxy_image` in `config.yaml`, and the lines of `images.txt` are the
same digest-pinned strings, written by `scripts/pin_compose_images.py` before
the tag (see `RELEASING.md`, "HartMesh distribution releases"). Between cuts the tree
carries the **previous release's digest pins**: the pin commit is the last
thing a release changes and nothing restores placeholders, so a bundle built
from `main` is grammatical and boots the previous release's images. A cut
re-points this repository's four image lines with `--release`; a third-party image is bumped by
putting its new tag form in place of the old digest string in all three files
and running the pin script. Eight images are pinned: gateway, frontend,
sandbox, the network proxy (built under this repository's own name,
`<repo>-sandbox-network-proxy`), `postgres`, `redis`, `nginx` and
`searxng/searxng`.

The backend digest appears in three Compose values: the Gateway image, the
`storage-init` image and `HARTMESH_STORAGE_INIT_IMAGE`. The pin script rewrites
all three together; `images.txt` still has eight images.

## Not here

TLS, the front door (Traefik on the platform cluster, forwarding plain HTTP
with `X-Forwarded-For` / `X-Forwarded-Proto`), backups, and the host firewall
are all outside the VM and outside this profile. What a restore does to
Telegram chats is in § "Telegram bots", "Backup and restore".

## What has been verified

This profile's files are checked offline by the repository's test suite
(`backend/tests/test_compose_*.py`, `test_sandbox_image_contract.py`): the
render, the pins, the limits, the sign-in modes, the seed and the nginx
configuration. The sandbox image is built and exercised under the restricted
runtime and these limits by the sandbox smoke workflow.

The measurements quoted in this document (sandbox memory and start times, the
memory budget, search behaviour) were taken on the earlier HartMesh release
line, `2.1.0+hartmesh.N`, and are named by release where the release matters.
The sandbox image, the limits and the profile's services are the same here;
the Gateway is a different build. Figures for what passes through the Gateway
-- a turn's timing above all -- are to be measured again on a tenant VM
before they are relied on, and this build has not yet been run on one.
