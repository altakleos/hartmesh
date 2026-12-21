import { createHash } from "node:crypto";

import { expect, test, type Page } from "@playwright/test";

import {
  handleRunStream,
  mockLangGraphAPI,
  MOCK_THREAD_ID,
  visibleRunInputMessages,
  runStreamThreadId,
} from "./utils/mock-api";

const filepath = "/mnt/user-data/outputs/selection-report.md";
const original =
  "# Quarterly report\n\nKeep the introduction.\n\nRevenue rose by 20 percent.\n\nKeep the conclusion.\n";
const revision = createHash("sha256").update(original).digest("hex");
const selected = "Revenue rose by 20 percent.";

async function setup(page: Page, source = original, preview?: string) {
  const api = mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Quarterly report",
        artifacts: [filepath],
        messages: [
          {
            type: "human",
            id: "question",
            content: "Write a quarterly report",
          },
          {
            type: "ai",
            id: "report",
            content: "",
            tool_calls: [
              {
                id: "present",
                name: "present_files",
                args: { filepaths: [filepath] },
              },
            ],
          },
          {
            type: "ai",
            id: "report-answer",
            content: "The report is ready.",
          },
        ],
      },
    ],
  });
  const writes: unknown[] = [];
  await page.route(
    `**/api/threads/${MOCK_THREAD_ID}/artifacts/mnt/user-data/outputs/selection-report.md`,
    async (route) => {
      if (route.request().method() === "PUT") {
        const body = route.request().postDataJSON() as { content: string };
        writes.push(body);
        source = body.content;
        return route.fulfill({
          json: {
            path: filepath,
            sha256: createHash("sha256").update(source).digest("hex"),
            size: source.length,
          },
        });
      }
      const partial =
        preview !== undefined && !!route.request().headers().range;
      return route.fulfill({
        status: partial ? 206 : 200,
        contentType: "text/markdown",
        headers: {
          ETag: `"${createHash("sha256").update(source).digest("hex")}"`,
          ...(partial
            ? {
                "Content-Range": `bytes 0-${preview.length - 1}/${source.length}`,
              }
            : {}),
        },
        body: partial ? preview : source,
      });
    },
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await page.getByText("selection-report.md", { exact: true }).first().click();
  await expect(page.getByTestId("artifact-markdown-preview")).toContainText(
    "Quarterly report",
  );
  return { writes, api };
}

async function select(page: Page, text: string, occurrence = 0) {
  await page.getByTestId("artifact-markdown-preview").evaluate(
    (root, { text, occurrence }) => {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      let node: Node | null;
      let count = 0;
      while ((node = walker.nextNode())) {
        const start = (node.textContent ?? "").indexOf(text);
        if (start < 0 || count++ !== occurrence) continue;
        const range = document.createRange();
        range.setStart(node, start);
        range.setEnd(node, start + text.length);
        window.getSelection()?.removeAllRanges();
        window.getSelection()?.addRange(range);
        node.parentElement!.dispatchEvent(
          new MouseEvent("mouseup", { bubbles: true }),
        );
        return;
      }
      throw new Error("Selection text not found");
    },
    { text, occurrence },
  );
  await expect(page.getByTestId("artifact-selection-toolbar")).toBeVisible();
}

test("artifact quotes retain the selected source line in the conversation", async ({
  page,
}, testInfo) => {
  const { writes } = await setup(page);
  await select(page, selected);
  await page.screenshot({
    path: testInfo.outputPath("artifact-selection-entry.png"),
    fullPage: true,
  });
  await page
    .getByTestId("artifact-selection-toolbar")
    .getByRole("button", { name: "Add to conversation" })
    .click();
  const composer = page.getByPlaceholder("Type your message");
  const form = composer.locator("xpath=ancestor::form");
  await expect(form).toContainText("selected text fragment");
  let submitted: unknown;
  await page.route("**/api/langgraph/threads/*/runs/stream", (route) => {
    submitted = route.request().postDataJSON();
    return handleRunStream(route);
  });
  await composer.fill("Explain this figure");
  await form.getByRole("button", { name: "Send", exact: true }).click();
  await expect
    .poll(() => JSON.stringify(submitted))
    .toContain(`${filepath}:L5-L5`);
  expect(JSON.stringify(submitted)).toContain(selected);
  expect(writes).toHaveLength(0);
});

test("resending an earlier question in a side chat leaves the rewrite alone", async ({
  page,
}) => {
  const { writes, api } = await setup(page);
  const text = "What day is the meeting?";
  const history: unknown[] = [
    {
      type: "human",
      id: "ask",
      content: text,
      additional_kwargs: { sidecar_visible_message: true },
    },
    {
      type: "ai",
      id: "miss",
      content: "Unavailable",
      additional_kwargs: { error_type: "model_failure" },
    },
  ];
  let submitted: unknown;
  await page.route("**/runs/resend/prepare", (route) =>
    route.fulfill({ json: { text, files: [], knowledge_scope: null } }),
  );
  await page.route("**/api/langgraph/threads/*/runs/stream", (route) => {
    const id = runStreamThreadId(route);
    const editing = history.length === 2;
    const answer = editing
      ? { type: "ai", id: "rewrite", content: "Sales grew by a fifth." }
      : { type: "ai", id: "weekday", content: "Thursday." };
    if (!editing) {
      const body = route.request().postDataJSON() as { input: unknown };
      submitted = body.input;
    }
    history.push(...visibleRunInputMessages(route));
    const before = [...history];
    history.push(answer);
    api.upsertThread({
      ...api.getThread(id),
      thread_id: id,
      messages: [...history],
    });
    return handleRunStream(route, {}, before, { responseMessage: answer });
  });
  await select(page, selected);
  await page
    .getByTestId("artifact-selection-toolbar")
    .getByRole("button", { name: "Rewrite selection" })
    .click();
  const panel = page.getByTestId("sidecar-panel");
  const composer = panel.getByPlaceholder(/deeper follow-up/i);
  await composer.fill("Use fewer words");
  await panel
    .getByRole("button", { name: "Rewrite selection", exact: true })
    .click();
  const review = panel.getByRole("button", { name: "Review replacement" });
  await expect(review).toBeEnabled();
  await composer.fill("Unsaved draft");
  await panel.getByRole("button", { name: "Send again", exact: true }).click();
  await expect(panel.getByText("Thursday.")).toBeVisible();
  await expect(review).toBeDisabled();
  expect(submitted).toEqual({
    messages: [
      {
        type: "human",
        content: [{ type: "text", text }],
        additional_kwargs: {
          sidecar_visible_message: true,
          resend_of: "miss",
          knowledge_scope: null,
        },
      },
    ],
  });
  await expect(composer).toHaveValue("Unsaved draft");
  expect(writes).toHaveLength(0);
});

test("rewriting changes only the selection after review, then uses revision-checked Save", async ({
  page,
}, testInfo) => {
  const { writes, api } = await setup(page);
  let submitted: unknown;
  await page.route("**/api/langgraph/threads/*/runs/stream", (route) => {
    submitted = route.request().postDataJSON();
    const answer = {
      type: "ai",
      id: "rewrite-answer",
      content: "Revenue increased by one fifth.",
    };
    const id = runStreamThreadId(route);
    const inputs = visibleRunInputMessages(route);
    api.upsertThread({
      ...api.getThread(id),
      thread_id: id,
      messages: [...inputs, answer],
    });
    return handleRunStream(route, {}, inputs, { responseMessage: answer });
  });
  await select(page, selected);
  await page
    .getByTestId("artifact-selection-toolbar")
    .getByRole("button", { name: "Rewrite selection" })
    .click();
  const review = page.getByTestId("artifact-rewrite-review");
  await expect(review).toContainText(`${filepath}:L5-L5`);
  await expect(
    review.getByRole("button", { name: "Review replacement" }),
  ).toBeDisabled();
  const composer = page.getByPlaceholder(/deeper follow-up/i);
  await composer.fill("Make the wording simpler");
  await composer
    .locator("xpath=ancestor::form")
    .getByRole("button", { name: "Rewrite selection", exact: true })
    .click();
  await expect(
    review.getByRole("button", { name: "Review replacement" }),
  ).toBeEnabled();
  expect(JSON.stringify(submitted)).toContain("artifact_selection_edit");
  expect(JSON.stringify(submitted)).toContain(selected);
  expect(writes).toHaveLength(0);
  await review.getByRole("button", { name: "Review replacement" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Selected passage")).toHaveValue(selected);
  await expect(dialog.getByLabel("Replacement", { exact: true })).toHaveValue(
    "Revenue increased by one fifth.",
  );
  await expect(dialog).toHaveCSS("opacity", "1");
  await page.screenshot({
    path: testInfo.outputPath("artifact-rewrite-review.png"),
    fullPage: true,
  });
  await dialog.getByRole("button", { name: "Apply to draft" }).click();
  await expect(page.locator("#artifacts .cm-content")).toContainText(
    "Revenue increased by one fifth.",
  );
  expect(writes).toHaveLength(0);
  await page
    .locator("#artifacts")
    .getByRole("button", { name: "Save", exact: true })
    .click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toEqual({
    content: original.replace(selected, "Revenue increased by one fifth."),
    expected_sha256: revision,
  });
});

test("repeated paragraphs use source offsets of the selected occurrence", async ({
  page,
}) => {
  await setup(page, original + "\n" + selected + "\n");
  await select(page, selected, 1);
  await page
    .getByTestId("artifact-selection-toolbar")
    .getByRole("button", { name: "Rewrite selection" })
    .click();
  await expect(page.getByTestId("artifact-rewrite-review")).toContainText(
    `${filepath}:L9-L9`,
  );
});

test("source editor selections carry exact offsets and line ranges", async ({
  page,
}) => {
  await setup(page);
  await page.getByRole("button", { name: "More for this file" }).click();
  await page.getByRole("button", { name: "View source", exact: true }).click();
  const editor = page.locator("#artifacts .cm-content");
  await editor.click();
  await editor.press("x");
  await expect(editor).not.toContainText("x");
  await editor.press("ControlOrMeta+a");
  await page
    .getByTestId("artifact-selection-toolbar")
    .getByRole("button", { name: "Rewrite selection" })
    .click();
  await expect(page.getByTestId("artifact-rewrite-review")).toContainText(
    `${filepath}:L1-L7`,
  );
});

test("formatted text can be quoted without guessing a replacement span", async ({
  page,
}) => {
  await setup(
    page,
    original.replace(selected, "Revenue rose by **20 percent**."),
  );
  await page
    .getByTestId("artifact-markdown-preview")
    .locator("p")
    .filter({ hasText: selected })
    .evaluate((paragraph) => {
      const range = document.createRange();
      range.selectNodeContents(paragraph);
      window.getSelection()?.removeAllRanges();
      window.getSelection()?.addRange(range);
      paragraph.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    });
  const toolbar = page.getByTestId("artifact-selection-toolbar");
  await expect(
    toolbar.getByRole("button", { name: "Rewrite selection" }),
  ).toBeDisabled();
  await toolbar.getByRole("button", { name: "Ask in side chat" }).click();
  await expect(page.getByPlaceholder(/deeper follow-up/i)).toBeVisible();
  await expect(page.getByTestId("sidecar-reference-attachment")).toContainText(
    "1 selected text fragment",
  );
});

test("the source editor quotes the exact text after a CRLF", async ({
  page,
}) => {
  await setup(page, "# Quarterly report\r\n\r\nTarget paragraph\r\n");
  let submitted: unknown;
  await page.route("**/api/langgraph/threads/*/runs/stream", (route) => {
    submitted = route.request().postDataJSON();
    return handleRunStream(route);
  });
  await page.getByRole("button", { name: "More for this file" }).click();
  await page.getByRole("button", { name: "View source", exact: true }).click();
  const editor = page.locator("#artifacts .cm-content");
  await editor.getByText("Target paragraph", { exact: true }).dblclick({
    position: { x: 12, y: 8 },
  });
  expect(await page.evaluate(() => window.getSelection()?.toString())).toBe(
    "Target",
  );
  await page
    .getByTestId("artifact-selection-toolbar")
    .getByRole("button", { name: "Rewrite selection" })
    .click();
  const review = page.getByTestId("artifact-rewrite-review");
  await expect(review).toContainText(`${filepath}:L3-L3`);
  const composer = page.getByPlaceholder(/deeper follow-up/i);
  await composer.fill("Update this word");
  await composer
    .locator("xpath=ancestor::form")
    .getByRole("button", { name: "Rewrite selection", exact: true })
    .click();
  await expect.poll(() => JSON.stringify(submitted)).toContain("Target");
});

test("a rendered link label cannot match the hidden URL for rewriting", async ({
  page,
}) => {
  await setup(page, original.replace(selected, "[Budg&#101;t](/files/Budget)"));
  await select(page, "Budget");
  const toolbar = page.getByTestId("artifact-selection-toolbar");
  await expect(
    toolbar.getByRole("button", { name: "Rewrite selection" }),
  ).toBeDisabled();
  await expect(
    toolbar.getByRole("button", { name: "Ask in side chat" }),
  ).toBeEnabled();
});

test("a regular send while a rewrite is pending stays a question", async ({
  page,
}) => {
  await setup(page);
  let submitted: unknown;
  await page.route("**/api/langgraph/threads/*/runs/stream", (route) => {
    submitted = route.request().postDataJSON();
    return handleRunStream(route);
  });
  await select(page, selected);
  await page
    .getByTestId("artifact-selection-toolbar")
    .getByRole("button", { name: "Rewrite selection" })
    .click();
  const composer = page.getByPlaceholder(/deeper follow-up/i);
  await composer.fill("What does this section mean?");
  await composer.press("Enter");
  await expect
    .poll(() => JSON.stringify(submitted))
    .toContain("What does this section mean?");
  expect(JSON.stringify(submitted)).toContain(selected);
  expect(JSON.stringify(submitted)).not.toContain("artifact_selection_edit");
  expect(JSON.stringify(submitted)).not.toContain(
    "Rewrite only the first referenced passage",
  );
  await expect(page.getByTestId("artifact-rewrite-review")).toBeHidden();
});

test("a rewrite can start when crypto.randomUUID is unavailable", async ({
  page,
}) => {
  await page.addInitScript(() => {
    // Match the Web Crypto API surface on non-loopback HTTP origins.
    Object.defineProperty(Crypto.prototype, "randomUUID", { value: undefined });
  });
  await setup(page);
  expect(await page.evaluate(() => typeof crypto.randomUUID)).toBe("undefined");
  await select(page, selected);
  await page
    .getByTestId("artifact-selection-toolbar")
    .getByRole("button", { name: "Rewrite selection" })
    .click();
  await expect(page.getByTestId("artifact-rewrite-review")).toContainText(
    `${filepath}:L5-L5`,
  );
});

test("clearing the target quote cancels the pending rewrite", async ({
  page,
}) => {
  await setup(page);
  let submitted: unknown;
  await page.route("**/api/langgraph/threads/*/runs/stream", (route) => {
    submitted = route.request().postDataJSON();
    return handleRunStream(route);
  });
  await select(page, selected);
  await page
    .getByTestId("artifact-selection-toolbar")
    .getByRole("button", { name: "Rewrite selection" })
    .click();
  const panel = page.getByTestId("sidecar-panel");
  await panel
    .getByRole("button", { name: "Clear selected references" })
    .click();
  await expect(panel.getByTestId("sidecar-reference-attachment")).toBeHidden();
  await expect(panel.getByTestId("artifact-rewrite-review")).toBeHidden();
  await expect(
    panel.getByRole("button", { name: "Rewrite selection" }),
  ).toBeHidden();
  await expect(
    panel.getByRole("button", { name: "Send", exact: true }),
  ).toBeDisabled();
  expect(submitted).toBeUndefined();
});

for (const discard of ["close draft", "delete thread"] as const) {
  test(`ordinary side-chat questions omit a discarded rewrite after ${discard}`, async ({
    page,
  }) => {
    await setup(page);
    let submitted: unknown;
    await page.route("**/api/langgraph/threads/*/runs/stream", (route) => {
      submitted = route.request().postDataJSON();
      return handleRunStream(route);
    });
    await select(page, selected);
    await page
      .getByTestId("artifact-selection-toolbar")
      .getByRole("button", { name: "Rewrite selection" })
      .click();
    const composer = page.getByPlaceholder(/deeper follow-up/i);
    const submit = async (text: string, button = "Send") => {
      await composer.fill(text);
      await composer
        .locator("xpath=ancestor::form")
        .getByRole("button", { name: button, exact: true })
        .click();
    };
    if (discard === "delete thread") {
      await submit("Rewrite this line", "Rewrite selection");
      await expect
        .poll(() => JSON.stringify(submitted))
        .toContain("artifact_selection_edit");
      await page.getByTestId("sidecar-delete-button").click();
      await page.getByTestId("sidecar-delete-confirm-button").click();
    } else {
      await page.getByTestId("sidecar-close-button").click();
    }
    await expect(page.getByTestId("sidecar-panel")).toBeHidden();
    await page
      .getByText("The report is ready.", { exact: true })
      .evaluate((paragraph) => {
        const range = document.createRange();
        range.selectNodeContents(paragraph);
        window.getSelection()?.removeAllRanges();
        window.getSelection()?.addRange(range);
        paragraph.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
      });
    await page
      .locator("[data-sidecar-selection-toolbar]")
      .getByRole("button", { name: "Ask in side chat" })
      .click();
    await submit("Explain the report");
    await expect
      .poll(() => JSON.stringify(submitted))
      .toContain("Explain the report");
    expect(JSON.stringify(submitted)).not.toContain("artifact_selection_edit");
    expect(JSON.stringify(submitted)).not.toContain(selected);
  });
}

test("a partial response can be quoted and only the full revision opens a rewrite", async ({
  page,
}) => {
  const preview = original.slice(0, original.indexOf("Keep the conclusion."));
  await setup(page, original, preview);
  await select(page, selected);
  const toolbar = page.getByTestId("artifact-selection-toolbar");
  await expect(
    toolbar.getByRole("button", { name: "Add to conversation" }),
  ).toBeVisible();
  await expect(
    toolbar.getByRole("button", { name: "Rewrite selection" }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Load full file" }).click();
  await expect(page.getByTestId("artifact-markdown-preview")).toContainText(
    "Keep the conclusion.",
  );
  await select(page, selected);
  await toolbar.getByRole("button", { name: "Rewrite selection" }).click();
  await expect(page.getByTestId("artifact-rewrite-review")).toContainText(
    `${filepath}:L5-L5`,
  );
});

test("cancelling a rewrite during side-chat creation prevents a late run", async ({
  page,
}) => {
  await setup(page);
  let releaseCreate!: () => void;
  const gate = new Promise<void>((resolve) => {
    releaseCreate = resolve;
  });
  const creates: string[] = [];
  const submitted: string[] = [];
  await page.route("**/api/threads", async (route) => {
    if (route.request().method() === "POST") {
      creates.push(route.request().url());
      await gate;
    }
    await route.fallback();
  });
  await page.route("**/api/langgraph/threads/*/runs/stream", (route) => {
    submitted.push(route.request().postData() ?? "");
    return handleRunStream(route);
  });
  try {
    await select(page, selected);
    await page
      .getByTestId("artifact-selection-toolbar")
      .getByRole("button", { name: "Rewrite selection" })
      .click();
    const composer = page.getByPlaceholder(/deeper follow-up/i);
    await composer.fill("Discarded rewrite instructions");
    await composer
      .locator("xpath=ancestor::form")
      .getByRole("button", { name: "Rewrite selection", exact: true })
      .click();
    await expect.poll(() => creates.length).toBe(1);
    await page
      .getByTestId("artifact-rewrite-review")
      .getByRole("button", { name: "Cancel", exact: true })
      .click();
    const response = page.waitForResponse(
      (reply) =>
        reply.request().method() === "POST" &&
        new URL(reply.url()).pathname === "/api/threads",
    );
    releaseCreate();
    await response;
    // A fresh, ordinary question can use the same conversation after retirement.
    await expect(page.getByTestId("sidecar-delete-button")).toBeVisible();
    await expect(composer).toBeEnabled();
    await composer.fill("A fresh ordinary question");
    await composer.press("Enter");
    await expect
      .poll(() =>
        submitted.some((body) => body.includes("A fresh ordinary question")),
      )
      .toBe(true);
    expect(submitted).toHaveLength(1);
    expect(submitted[0]).not.toContain("artifact_selection_edit");
  } finally {
    releaseCreate();
  }
});
