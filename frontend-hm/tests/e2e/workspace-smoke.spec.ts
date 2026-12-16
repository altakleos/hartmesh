import { expect, test, type Page } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";
import {
  agent,
  assignment,
  COLLEAGUE,
  detail,
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";
import { inputRequest } from "../fixtures/attention";

import { mockLangGraphAPI } from "./utils/mock-api";

const chat = `/workspace/chats/${MOCK_THREAD_ID}`;
const reply = "The installation guide is ready.";
const messages = [
  { id: "question", type: "human", content: "Is the guide ready?" },
  { id: "reply", type: "ai", content: reply },
];

async function expectNoHorizontalOverflow(page: Page) {
  await expect
    .poll(() =>
      page.evaluate(() => {
        const viewport = window.innerWidth;
        const pageFits = document.documentElement.scrollWidth <= viewport;
        const dialogsFit = [...document.querySelectorAll('[role="dialog"]')]
          .filter((dialog) => dialog.getClientRects().length)
          .every((dialog) => {
            const { left, right } = dialog.getBoundingClientRect();
            return (
              left >= 0 &&
              right <= viewport &&
              dialog.scrollWidth <= dialog.clientWidth
            );
          });
        return pageFits && dialogsFit;
      }),
    )
    .toBe(true);
}

async function expectComposerPressable(page: Page) {
  await expect(page.getByText(reply, { exact: true })).toBeVisible();
  const composer = page.getByRole("textbox").first();
  await composer.click({ trial: true });
  await composer.fill("A");
  await page
    .getByRole("button", { name: "Send", exact: true })
    .click({ trial: true });
  await expectNoHorizontalOverflow(page);
}

test.describe("Workspace smoke", { tag: "@workspace-smoke" }, () => {
  test.beforeEach(async ({ page, hasTouch, isMobile }, info) => {
    if (!info.project.name.endsWith("-phone")) return;
    expect({ hasTouch, isMobile }).toEqual({ hasTouch: true, isMobile: true });
    expect(page.viewportSize()).toEqual({ width: 360, height: 640 });
    expect(
      await page.evaluate(() => matchMedia("(pointer: coarse)").matches),
    ).toBe(true);
  });

  test("ordinary chat shows the reply and keeps the composer reachable", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      threads: [
        { thread_id: MOCK_THREAD_ID, title: "Guide discussion", messages },
      ],
    });
    await page.goto(chat);
    await expectComposerPressable(page);
  });

  test("synth conversation shows its name and keeps the composer reachable", async ({
    page,
  }) => {
    const synth = agent();
    await setupAgents(page, { instance: synth, messages });
    await page.goto(chat);
    await expect(
      page
        .getByTestId("conversation-header")
        .getByText(synth.name, { exact: true }),
    ).toBeVisible();
    await expectComposerPressable(page);
  });

  test("the New synth page keeps the completed form's button reachable", async ({
    page,
  }) => {
    await setupAgents(page, { empty: true });
    await page.goto("/workspace/synths");
    await page
      .getByRole("button", { name: enUS.synths.list.new, exact: true })
      .first()
      .click();
    const copy = enUS.synths.create;
    await expect(page).toHaveURL(/\/workspace\/synths\/new$/);
    await expect(page.getByRole("dialog")).toHaveCount(0);
    const name = page.getByLabel(copy.name, { exact: true });
    await expect(name).toBeVisible();
    await page.getByRole("button", { name: copy.examples }).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: /Research Explore/ })
      .click();
    await name.fill("Researcher");
    await page
      .getByLabel(copy.brief, { exact: true })
      .fill("Research carefully. Ask before changing files.");
    await page
      .getByRole("radio", { name: new RegExp(copy.sharing.private.label) })
      .check();
    await page
      .getByRole("button", { name: copy.submit, exact: true })
      .click({ trial: true });
    await expectNoHorizontalOverflow(page);
  });

  test("a shared synth conversation shows its people and the Add a person button", async ({
    page,
  }) => {
    const state = await setupAgents(page, {
      instance: agent({ sharing: "shared" }),
    });
    state.people = [COLLEAGUE.id];
    const copy = enUS.synths.people;
    await page.goto(chat);
    await page
      .getByRole("button", {
        name: enUS.chatHeader.peopleControl(1),
        exact: true,
      })
      .click();
    const dialog = page.getByRole("dialog", { name: copy.panelTitle });
    await expect(dialog.getByRole("listitem")).toContainText(copy.started);
    await dialog
      .getByRole("button", { name: copy.add, exact: true })
      .click({ trial: true });
    await expectNoHorizontalOverflow(page);
  });

  test("Attention opens a question and keeps Save only reachable", async ({
    page,
  }) => {
    const state = await setupAgents(page);
    const row = inputRequest({
      id: "e".repeat(32),
      instance_id: state.instance.id,
      instance_name: state.instance.name,
    });
    state.humanInputs = [row];
    state.work = [
      assignment({
        id: row.work_id,
        status: "blocked",
        human_input_request_id: row.id,
        blocker: {
          id: row.basis_id,
          revision: 1,
          kind: "information",
          question: row.question,
        },
      }),
    ];
    await page.goto("/workspace/attention");
    await expect(
      page.getByRole("heading", { name: "Attention", exact: true }),
    ).toBeVisible();
    await page.getByRole("button", { name: /Which guide.*Researcher/ }).click();
    await expect(
      page.getByText(row.question, { exact: true }).last(),
    ).toBeVisible();
    await page
      .getByLabel("Your answer", { exact: true })
      .fill("Use the installation guide.");
    await page
      .getByRole("button", { name: "Save only", exact: true })
      .click({ trial: true });
    await expectNoHorizontalOverflow(page);
  });

  test("a completed assignment shows its outcome", async ({ page }) => {
    const state = await setupAgents(page);
    const statement = "The guide gaps are documented.";
    state.work = [
      assignment({
        status: "submitted",
        review_state: "pending",
        outcome: {
          id: "1".repeat(32),
          statement,
          evidence_revision: 1,
          sources: [],
        },
      }),
    ];
    await detail(page, "work");
    await page.getByRole("button", { name: /^Review the guide / }).click();
    await expect(page.getByText(statement, { exact: true })).toBeVisible();
    await expectNoHorizontalOverflow(page);
  });
});
