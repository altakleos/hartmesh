# Runtime product and provider identity

A single Gateway/frontend build supports the default HartMesh identity and
operator-supplied product/provider identities. This shared, non-secret deployment
configuration is independent of the authenticated tenant bundle. It supplies no
accounts, authorization, credentials, tenant selection or assistant persona.

## Installed identity

The optional [example](../deploy/compose/examples/product/identity/identity.json)
shows the structure under the configured product directory. Supply format 1
and a one-line product name of up to 40 characters. A tenant cannot rename it.
Use ordinary UTF-8 files without links. The JSON and optional `about.md`
each have a 64 KiB limit. About accepts up to 16,384 characters.

Use PNG basenames in the same directory. Each still image may be at most
256 KiB and 1024 pixels along either axis. Keep all three within 512 KiB.
The optional square browser icon must be 32–256 pixels wide. The optional
alternate logo needs the main logo. The browser selects the alternate on
dark backgrounds or backs a single logo with white. Invalid pictures are
omitted individually. Print and forced colors use the main logo.

The Gateway reads this directory at startup. A valid identity overrides
the payload and product name setting. An optional provider name (up to 80
characters) and HTTPS support URL replace tenant support. Omitted provider
or About content keeps its existing source. Invalid replacements suppress
the affected content. Only administrators receive support and About content.
A broken directory allows startup using the first usable payload, product
name setting or built-in name. See the [upgrade guide](../deploy/compose/README.md).

## Input and ownership without an installed identity

Set `HARTMESH_PRODUCT_PAYLOAD` in the **Gateway process** to an absolute directory
containing only `product.json` and `assets/`. Mount that directory read-only; do
not mount a tenant bundle there. POSIX filesystem semantics are required. The
frontend reads the Gateway; it needs no payload mount or brand-specific build.
For Compose, add a service override (use the Gateway service name in your profile):

```yaml
services:
  gateway:
    environment:
      HARTMESH_PRODUCT_PAYLOAD: /opt/product-identity
    volumes:
      - /absolute/operator/product-identity:/opt/product-identity:ro
```

`product.json` is strict UTF-8 JSON, at most 16 KiB:

```json
{
  "schema_version": 1,
  "public": true,
  "product": {
    "name": "Example Product One",
    "logo": "assets/product.png",
    "browser_icon": "assets/icon.png"
  },
  "provider": {
    "name": "Example Provider One",
    "logo": "assets/provider.png",
    "support_url": "https://support.example.test/one"
  }
}
```

Every field is required. There are no extension keys: unknown fields, duplicate
JSON members, nulls, unsupported versions and incomplete profiles reject. Names
are 1–40 Unicode code points, without outer whitespace, controls, surrogates,
formatting or line separators. The support URL is absolute HTTPS, at most 2,048
characters, without userinfo, whitespace, backslashes or encoded authority.

Assets must be complete static **PNG** files. Names match
`assets/[A-Za-z0-9_-]{1,80}.png`; paths, URLs and symlinks cannot select external
files. Each input and re-encoded asset is at most 256 KiB; combined unique input
and processed assets each have a 512 KiB ceiling. Logos are 1–1,024 pixels on each
side (at most 1,048,576 pixels); the browser icon is square, 32–256 pixels. Files
must be regular, singly linked, with no symlink ancestors. Animated PNG, SVG,
other image formats, trailing content, malformed files and unreferenced files
reject. The reader verifies/decompresses PNGs and re-encodes pixel data, stripping
metadata. A path may supply multiple roles if it satisfies all their bounds.

The operator must approve all names, the support destination and all three
assets for distribution with `public: true`. The offline export includes them
all. Only the product name, logo and icon appear in the anonymous response
and initial page. The administrator’s browser gets the support name and URL
from authenticated feature discovery. Never put tenant or credential material
in these fields. No tenant directory is served by the public reader. Support
opens in another tab without a referrer or automatic sharing of diagnostics.

The identity fields (product name/logo/icon; provider name/logo/support;
schema/public declaration) are fixed by this payload. There are no mutable
identity defaults within a configured profile. `ui.product_name` and the Compose
`HARTMESH_PRODUCT_NAME` legacy input must be absent or agree with its product
name; conflicting values reject. A tenant `provider.json` is unauthorized in
configured mode, even if it repeats the provider: migrate that information
to this payload and remove that legacy file. Tenant company data cannot override
product or provider slots. Credentials and operating settings are outside the
schema and cannot be overlaid through it.

Without `HARTMESH_PRODUCT_PAYLOAD`, existing `ui.product_name` (including Compose's
`HARTMESH_PRODUCT_NAME` rendering) still overrides the HartMesh name default.
Legacy names retain the existing `UiConfig` Unicode policy, including joiners;
the narrower mounted-payload name policy applies only in configured mode.
A tenant can still supply administrator support through `provider.json`. Existing
`ui.profile`, `ui.starters`, tenant company data and other operational defaults
remain independently configurable (with Compose, `HARTMESH_TECHNICAL_SCREENS`
selects `ui.profile`); they are not payload fields. Unknown payload
keys cannot override them. No custom colors are accepted; the established themes
and black-on-white provider/support controls preserve contrast.

## Activation, readers and failure

The Gateway freezes the first successfully validated complete payload and all
processed image bytes in memory. Restart **all Gateway workers** to activate a
replacement, including changing between default and configured mode. Use the
same directory/configuration for every worker. There is no watcher or lifecycle
controller. A failed initial load/configuration rejects startup; it never turns
into default identity. Once admitted, mount disappearance/changes do not alter
that process's snapshot. Ownership checks still reject conflicting legacy input.

`GET /api/v1/auth/product-identity` is public and returns `Cache-Control: no-store`:

- `schema_version: 1`, `mode: "configured" | "default"`, `name` (legacy alias);
- `product: {name, logo, browser_icon}`;
- `provider: null` in both modes.

Only administrators receive the provider’s display name and optional support
URL in `GET /api/features`. The public response carries no provider mark.
The internal snapshot and offline export still include the full identity.

Assets in this response are sanitized `data:image/png;base64,...` strings. Default
mode has null product assets and uses the shipped icon. Filesystem paths and raw
input documents are never returned. The legacy `/api/v1/auth/product` endpoint
continues returning `{name}` from the same effective identity. Unusable reads
return HTTP 503. The frontend validates one bounded response (2 MiB maximum,
auth-request deadline) per server request.

Sign-in and setup show the product. The provider support control is visible
only after the web client knows the signed-in person is an administrator.
Unknown addresses, the loading page and the cold outage page carry no service
support control.
The support link is available to a verified administrator after a page render
error or during a confirmed connection outage if the workspace has already
read the support address for that administrator.
The authenticated sidebar shows the product mark and name. The default
**Settings and more → About** panel identifies the product and gives the
**HartMesh component version**. Administrators can also reach provider support
there when it is configured.
Page titles and icons use the product.
Configured product slots cannot be replaced by tenant fields. Tenant information
may still appear in tenant-owned content and authenticated APIs.

Each mounted frontend document retains one complete identity across navigation.
A reader outage preserves an established document's identity; a fresh page with
no validated identity displays **Service identity unavailable** and a reload
control, with no invented name, icon or support destination. Metadata uses the
same explicit unavailable state. Reload obtains the current Gateway snapshot.
Static-demo builds retain their built-in HartMesh identity and do not read the
Gateway. This requires matching Gateway/frontend versions; an older Gateway
without the full reader produces the explicit unavailable page.


## Operator-authored About

Set `ui.about_markdown` in the Gateway configuration to replace the entire
**Settings → About** panel. Include any names, versions, component lists and
support links you want it to show. The panel renders your Markdown without
adding the default product logo, support link, or version line.

```yaml
ui:
  about_markdown: |
    # Example Product

    Release 3.4.0

    | Component | Version |
    | --- | --- |
    | Document reader | 4.2 |
    | Search service | 3.1 |

    [Contact support](https://support.example.com/)
```

Omit the field or set it to `null` to keep the built-in panel. An empty string
makes the panel blank. Markdown is limited to 16,384 characters. It is
rendered without raw HTML or environment-variable expansion. Only administrators
receive the content through feature discovery. About content
is separate from the public product identity and the tenant bundle.

## Verification

Backend: `uv run --no-sync --project backend pytest
backend/tests/test_product_identity.py backend/tests/test_product_router.py -q`.
Frontend: use `scripts/pnpm.py --project frontend-hm -- rstest run
 tests/unit/core/product tests/unit/app/product-name-layouts` with the worker and
disk-temporary limits in `frontend-hm/AGENTS.md`. The optional real-service browser
suite uses the documented environment in its own source and never bypasses auth.

The [offline report projection](OFFLINE_REPORT_PRODUCT_IDENTITY.md) supplies
shared attribution to business-report HTML and PDF without a live Gateway.
It requires explicit read-only sandbox exposure and matching digest admission.
Runtime web identity alone does not qualify tenant image preparation, tenant
activation/restoration or browser tenant switching. Release publication and
artifact qualification are separate evidence.
