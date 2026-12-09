import type { Page, Route } from "@playwright/test";

import { mockLangGraphAPI } from "./mock-api";
import {
  REPORT_LABELS,
  REPORT_THREAD,
  REPORT_TITLE,
  reportViewFixture,
} from "./report-result";

const root = "/mnt/user-data/outputs/dispatch";
const names = ["dispatch.pdf", "dispatch.docx", "dispatch.xlsx"];
export const draft = (folder: string, number: number) => ({
  number,
  path: `${root}/${folder}/dispatch.view.json`,
  files: names.map((name) => `${root}/${folder}/${name}`),
});
export const firstDraft = draft("initial", 1);
export const secondDraft = draft("updated", 2);
export const repeatedDraft = draft("more-formats", 1);
export const withheldTitle = "July dispatch summary";
export const withheldReason =
  "Two dates disagree with the totals in the register.";

function turn(id: number, listed: string[], failed: boolean, repeated = false) {
  return [
    {
      id: `question-${id}`,
      type: "human",
      content:
        id === 0
          ? "Summarize the dispatch records."
          : repeated
            ? "Can I have the same figures in more formats?"
            : "Leave out cancelled dispatches.",
      ...(id === 0 && {
        additional_kwargs: {
          files: [
            {
              filename: "dispatch-register-march.csv",
              path: "/mnt/user-data/uploads/dispatch-register-march.csv",
              status: "uploaded",
              size: 2600,
            },
          ],
        },
      }),
    },
    {
      id: `call-${id}`,
      type: "ai",
      content: "",
      tool_calls: [
        {
          id: `export-${id}`,
          name: "bash",
          args: {
            command: "prepare-report",
            description: "Checking dispatch records",
          },
        },
      ],
    },
    {
      id: `output-${id}`,
      type: "tool",
      name: "bash",
      tool_call_id: `export-${id}`,
      status: failed ? "error" : "success",
      content: failed
        ? "The totals check needs attention."
        : "Prepared the report.",
      additional_kwargs: { presented_files: listed },
    },
    {
      id: `reply-${id}`,
      type: "ai",
      content: failed
        ? "The totals disagree. Export the dispatch register again and attach it so I can repeat the checks."
        : repeated
          ? "The figures are unchanged. Here they are in the other formats."
          : id === 0
            ? "I checked 148 dispatches against the register. Two routes need a closer look."
            : "I removed the cancelled dispatches. The totals for the remaining 136 orders match the register. This is draft 2. The earlier figures are still available.",
    },
  ];
}

export async function prepareDrafts(
  page: Page,
  {
    drafts = [firstDraft, secondDraft],
    withheld = false,
    failedWithheld = false,
    sharedResponse,
  }: {
    drafts?: ReturnType<typeof draft>[];
    withheld?: boolean;
    failedWithheld?: boolean;
    sharedResponse?: (route: Route, rows: unknown[]) => Promise<void>;
  } = {},
) {
  const withheldPath = `${root}/unconfirmed/dispatch.view.json`;
  const artifactFiles = drafts.flatMap(({ path, files }) => [path, ...files]);
  const messages = drafts.flatMap(({ path, files, number }, index) =>
    turn(
      index,
      [path, ...files],
      false,
      index > 0 && number === drafts[index - 1]?.number,
    ),
  );
  if (withheld) {
    artifactFiles.push(withheldPath);
    messages.push(...turn(drafts.length, [withheldPath], failedWithheld));
  }
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: REPORT_THREAD,
        title: "Dispatch schedule",
        artifacts: artifactFiles,
        messages,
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
  const artifact = (path: string) =>
    `**/api/threads/${REPORT_THREAD}/artifacts${path}*`;
  for (const draft of drafts) {
    await page.route(artifact(draft.path), (route) =>
      route.fulfill({
        json: {
          ...reportViewFixture(3),
          version: 2,
          revision: { series: "dispatch", number: draft.number },
          blocks: reportViewFixture(3).blocks.filter(
            ({ type }) => type !== "image",
          ),
          exports: draft.files.map((path, index) => ({
            path: path.split("/").at(-1),
            label: REPORT_LABELS[index],
          })),
        },
        headers: { ETag: '"' + "b".repeat(64) + '"' },
      }),
    );
    for (const path of draft.files)
      await page.route(artifact(path), (route) => {
        const probe = route.request().headers().range === "bytes=0-0";
        return route.fulfill({
          status: probe ? 206 : 200,
          contentType: "application/octet-stream",
          headers: probe ? { "Content-Range": "bytes 0-0/12" } : undefined,
          body: probe ? "d" : path,
        });
      });
  }
  if (withheld) {
    await page.route(artifact(withheldPath), (route) =>
      route.fulfill({
        json: {
          format: "hartmesh.artifact-view",
          version: 2,
          title: withheldTitle,
          subtitle: "Dispatch team · July 2026",
          outcome: "withheld",
          revision: { series: "dispatch", number: 10 },
          blocks: [
            {
              type: "notice",
              heading: "Checks",
              tone: "negative",
              text: withheldReason,
            },
            {
              type: "notice",
              tone: "positive",
              text: "Every row has a dispatch number.",
            },
          ],
          exports: [],
        },
        headers: { ETag: '"' + "c".repeat(64) + '"' },
      }),
    );
  }

  const filesShared = new Map<string, Record<string, unknown>>();
  const saved: string[] = [];
  const removed: string[] = [];
  await page.route(`**/api/threads/${REPORT_THREAD}/shared-files`, (route) => {
    const files = [...filesShared].map(([path, publication]) => ({
      path,
      publication,
    }));
    return sharedResponse
      ? sharedResponse(route, files)
      : route.fulfill({ json: { files } });
  });
  await page.route("**/api/shared/publish", (route) => {
    const request = route.request().postDataJSON() as {
      path: string;
      folder?: string;
    };
    const name = request.path.split("/").at(-1)!;
    const publication = {
      path: `${request.folder}/${name}`,
      name,
      publication_id: `publication-${filesShared.size + 1}`,
      revision: "e".repeat(64),
      can_remove: true,
      published_at: "2026-11-26T11:25:00Z",
    };
    filesShared.set(request.path, publication);
    return route.fulfill({ status: 201, json: publication });
  });
  await page.route("**/api/file-browser/v1/shared/remove", (route) => {
    const request = route.request().postDataJSON() as {
      expected_publication_id: string;
    };
    for (const [path, publication] of filesShared) {
      if (publication.publication_id === request.expected_publication_id) {
        filesShared.delete(path);
        removed.push(path);
      }
    }
    return route.fulfill({ status: 204 });
  });
  await page.route(`**/api/threads/${REPORT_THREAD}/files`, (route) => {
    const request = route.request().postDataJSON() as { path: string };
    saved.push(request.path);
    const name = request.path.split("/").at(-1)!;
    return route.fulfill({
      json: { name, path: "Dispatch summaries/" + name },
    });
  });

  await page.goto(`/workspace/chats/${REPORT_THREAD}`);
  return { filesShared, saved, removed };
}

export const draftCard = (page: Page, number: number) =>
  page.getByRole("button", {
    name: new RegExp(`Open ${REPORT_TITLE}, report, draft ${number},`),
  });
