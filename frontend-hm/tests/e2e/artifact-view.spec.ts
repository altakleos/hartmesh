import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

const sourceReport = JSON.parse(
  readFileSync(
    new URL(
      "../fixtures/business-report/2026-08-business-review.report.json",
      import.meta.url,
    ),
    "utf-8",
  ),
) as { meta: { title: string } };
const generatedReportView = JSON.parse(
  readFileSync(
    new URL(
      "../fixtures/business-report/generated-passive.view.json",
      import.meta.url,
    ),
    "utf-8",
  ),
) as { title: string };

const THREAD = "00000000-0000-0000-0000-000000004200";
const DIR = "/mnt/user-data/outputs/summary";
const VIEW = `${DIR}/summary.view.json`;
const PDF = `${DIR}/summary.pdf`;
const WORD = `${DIR}/summary.docx`;
const SOURCE = `${DIR}/source.json`;
const PUBLICATION_ID = "00000000-0000-0000-0000-000000004201";
const PUBLICATION_REVISION = "e".repeat(64);
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==",
  "base64",
);
const fixture = {
  format: "hartmesh.artifact-view",
  version: 1,
  title: "Document summary",
  subtitle: "Prepared from supplied files",
  accent: "#00ff00",
  primary_source: { path: "source.json" },
  destination: { collection: "Summaries" },
  blocks: [
    {
      type: "facts",
      items: [
        { label: "Total", value: "$9,999,999.99" },
        { label: "Count", value: "178" },
      ],
    },
    {
      type: "text",
      heading: "Scope",
      paragraphs: ["<script>literal source text</script>"],
    },
    {
      type: "list",
      heading: "Next steps",
      ordered: true,
      items: ["Review the source", "Keep the selected files"],
    },
    {
      type: "table",
      heading: "Items",
      columns: [{ label: "Name" }, { label: "Value", align: "end" }],
      rows: [["Item A", "$10.00"]],
      footer: ["Total", "$10.00"],
    },
    {
      type: "image",
      path: "pixel.png",
      alt: "Local sample image",
      caption: "Generated locally",
    },
    {
      type: "notice",
      tone: "warning",
      text: "Review the supplied documents before acting.",
      attribution: "Document summary skill",
    },
  ],
  exports: [
    { path: "summary.pdf", label: "Printable summary" },
    { path: "summary.docx", label: "Editable summary" },
    { path: "unpresented.xlsx", label: "Unpresented export" },
  ],
};

async function openView(
  page: Page,
  options: {
    body?: string;
    sourceBody?: string;
    image?: Buffer | string;
    available?: () => boolean;
    saved?: Record<string, unknown>[];
    shared?: Record<string, unknown>[];
    guardedShared?: boolean;
    publicationRevision?: string;
    read?: () => void;
    omitRevision?: boolean;
    openSource?: boolean;
    ambiguous?: boolean;
    producerHandover?: boolean;
  } = {},
) {
  const presented = options.producerHandover
    ? [VIEW, PDF, WORD]
    : [VIEW, PDF, WORD, SOURCE, `${DIR}/pixel.png`];
  if (options.ambiguous) presented.push(`${DIR}/other.view.json`);
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: THREAD,
        title: "Summary",
        artifacts: [
          ...new Set([...presented, SOURCE, `${DIR}/pixel.png`]),
          `${DIR}/unpresented.xlsx`,
        ],
        messages: [
          {
            type: "human",
            id: "human-summary",
            content: "Summarize the supplied files.",
          },
          {
            type: "ai",
            id: "ai-summary",
            content: "Here are the files.",
            tool_calls: [
              {
                id: "present-summary",
                name: "present_files",
                args: { filepaths: presented },
              },
            ],
          },
          {
            type: "tool",
            id: "tool-summary",
            tool_call_id: "present-summary",
            name: "present_files",
            content: "Files presented.",
            additional_kwargs: { presented_files: presented },
          },
        ],
      },
    ],
  });
  await page.route(`**/api/threads/${THREAD}/artifacts${VIEW}*`, (route) => {
    options.read?.();
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      headers: options.omitRevision ? {} : { ETag: `"${"a".repeat(64)}"` },
      body: options.body ?? JSON.stringify(fixture),
    });
  });
  await page.route(`**/api/threads/${THREAD}/artifacts${SOURCE}*`, (route) =>
    route.fulfill({
      contentType: "application/json",
      headers: { ETag: `"${"b".repeat(64)}"` },
      body: options.sourceBody ?? '{"source":"Raw source content"}',
    }),
  );
  if (options.ambiguous)
    await page.route(
      `**/api/threads/${THREAD}/artifacts${DIR}/other.view.json*`,
      (route) =>
        route.fulfill({
          contentType: "application/json",
          headers: { ETag: `"${"c".repeat(64)}"` },
          body: JSON.stringify(fixture),
        }),
    );
  await page.route(
    `**/api/threads/${THREAD}/artifacts${DIR}/pixel.png*`,
    (route) =>
      route.fulfill({
        status: 200,
        contentType: "image/png",
        body: options.image ?? PNG,
      }),
  );
  for (const path of [PDF, WORD])
    await page.route(`**/api/threads/${THREAD}/artifacts${path}*`, (route) =>
      route.fulfill({
        status: options.available?.() === false ? 503 : 206,
        headers: { "Content-Range": "bytes 0-0/100" },
        body: "x",
      }),
    );
  await page.route(`**/api/threads/${THREAD}/files`, (route) => {
    const request = route.request().postDataJSON() as {
      path: string;
      folder?: string;
      thread_id?: string;
    };
    options.saved?.push(request);
    const name = String(request.path).split("/").at(-1)!;
    const path = request.folder ? `${request.folder}/${name}` : name;
    return route.fulfill({
      json: {
        path,
        name,
        size: 100,
        modified: 1,
        virtual_path: `/mnt/user-data/files/${path}`,
        url: `/api/files/${path}`,
      },
    });
  });
  if (options.guardedShared) {
    await page.route("**/api/features", (route) =>
      route.fulfill({
        json: {
          storage_spaces: {
            enabled: true,
            state: "ready",
            own: "ready",
            user_spaces: true,
            reason: null,
          },
          file_browser: {
            versions: [1],
            storage_mode: "spaces",
            operations: {
              personal: ["select", "folder"],
              shared: ["select", "folder", "remove"],
              agent: [],
            },
          },
        },
      }),
    );
  }
  await page.route("**/api/shared/publish", (route) => {
    const request = route.request().postDataJSON() as {
      path: string;
      folder?: string;
      thread_id?: string;
    };
    options.shared?.push(request);
    const name = String(request.path).split("/").at(-1)!;
    const path = request.folder ? `${request.folder}/${name}` : name;
    return route.fulfill({
      status: 201,
      json: {
        path,
        name,
        size: 100,
        modified: 1,
        virtual_path: `/mnt/user-data/shared/${path}`,
        url: `/api/shared/${path}`,
        can_remove: true,
        published_by: "Example user",
        published_at: "2026-01-01T00:00:00Z",
        from_thread_id: THREAD,
        publication_id: PUBLICATION_ID,
        revision: options.publicationRevision,
      },
    });
  });
  await page.goto(`/workspace/chats/${THREAD}`);
  await expect(page.getByText("summary.view.json").first()).toBeVisible({
    timeout: 15_000,
  });
  await page
    .getByText(options.openSource ? "source.json" : "summary.view.json")
    .first()
    .click();
  return page.getByTestId("artifact-view");
}

for (const width of [360, 1280]) {
  test.describe(`file panel notices at ${width}px`, () => {
    test.use({
      viewport: { width, height: width === 360 ? 640 : 800 },
      hasTouch: width === 360,
    });

    for (const operation of ["save", "share"] as const) {
      test(
        `${operation} notice action answers a press`,
        { tag: width === 360 ? "@phone" : [] },
        async ({ page }) => {
          const removals: unknown[] = [];
          await page.route(
            "**/api/file-browser/v1/personal/folder?*",
            (route) =>
              route.fulfill({
                json: { files: [], count: 0, truncated: false },
              }),
          );
          await page.route("**/api/file-browser/v1/shared/remove", (route) => {
            removals.push(route.request().postDataJSON());
            return route.fulfill({ status: 204 });
          });
          const card = await openView(page, {
            guardedShared: true,
            publicationRevision: PUBLICATION_REVISION,
            producerHandover: true,
          });
          const sheet = page.getByRole("dialog", { name: "File preview" });
          if (width === 360) await expect(sheet).toBeVisible();
          await card
            .getByRole("checkbox", { name: "Editable summary" })
            .uncheck();
          const save = operation === "save";
          await card
            .getByRole("button", {
              name: save ? "Save to My files" : "Share with everyone",
            })
            .click();
          const action = page.locator("[data-sonner-toast] button").filter({
            hasText: save ? /^Open My files$/ : /^Undo$/,
          });
          await expect(action).toBeVisible();
          await expect(action).toHaveCSS("pointer-events", "auto", {
            timeout: 1200,
          });
          if (width === 360) await action.tap();
          else await action.click();
          if (save) {
            await expect(page).toHaveURL(/\/workspace\/files$/);
            await expect(
              page.getByRole("heading", { name: "My files", exact: true }),
            ).toBeVisible();
          } else {
            await expect(
              page.getByText("Took summary.pdf back out of Company shared"),
            ).toBeVisible();
            expect(removals).toEqual([
              {
                path: "Summaries/summary.pdf",
                expected_revision: PUBLICATION_REVISION,
                expected_publication_id: PUBLICATION_ID,
                operation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
              },
            ]);
            if (width === 360) await expect(sheet).toBeVisible();
          }
        },
      );
    }
  });
}

test("a unique presented sibling view is preferred while canonical source stays accessible", async ({
  page,
}) => {
  const card = await openView(page, { openSource: true });
  await expect(
    card.getByRole("heading", { name: "Document summary" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "View source", exact: true }).click();
  await expect(page.locator(".cm-content")).toContainText("Raw source content");
  await expect(card).toHaveCount(0);
});

test("a long fact disclosure stays inside a narrow card and opens with the keyboard", async ({
  page,
}) => {
  const value = "A".repeat(600);
  const card = await openView(page, {
    body: JSON.stringify({
      ...fixture,
      blocks: [
        {
          type: "facts",
          items: [
            {
              label: "Choices",
              value,
              detail: "Applied to this draft\nCurrency: EUR",
            },
          ],
        },
      ],
    }),
  });
  const summary = card.locator("summary").filter({ hasText: value });
  await expect(summary).toBeVisible();
  await card.evaluate((node) => {
    node.style.maxWidth = "288px";
  });
  expect(
    await card.evaluate((node) => node.scrollWidth - node.clientWidth),
  ).toBeLessThanOrEqual(1);
  await summary.focus();
  await page.keyboard.press("Enter");
  await expect(card.getByText(/Currency: EUR/)).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(card.getByText(/Currency: EUR/)).toBeHidden();
});

test("actual skill output uses one passive presentation and explicit report exports", async ({
  page,
}) => {
  const saved: Record<string, unknown>[] = [];
  const shared: Record<string, unknown>[] = [];
  const card = await openView(page, {
    body: JSON.stringify(generatedReportView),
    sourceBody: JSON.stringify(sourceReport),
    saved,
    shared,
    producerHandover: true,
  });
  await expect(
    card.getByRole("heading", { name: generatedReportView.title }),
  ).toBeVisible();
  await expect(page.getByTestId("artifact-view")).toHaveCount(1);
  await expect(page.getByTestId("plugin-artifact-presentation")).toHaveCount(0);
  await expect(
    page.getByRole("log").getByText("source.json", { exact: true }),
  ).toHaveCount(0);
  await expect(
    card.getByText("$74,702.61", { exact: true }).first(),
  ).toBeVisible();
  await expect(
    card.getByText("+38.7% vs July 2026", { exact: true }),
  ).toBeVisible();
  await expect(
    card.getByRole("link", { name: "Download PDF report" }),
  ).toBeVisible();
  await card.getByRole("checkbox", { name: "Editable Word report" }).uncheck();
  await card.getByRole("button", { name: "Save to My files" }).click();
  await expect.poll(() => saved).toEqual([{ path: PDF, folder: "Reports" }]);
  await card.getByRole("button", { name: "Share with everyone" }).click();
  await expect
    .poll(() => shared)
    .toEqual([{ path: PDF, thread_id: THREAD, folder: "Reports" }]);
  await page.getByRole("button", { name: "More for this file" }).click();
  await page.getByRole("combobox", { name: "Select a file" }).click();
  await page.getByRole("option", { name: "source.json", exact: true }).click();
  await expect(page.locator(".cm-content")).toContainText(
    sourceReport.meta.title,
  );
  await expect(card).toHaveCount(0);
});

test("ambiguous sibling views preserve the ordinary canonical source", async ({
  page,
}) => {
  const card = await openView(page, { openSource: true, ambiguous: true });
  await expect(page.locator(".cm-content")).toContainText("Raw source content");
  await expect(card).toHaveCount(0);
});

test("renders all passive primitives and offers only recorded exports", async ({
  page,
}) => {
  const card = await openView(page);
  await expect(
    card.getByRole("heading", { name: "Document summary" }),
  ).toBeVisible();
  await expect(
    card.getByText("<script>literal source text</script>"),
  ).toBeVisible();
  await expect(card.locator("script")).toHaveCount(0);
  await expect(card.getByRole("table")).toBeVisible();
  await expect(card.getByAltText("Local sample image")).toHaveJSProperty(
    "naturalWidth",
    1,
  );
  await expect(
    card.getByRole("link", { name: "Download Printable summary" }),
  ).toBeVisible();
  await expect(card.getByText("Unpresented export")).toHaveCount(0);
});

test("keeps ordinary access when insecure hashing and the Gateway provide no strong revision", async ({
  page,
}) => {
  await page.addInitScript(() => {
    Object.defineProperty(globalThis.crypto, "subtle", {
      value: undefined,
      configurable: true,
    });
  });
  await openView(page, { omitRevision: true });
  await expect(page.getByTestId("artifact-view")).toHaveCount(0);
  await expect(
    page.getByText(
      "This file is not a supported result view. The original file remains available.",
    ),
  ).toBeVisible();
  await expect(
    page
      .getByTestId("returned-file-actions")
      .getByRole("link", { name: "Download", exact: true }),
  ).toBeVisible();
});

test("selected file actions keep their explicit destination and publication Undo", async ({
  page,
}) => {
  const saved: Record<string, unknown>[] = [];
  const shared: Record<string, unknown>[] = [];
  const removals: unknown[] = [];
  await page.route("**/api/file-browser/v1/shared/remove", (route) => {
    expect(route.request().method()).toBe("POST");
    removals.push(route.request().postDataJSON());
    return route.fulfill({ status: 204 });
  });
  const card = await openView(page, {
    saved,
    shared,
    guardedShared: true,
    publicationRevision: PUBLICATION_REVISION,
  });
  await expect(
    card.getByRole("checkbox", { name: "Editable summary" }),
  ).toBeVisible();
  await card.getByRole("checkbox", { name: "Editable summary" }).uncheck();
  await card.getByRole("button", { name: "Save to My files" }).click();
  await expect.poll(() => saved).toEqual([{ path: PDF, folder: "Summaries" }]);
  await card.getByRole("button", { name: "Share with everyone" }).click();
  await expect
    .poll(() => shared)
    .toEqual([{ path: PDF, thread_id: THREAD, folder: "Summaries" }]);
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect
    .poll(() => removals)
    .toEqual([
      {
        path: "Summaries/summary.pdf",
        expected_publication_id: PUBLICATION_ID,
        expected_revision: PUBLICATION_REVISION,
        operation_id: expect.stringMatching(/^[a-f0-9]{32}$/),
      },
    ]);
  await expect(
    page.getByText("Took summary.pdf back out of Company shared"),
  ).toBeVisible();
});

for (const guardedShared of [true, false]) {
  test(`a chat publication without ${guardedShared ? "the original revision" : "guarded removal support"} confirms sharing without Undo`, async ({
    page,
  }) => {
    // Distinguish a partial receipt from a worker that does not advertise the route.
    const card = await openView(page, {
      guardedShared,
      publicationRevision: guardedShared ? undefined : PUBLICATION_REVISION,
    });
    await card.getByRole("checkbox", { name: "Editable summary" }).uncheck();
    await card.getByRole("button", { name: "Share with everyone" }).click();
    await expect(
      page.getByText(
        "Shared summary.pdf with everyone at the company, in Summaries",
      ),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Undo", exact: true }),
    ).toHaveCount(0);
  });
}

for (const theme of ["light", "dark"])
  test(
    `keeps text readable and tables keyboard accessible at 360px in ${theme}`,
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 360, height: 800 });
      await page.addInitScript(
        (value) => localStorage.setItem("theme", value),
        theme,
      );
      const card = await openView(page);
      await expect(card).toBeVisible();
      const measurements = await card.evaluate((element) => {
        const title = element.querySelector("h2")!;
        const value = element.querySelector("dd")!;
        const range = document.createRange();
        range.selectNodeContents(value);
        return {
          overflow: element.scrollWidth - element.clientWidth,
          color: getComputedStyle(title).color,
          lines: range.getClientRects().length,
        };
      });
      expect(measurements.overflow).toBeLessThanOrEqual(1);
      expect(measurements.color).not.toBe("rgb(0, 255, 0)");
      expect(measurements.lines).toBe(1);
      const table = card.getByRole("region", { name: "Items" });
      await table.focus();
      await expect(table).toBeFocused();
    },
  );

test("ignores an unsafe collection visibly and uses the ordinary destination", async ({
  page,
}) => {
  const saved: Record<string, unknown>[] = [];
  const card = await openView(page, {
    saved,
    body: JSON.stringify({
      ...fixture,
      destination: { collection: "../Private" },
    }),
  });
  await expect(
    card.getByText(
      "The suggested folder is unavailable. Files will use the default destination.",
    ),
  ).toBeVisible();
  await expect(
    card.getByRole("button", { name: "Save to My files" }),
  ).toBeEnabled();
  await card.getByRole("button", { name: "Save to My files" }).click();
  await expect.poll(() => saved.length).toBe(2);
  expect(saved.every((request) => request.folder === undefined)).toBe(true);
});

test("contains an invalid image failure without withholding downloads", async ({
  page,
}) => {
  const card = await openView(page, { image: "<svg>not a raster</svg>" });
  await expect(
    card.getByText("Image unavailable or outside the display limits."),
  ).toBeVisible();
  await expect(
    card.getByRole("link", { name: "Download Printable summary" }),
  ).toBeVisible();
});

test("retries uncertain export probes without reloading the view", async ({
  page,
}) => {
  let available = false;
  let reads = 0;
  const card = await openView(page, {
    available: () => available,
    read: () => {
      reads += 1;
    },
  });
  await expect(
    card.getByText(
      "Some files could not be checked. Retry to check them again.",
    ),
  ).toBeVisible();
  await expect(
    card.getByRole("link", { name: "Download Printable summary" }),
  ).toHaveCount(0);
  const before = reads;
  available = true;
  await card.getByRole("button", { name: "Retry check" }).click();
  await expect(
    card.getByRole("link", { name: "Download Printable summary" }),
  ).toBeVisible();
  expect(reads).toBe(before);
});

for (const body of [
  JSON.stringify({ ...fixture, version: 2 }),
  " ".repeat(1024 * 1024 + 1) + JSON.stringify(fixture),
])
  test(`keeps original access when structured rendering is refused (${body.startsWith(" ") ? "oversized" : "version"})`, async ({
    page,
  }) => {
    await openView(page, { body });
    await expect(page.getByTestId("artifact-view")).toHaveCount(0);
    await expect(
      page.getByText(
        "This file is not a supported result view. The original file remains available.",
      ),
    ).toBeVisible();
    await expect(
      page
        .getByTestId("returned-file-actions")
        .getByRole("link", { name: "Download", exact: true }),
    ).toBeVisible();
  });
