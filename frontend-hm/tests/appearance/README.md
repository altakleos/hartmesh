# Compare two builds

Run from this directory's package root. Use the same Playwright version, OS and fonts for both builds. The suite fixes the data, time, locale and browser settings. It compares the complete PNG bytes and keeps an image on disk even on a mismatch.

Start the local fixture in one shell.

```sh
E2E_AUTH_GATEWAY_FIXTURE=1 E2E_PRODUCT_GATEWAY_PORT=4642 node tests/fixtures/product-gateway.mjs
```

In another shell, build and serve the app. The optional path argument to the generator selects an example answers file. It adds four choices in this build only, so that the chooser can open.

```sh
node tests/appearance/catalogue.mjs
export NEXT_DIST_DIR=.next-hartmesh-appearance NEXT_TSCONFIG_PATH=.hartmesh-test/appearance.json
export SKIP_ENV_VALIDATION=1 DEER_FLOW_AUTH_DISABLED=0
export DEER_FLOW_INTERNAL_GATEWAY_BASE_URL=http://127.0.0.1:4642
export DEER_FLOW_TRUSTED_ORIGINS=http://127.0.0.1:4643
pnpm build && pnpm exec next start -H 127.0.0.1 -p 4643
```

Capture the reference, then rebuild and restart with the other revision before running the comparison. Use the same tests and example data on both revisions.

```sh
export PLAYWRIGHT_BASE_URL=http://127.0.0.1:4643
capture() {
  pnpm exec playwright test -c playwright.appearance.config.ts --project=chromium-360 --project=chromium-1280
}
APPEARANCE_OUTPUT=/tmp/screens-before capture
APPEARANCE_BASELINE=/tmp/screens-before APPEARANCE_OUTPUT=/tmp/screens-after capture
APPEARANCE_PARTS=1 APPEARANCE_OUTPUT=/tmp/screens-colours capture
```

The last run checks for nested cards and gives each part a colour. Inspect the stripes between the cards and the solid backgrounds where content scrolls behind a control. Omit both project filters to include WebKit.

Set `APPEARANCE_EXAMPLES=1` for an additional pass on each screen. It checks
the example palettes against computed text and background colours, and compares
control geometry with font metrics and answer wrapping held constant. The
standalone cases in `paint.spec.ts` exercise the optional stylesheet, type
loading, shapes, shadows, accessibility overrides and scrolling. The app does
not request the sheet or a record. The harness injects the same self-contained
function used in these checks and serves the sample font locally.

The frame cases exercise the side panel in both layouts. They check hit
testing, row contrast, and removal of artwork when the list grows.
`surfaces.spec.ts` also tests fractional zoom, image encoding, media overrides
and the height boundary with a controlled list.
