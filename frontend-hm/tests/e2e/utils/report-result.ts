import { readFileSync } from "node:fs";

import { expect, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./mock-api";

export const REPORT_THREAD = "00000000-0000-0000-0000-000000004231";
export const REPORT_TITLE = "Monthly dispatch summary";
const directory = "/mnt/user-data/outputs/dispatch";
export const REPORT_PATH = `${directory}/dispatch.view.json`;
export const REPORT_FILES = [
  "dispatch.pdf",
  "dispatch.docx",
  "dispatch.xlsx",
].map((name) => `${directory}/${name}`);
export const REPORT_LABELS = [
  "PDF report",
  "Editable Word report",
  "Excel workbook",
] as const;
export const REPORT_WORKING = [
  "schedule.png",
  "carriers.png",
  "totals.json",
  "check-log.txt",
].map((name) => `${directory}/${name}`);
const publicationRevision = "e".repeat(64);
const rasters = ["schedule.png", "carriers.png"].map((name) =>
  readFileSync(
    new URL(`../../fixtures/report-results/${name}`, import.meta.url),
  ),
);

const question = {
  type: "human",
  id: "report-question",
  content: "Please check this month’s dispatch schedule.",
  additional_kwargs: {
    files: [
      {
        filename: "dispatch-register-march.csv",
        size: 2600,
        path: "/mnt/user-data/uploads/dispatch-register-march.csv",
        status: "uploaded",
      },
    ],
  },
};
const shortAnswer =
  "I’ve put the dispatch summary together. Check the two routes with late collections before you send it on.";
const longAnswer = `${shortAnswer}\n\n${[
  "The items were checked against the business dates in the attached delivery register.",
  "Eight of the confirmed deliveries moved to a later collection slot, which changed the time available for the intended route.",
  "The remaining deliveries can be sent on the schedule shown. Keep the source export if you need to reconcile the pickup dates later.",
  "The complete list includes the number of items, promised collection, delivery date and carrier code for every route.",
].join("\n\n")}`;
export const reportViewFixture = (count: number) => ({
  format: "hartmesh.artifact-view",
  version: 1,
  title: REPORT_TITLE,
  subtitle: "Dispatch team · March 2026",
  destination: { collection: "Dispatch summaries" },
  blocks: [
    {
      type: "facts",
      items: [
        { label: "Orders", value: "148", detail: "+6 since February" },
        { label: "Dispatched", value: "136", detail: "92% of orders" },
        { label: "In transit", value: "22" },
        { label: "Delayed", value: "8" },
        { label: "On time", value: "84%" },
      ],
    },
    {
      type: "notice",
      heading: "Checks",
      tone: "neutral",
      text: "The order count matches the delivery register. Check the delayed collections before using these figures.",
      attribution: "Checked during preparation.",
    },
    {
      type: "notice",
      tone: "positive",
      text: "Every dispatch has a carrier code.",
      attribution: "Checked during preparation.",
    },
    {
      type: "notice",
      tone: "warning",
      text: "Two collection routes have delays.",
      attribution: "Checked during preparation.",
    },
    {
      type: "notice",
      tone: "negative",
      text: "One collection date was left blank.",
      attribution: "Checked during preparation.",
    },
    {
      type: "text",
      heading: "Summary",
      paragraphs: [
        "The available routes cover most orders. Confirm the remaining collection dates before finalizing the schedule.",
      ],
    },
    {
      type: "table",
      heading: "Dispatches by route",
      columns: [
        "Route",
        "Orders",
        "Loaded",
        "In transit",
        "Collection date",
        "Carrier reference",
      ].map((label) => ({ label })),
      rows: [
        ["Northern deliveries", "56", "52", "4", "Monday", "N-218"],
        ["West delivery route", "38", "34", "4", "Tuesday", "W-615"],
        ["City distribution", "54", "50", "4", "Friday", "C-751"],
      ],
      footer: ["Total", "148", "136", "12", "—", "—"],
    },
    {
      type: "image",
      heading: "Collections by route",
      path: "schedule.png",
      alt: "Collections by route chart",
    },
    {
      type: "image",
      heading: "Carriers in use",
      path: "carriers.png",
      alt: "Carriers in use chart",
    },
    {
      type: "text",
      heading: "Next actions",
      paragraphs: [
        "Confirm the pickup dates for the remaining orders, then distribute the selected files.",
      ],
    },
  ],
  exports: REPORT_FILES.slice(0, count).map((path, index) => ({
    path: path.split("/").at(-1),
    label: REPORT_LABELS[index],
  })),
});

export async function prepareReport(
  page: Page,
  options: {
    count?: number;
    ordinary?: boolean;
    longReply?: boolean;
    runtime?: boolean;
    holdView?: Promise<void>;
    holdChecks?: Promise<void>;
    holdSave?: Promise<void>;
    body?: string;
    exportStatus?: (path: string, probe: boolean) => number;
    saveStatus?: (path: string) => number;
    imageMissing?: number;
  } = {},
) {
  const exports = REPORT_FILES.slice(0, options.count ?? 3);
  const presented = options.ordinary ? exports : [REPORT_PATH, ...exports];
  const runtime = options.runtime === false ? [] : REPORT_WORKING;
  const reads = {
    views: 0,
    probes: [] as string[],
    downloads: [] as string[],
    saved: [] as string[],
    published: [] as string[],
    removed: [] as string[],
  };
  const response = {
    type: "ai",
    id: "report-reply",
    content: options.longReply ? longAnswer : shortAnswer,
    additional_kwargs: { presented_files: runtime, presented_by: "runtime" },
  };
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: REPORT_THREAD,
        title: "Dispatch schedule",
        artifacts: [...presented, ...runtime],
        messages: [
          question,
          {
            type: "ai",
            id: "report-outputs",
            content: "",
            tool_calls: [
              {
                id: "report-present",
                name: "present_files",
                args: { filepaths: presented },
              },
            ],
          },
          {
            type: "tool",
            id: "report-output-result",
            tool_call_id: "report-present",
            name: "present_files",
            content: "Files ready.",
            additional_kwargs: { presented_files: presented },
          },
          response,
        ],
      },
    ],
  });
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
  const artifactURL = (path: string) =>
    `**/api/threads/${REPORT_THREAD}/artifacts${path}*`;
  await page.route(artifactURL(REPORT_PATH), async (route) => {
    reads.views++;
    await options.holdView;
    return route.fulfill({
      contentType: "application/json",
      headers: { ETag: `"${"b".repeat(64)}"` },
      body: options.body ?? JSON.stringify(reportViewFixture(exports.length)),
    });
  });
  for (const path of exports) {
    await page.route(artifactURL(path), async (route) => {
      const probe = route.request().headers().range === "bytes=0-0";
      (probe ? reads.probes : reads.downloads).push(path);
      if (probe) await options.holdChecks;
      const status = options.exportStatus?.(path, probe) ?? (probe ? 206 : 200);
      return route.fulfill({
        status,
        contentType: "application/octet-stream",
        headers:
          status === 206 ? { "Content-Range": "bytes 0-0/16" } : undefined,
        body: probe ? "d" : `Dispatch document ${path}`,
      });
    });
  }
  for (const [index, raster] of rasters.entries()) {
    await page.route(artifactURL(REPORT_WORKING[index]!), (route) =>
      route.fulfill(
        options.imageMissing === index
          ? { status: 404 }
          : { status: 200, contentType: "image/png", body: raster },
      ),
    );
  }
  await page.route(`**/api/threads/${REPORT_THREAD}/files`, async (route) => {
    const request = route.request().postDataJSON() as {
      path: string;
      folder?: string;
    };
    reads.saved.push(request.path);
    await options.holdSave;
    const status = options.saveStatus?.(request.path) ?? 200;
    const name = request.path.split("/").at(-1)!;
    if (status >= 400)
      return route.fulfill({
        status,
        json: { detail: "Could not save this file" },
      });
    return route.fulfill({
      json: {
        name,
        path: request.folder ? `${request.folder}/${name}` : name,
        size: 12,
        modified: 1,
      },
    });
  });
  await page.route("**/api/shared/publish", (route) => {
    const request = route.request().postDataJSON() as {
      path: string;
      folder?: string;
    };
    const name = request.path.split("/").at(-1)!;
    reads.published.push(request.path);
    const number = REPORT_FILES.indexOf(request.path) + 1;
    return route.fulfill({
      status: 201,
      json: {
        name,
        path: `${request.folder}/${name}`,
        size: 12,
        modified: 1,
        can_remove: true,
        published_by: "Example user",
        published_at: "2026-11-25T08:00:00Z",
        from_thread_id: REPORT_THREAD,
        publication_id: `00000000-0000-0000-0000-00000000424${number}`,
        revision: publicationRevision,
      },
    });
  });
  await page.route("**/api/file-browser/v1/shared/remove", (route) => {
    const request = route.request().postDataJSON() as { path: string };
    reads.removed.push(request.path);
    return route.fulfill({ status: 204 });
  });
  await page.goto(`/workspace/chats/${REPORT_THREAD}`);
  return reads;
}

export const reportCard = (page: Page) =>
  page.getByRole("button", {
    name: new RegExp(`^Open ${REPORT_TITLE}, report`),
  });
export const reportPane = (page: Page) =>
  page.getByTestId("returned-file-view");
export const closeReportPane = (page: Page) =>
  reportPane(page)
    .getByRole("button", { name: /^(Back to the conversation|Close)$/ })
    .click();
export const reportFooter = (page: Page) =>
  reportPane(page).getByTestId("returned-file-actions");

export async function openReport(page: Page) {
  await reportCard(page).click();
  await expect(reportPane(page)).toBeVisible();
}

export async function reportDialog(
  page: Page,
  name: "Download" | "Save to My files" | "More" | "Share with everyone…",
) {
  await reportFooter(page)
    .getByRole("button", {
      name: name === "Share with everyone…" ? "More" : name,
      exact: true,
    })
    .click();
  if (name === "Share with everyone…")
    await page.getByRole("button", { name: /^Share with everyone…/ }).click();
  return page
    .getByRole("dialog", {
      name: name === "More" ? REPORT_TITLE : name.replace("…", ""),
      exact: true,
    })
    .last();
}
