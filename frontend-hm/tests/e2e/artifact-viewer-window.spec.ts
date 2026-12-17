import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

/**
 * Thread endpoints the workspace shell polls that `mockLangGraphAPI` does not
 * cover. Left unmocked they reach a real Gateway when one happens to be
 * running locally, and its 401 bounces the page to /login before the artifact
 * panel ever opens. Answer with the same 5xx a missing backend produces, which
 * these panels already tolerate.
 */
async function stubUnmockedThreadEndpoints(page: Page, threadId: string) {
  for (const suffix of ["token-usage", "mcp-tasks**"]) {
    await page.route(`**/api/threads/${threadId}/${suffix}`, (route) =>
      route.fulfill({
        status: 500,
        contentType: "application/json",
        body: "{}",
      }),
    );
  }
}

const MARKDOWN_ARTIFACT_PATH = "/mnt/user-data/outputs/presented-report.md";
const MARKDOWN_THREAD_ID = "00000000-0000-0000-0000-000000003130";
const EXPIRED_THREAD_ID = "00000000-0000-0000-0000-000000003132";
const HTML_ARTIFACT_PATH = "/mnt/user-data/outputs/presented-report.html";
const HTML_THREAD_ID = "00000000-0000-0000-0000-000000003131";
const ARTIFACT_VIEWER_PATH = "/artifacts/view";
function presentFilesMessages(path: string) {
  return [
    {
      type: "human",
      id: "msg-human-present-file",
      content: [{ type: "text", text: "Create a report" }],
    },
    {
      type: "ai",
      id: "msg-ai-present-file",
      content: "The report has been written. Now let me present the file.",
      tool_calls: [
        {
          id: "present-file-artifact",
          name: "present_files",
          args: { filepaths: [path] },
        },
      ],
    },
  ];
}

test.describe("Artifact viewer window", () => {
  test("renders a markdown artifact instead of its source in the new window", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      threads: [
        {
          thread_id: MARKDOWN_THREAD_ID,
          title: "Markdown artifact viewer window",
          messages: presentFilesMessages(MARKDOWN_ARTIFACT_PATH),
          artifacts: [MARKDOWN_ARTIFACT_PATH],
        },
      ],
    });
    await stubUnmockedThreadEndpoints(page, MARKDOWN_THREAD_ID);
    // Registered on the context, not the page: the detached viewer window
    // fetches the same artifact and page routes do not reach it.
    await page
      .context()
      .route(
        `**/api/threads/${MARKDOWN_THREAD_ID}/artifacts/mnt/user-data/outputs/presented-report.md`,
        (route) =>
          route.fulfill({
            status: 200,
            contentType: "text/markdown",
            body: "# Quarterly Report\n\n测试内容 1\n",
          }),
      );

    await page.goto(`/workspace/chats/${MARKDOWN_THREAD_ID}`);
    await expect(page.getByText("presented-report.md")).toBeVisible({
      timeout: 15_000,
    });
    await page.getByText("presented-report.md").first().click();

    const artifactsPanel = page.locator("#artifacts");
    await expect(artifactsPanel.getByText("Quarterly Report")).toBeVisible();

    const viewerPromise = page.context().waitForEvent("page");
    await artifactsPanel
      .getByRole("button", { name: "More for this file" })
      .click();
    await page.getByRole("button", { name: "Open in new window" }).click();
    const viewer = await viewerPromise;
    await viewer.waitForLoadState("domcontentloaded");

    await expect
      .poll(() => new URL(viewer.url()).pathname)
      .toBe("/artifacts/view");
    const params = new URL(viewer.url()).searchParams;
    expect(params.get("path")).toBe(MARKDOWN_ARTIFACT_PATH);
    expect(params.get("thread_id")).toBe(MARKDOWN_THREAD_ID);

    await expect(
      viewer.getByRole("heading", { name: "Quarterly Report" }),
    ).toBeVisible({ timeout: 15_000 });
    await expect(viewer.getByText("测试内容 1")).toBeVisible();
    // The raw markdown source must not be what the window shows.
    await expect(viewer.getByText("# Quarterly Report")).toHaveCount(0);
    await expect(viewer).toHaveTitle(/presented-report\.md/);

    await viewer.close();
  });

  test("opens HTML inside an opaque viewer frame @phone", async ({
    page,
    isMobile,
  }) => {
    mockLangGraphAPI(page, {
      threads: [
        {
          thread_id: HTML_THREAD_ID,
          title: "Html artifact viewer window",
          messages: presentFilesMessages(HTML_ARTIFACT_PATH),
          artifacts: [HTML_ARTIFACT_PATH],
        },
      ],
    });
    await stubUnmockedThreadEndpoints(page, HTML_THREAD_ID);
    await page
      .context()
      .route(
        `**/api/threads/${HTML_THREAD_ID}/artifacts/mnt/user-data/outputs/presented-report.html`,
        (route) =>
          route.fulfill({
            status: 200,
            contentType: "text/html",
            body: "<!doctype html><html><body><h1>Report draft</h1></body></html>",
          }),
      );

    await page.goto(`/workspace/chats/${HTML_THREAD_ID}`);
    await expect(page.getByText("presented-report.html")).toBeVisible({
      timeout: 15_000,
    });
    await page.getByText("presented-report.html").first().click();

    const artifactsPanel = isMobile
      ? page.getByRole("dialog", { name: "File preview" })
      : page.locator("#artifacts");
    await expect(
      artifactsPanel.locator('iframe[title="Artifact preview"]'),
    ).toBeVisible();

    const openedPromise = page.context().waitForEvent("page");
    await artifactsPanel
      .getByRole("button", { name: "More for this file" })
      .click();
    await page.getByRole("button", { name: "Open in new window" }).click();
    const opened = await openedPromise;

    await expect
      .poll(() => new URL(opened.url()).pathname)
      .toBe(ARTIFACT_VIEWER_PATH);
    await expect(opened.locator("iframe")).toHaveAttribute(
      "sandbox",
      "allow-scripts allow-forms",
    );

    await opened.close();
  });

  test("returns to the same artifact after an expired session", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      threads: [
        {
          thread_id: EXPIRED_THREAD_ID,
          title: "Expired session viewer window",
          messages: presentFilesMessages(MARKDOWN_ARTIFACT_PATH),
          artifacts: [MARKDOWN_ARTIFACT_PATH],
        },
      ],
    });
    await stubUnmockedThreadEndpoints(page, EXPIRED_THREAD_ID);
    // The session is valid for the panel and lapsed for the detached window,
    // keyed off the requesting frame so the panel's own refetches cannot race
    // for the 401.
    await page
      .context()
      .route(
        `**/api/threads/${EXPIRED_THREAD_ID}/artifacts/mnt/user-data/outputs/presented-report.md`,
        (route) =>
          route.request().frame().url().includes(ARTIFACT_VIEWER_PATH)
            ? route.fulfill({
                status: 401,
                contentType: "application/json",
                body: JSON.stringify({ detail: "Not authenticated" }),
              })
            : route.fulfill({
                status: 200,
                contentType: "text/markdown; charset=utf-8",
                body: "# Quarterly Report\n",
              }),
      );

    // Record the popup's navigation *requests*, not its committed URLs. This
    // harness runs with DEER_FLOW_AUTH_DISABLED, so `(auth)/layout` treats the
    // window as signed in and answers /login with a server redirect that never
    // commits — the request is the only place the redirect target is visible.
    const navigated: string[] = [];
    page.context().on("page", (opened) => {
      opened.on("request", (request) => {
        if (request.isNavigationRequest()) {
          navigated.push(request.url());
        }
      });
    });

    await page.goto(`/workspace/chats/${EXPIRED_THREAD_ID}`);
    await expect(page.getByText("presented-report.md")).toBeVisible({
      timeout: 15_000,
    });
    await page.getByText("presented-report.md").first().click();

    const artifactsPanel = page.locator("#artifacts");
    await expect(artifactsPanel.getByText("Quarterly Report")).toBeVisible();

    const viewerPromise = page.context().waitForEvent("page");
    await artifactsPanel
      .getByRole("button", { name: "More for this file" })
      .click();
    await page.getByRole("button", { name: "Open in new window" }).click();
    const viewer = await viewerPromise;

    // `about:blank` can appear here and `new URL` throws on an empty string,
    // so parse defensively — otherwise the poll predicate errors out instead
    // of retrying.
    const findLogin = () =>
      navigated.find((url) => {
        try {
          return new URL(url).pathname === "/login";
        } catch {
          return false;
        }
      });

    await expect.poll(findLogin, { timeout: 15_000 }).toBeDefined();

    const loginUrl = new URL(findLogin()!);
    const next = loginUrl.searchParams.get("next");
    expect(next).not.toBe(null);
    // The whole viewer address travels through login — query string included —
    // so the user comes back to this artifact, not the default workspace.
    const returned = new URL(next!, loginUrl.origin);
    expect(returned.pathname).toBe(ARTIFACT_VIEWER_PATH);
    expect(returned.searchParams.get("path")).toBe(MARKDOWN_ARTIFACT_PATH);
    expect(returned.searchParams.get("thread_id")).toBe(EXPIRED_THREAD_ID);

    await viewer.close();
  });
});

async function mockSavedReport(page: Page, baseURL: string | undefined) {
  const file = `/api/threads/${HTML_THREAD_ID}/artifacts${HTML_ARTIFACT_PATH}`;
  const reportURL = new URL(file, baseURL);
  const viewer = `${ARTIFACT_VIEWER_PATH}?${new URLSearchParams({
    path: HTML_ARTIFACT_PATH,
    thread_id: HTML_THREAD_ID,
  })}`;
  await page.route("**/*", (route) =>
    new URL(route.request().url()).origin === reportURL.origin
      ? route.continue()
      : route.abort(),
  );
  const fixture = { source: "", navigations: 0 };
  await page.route(`**${file}`, (route) => {
    if (route.request().isNavigationRequest()) {
      fixture.navigations++;
      return route.abort();
    }
    return route.fulfill({ contentType: "text/html", body: fixture.source });
  });
  const preview = page.frameLocator('iframe[title="Artifact preview"]');
  const report = preview.frameLocator('iframe[title="presented-report.html"]');
  return { fixture, reportURL, viewer, preview, report };
}

test("resolves saved report links in the sandboxed viewer @phone", async ({
  page,
  baseURL,
}) => {
  const { fixture, reportURL, viewer, preview, report } = await mockSavedReport(
    page,
    baseURL,
  );
  await page.context().addCookies([
    {
      name: "preview_fixture",
      value: "present",
      url: reportURL.origin,
      httpOnly: true,
      sameSite: "Lax",
    },
  ]);
  const imageRequestOrigins: string[] = [];
  const imageCookies: string[] = [];
  await page.route("**/chart.svg", async (route) => {
    imageCookies.push((await route.request().allHeaders()).cookie ?? "");
    imageRequestOrigins.push(route.request().frame().url());
    return route.fulfill({
      contentType: "image/svg+xml",
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="16"/>',
    });
  });

  for (const [base, folder] of [
    ['<base href="figures/">', "figures/"],
    ['<base href="http://[">', "./"],
    ['<base target="_self">', "./"],
    ['<base href="">', "./"],
  ] as const) {
    fixture.source = `<!doctype html><html><head>
      <meta http-equiv="Content-Security-Policy" content="script-src 'none'">
      ${base}</head><body><h1>Weekly report</h1><a href="details.html">Read details</a>
      <img src="chart.svg" alt="Chart"><a href=" &#9;#summary&#10; ">Jump to summary</a>
      <script>document.documentElement.dataset.reportScript = "ran";</script>
      <div style="height:1600px"></div><h2 tabindex="-1" id="summary">Summary</h2></body></html>`;
    await page.goto(viewer);
    const frame = base === '<base href="">' ? report : preview;
    await expect(
      frame.getByRole("heading", { name: "Weekly report" }),
    ).toBeVisible();
    await expect(preview.owner()).toHaveAttribute(
      "sandbox",
      "allow-scripts allow-forms",
    );
    await expect(
      frame.getByRole("link", { name: "Read details" }),
    ).toHaveJSProperty(
      "href",
      new URL(folder + "details.html", reportURL).href,
    );
    const chart = frame.getByRole("img", { name: "Chart" });
    await expect(chart).toHaveJSProperty(
      "currentSrc",
      new URL(folder + "chart.svg", reportURL).href,
    );
    await expect(chart).toHaveJSProperty("naturalWidth", 32);
    await expect(frame.locator("html")).not.toHaveAttribute(
      "data-report-script",
      "ran",
    );
    if (base === '<base href="">') {
      await frame.getByRole("link", { name: "Jump to summary" }).press("Enter");
      const summary = frame.getByRole("heading", { name: "Summary" });
      await expect(summary).toBeInViewport();
      await expect(summary).toBeFocused();
    }
  }
  expect(imageRequestOrigins).toHaveLength(4);
  expect(
    imageRequestOrigins
      .slice(0, 3)
      .every((address) => address.startsWith("blob:")),
  ).toBe(true);
  expect(imageRequestOrigins[3]).toBe("about:srcdoc");
  expect(imageCookies.join(" ")).not.toContain("preview_fixture");
});

test("blocked report bases cannot fall back to workspace URLs @phone", async ({
  page,
  baseURL,
}) => {
  const { fixture, viewer, preview, report } = await mockSavedReport(
    page,
    baseURL,
  );
  const loads: string[] = [];
  await page.route("**/chart.svg", (route) => {
    loads.push(route.request().url());
    return route.abort();
  });
  for (const href of ["figures/", ""]) {
    fixture.source = `<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="base-uri 'none'">
      <base href="${href}"></head><body><h1>Restricted report</h1>
      <a href="#chart">Go to chart</a><img src="chart.svg" id="chart" alt="Chart"></body></html>`;
    await page.goto(viewer);
    const frame = href ? preview : report;
    const heading = frame.getByRole("heading", { name: "Restricted report" });
    await expect(heading).toBeVisible();
    expect(await heading.evaluate((el) => el.baseURI)).toMatch(/^blob:/);
    expect(await heading.evaluate(() => window.origin)).toBe("null");
  }
  expect(loads).toEqual([]);
});

test("an empty base keeps a headless report's section links local when scripts are disabled @phone", async ({
  page,
  baseURL,
}) => {
  const { fixture, reportURL, viewer, report } = await mockSavedReport(
    page,
    baseURL,
  );
  fixture.source = `<meta http-equiv="Content-Security-Policy" content="script-src 'none'">
    <base href=""><link rel="stylesheet" href="theme/main.css">
    <h1>Monthly report</h1>
    <a href=" &#x09;#details&#x0a; ">Jump to section</a>
    <a href="details.html">Open details</a>
    <script>document.documentElement.dataset.reportScript = "ran";</script>
    <div style="height:1500px"></div><h2 id="details">Report section</h2>`;
  await page.route(new URL("theme/main.css", reportURL).href, (route) =>
    route.fulfill({
      contentType: "text/css",
      body: '@import "colors.css";',
    }),
  );
  await page.route(new URL("theme/colors.css", reportURL).href, (route) =>
    route.fulfill({
      contentType: "text/css",
      body: "h1{color:rgb(1,2,3)}",
    }),
  );
  await page.goto(viewer);
  await expect(report.owner()).toHaveAttribute(
    "sandbox",
    "allow-scripts allow-forms",
  );
  await expect(report.locator("h1")).toHaveCSS("color", "rgb(1, 2, 3)");
  await expect(
    report.getByRole("link", { name: "Open details" }),
  ).toHaveJSProperty("href", new URL("details.html", reportURL).href);
  await report.getByRole("link", { name: "Jump to section" }).press("Enter");
  await expect(report.locator("h2:target")).toBeInViewport();
  await expect(report.locator("html")).not.toHaveAttribute(
    "data-report-script",
    "ran",
  );
  expect(fixture.navigations).toBe(0);
});

test("a chart link jumps to the report section without reloading the file @phone", async ({
  page,
  baseURL,
  isMobile,
}) => {
  const { fixture, viewer, report } = await mockSavedReport(page, baseURL);
  fixture.source = `<!doctype html><head>
    <meta http-equiv="Content-Security-Policy" content="script-src 'none'">
    <base href=""></head><body><h1>Monthly sales</h1>
    <svg width="240" height="100">
      <a href="#details" aria-label="Show totals">
        <rect width="140" height="64" fill="navy"/>
        <text x="8" y="34" fill="white">Show totals</text>
      </a>
    </svg>
    <div style="height:1500px"></div><h2 tabindex="-1" id="details">Totals</h2></body>`;
  await page.goto(viewer);
  const link = report.getByRole("link", { name: "Show totals" });
  await expect(link).toBeVisible();
  if (isMobile) await link.tap();
  else await link.press("Enter");
  const target = report.locator("h2:target");
  await expect(target).toBeInViewport();
  await expect(target).toBeFocused();
  expect(fixture.navigations).toBe(0);
});

test("a relative script loads before a later image policy or link target @phone", async ({
  page,
  baseURL,
}) => {
  const { fixture, viewer, preview, reportURL } = await mockSavedReport(
    page,
    baseURL,
  );
  await page.route(new URL("early.js", reportURL).href, (route) =>
    route.fulfill({
      contentType: "application/javascript",
      body: "document.documentElement.dataset.early = 'loaded'",
    }),
  );
  for (const target of ["", '<base target="_self">']) {
    fixture.source = `<!doctype html><head><script src="early.js"></script>
      <meta http-equiv="Content-Security-Policy" content="img-src 'none'">
      ${target}</head><body><h1>Quarterly totals</h1></body>`;
    await page.goto(viewer);
    await expect(preview.locator("html")).toHaveAttribute(
      "data-early",
      "loaded",
    );
    expect(await preview.locator("h1").evaluate(() => window.origin)).toBe(
      "null",
    );
  }
  expect(fixture.navigations).toBe(0);
});

test("restores the reading position when a report with section links refreshes @phone", async ({
  page,
  baseURL,
}) => {
  const { fixture, viewer, report } = await mockSavedReport(page, baseURL);
  fixture.source = `<!doctype html><html><head><base href=""></head><body>
   <h1>First edition</h1><a href="#section">Go to details</a>
   <div style="height:1500px"></div><h2 id="section">Details</h2>
   <button>Print details</button>
   <div style="height:1600px"></div><p>End of report</p>
 </body></html>`;
  await page.goto(viewer);
  await report.getByRole("link", { name: "Go to details" }).press("Enter");
  await expect(report.locator("h2:target")).toBeInViewport();
  await page.keyboard.press("Tab");
  await expect(
    report.getByRole("button", { name: "Print details" }),
  ).toBeFocused();
  await page.keyboard.press("End");
  const bottom = report.getByText("End of report");
  await expect(bottom).toBeInViewport();
  fixture.source = fixture.source.replace("First edition", "Second edition");
  await page.evaluate(() =>
    window.dispatchEvent(new Event("visibilitychange")),
  );
  await expect(
    report.getByRole("heading", { name: "Second edition" }),
  ).toBeAttached();
  await expect(bottom).toBeInViewport();
});
