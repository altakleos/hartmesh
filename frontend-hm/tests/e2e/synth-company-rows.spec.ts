import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  agent as synth,
  refreshAccount,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";
import { exampleService } from "../fixtures/connection-catalogue";

import { expectPressableTarget, pressControl } from "./utils/pressable-target";
import { expectUncoveredFocus } from "./utils/uncovered-focus";

test.use({ timezoneId: "America/New_York" });

/** 60 characters each. */
const LONG = "conversations-of-the-workshop-warehouse-and-the-head-offices";
const OTHER = "deliveries-of-the-workshop-warehouse-and-of-the-head-offices";
const HOST = "connections.of-the-workshop-and-warehouse.example";
const ACCOUNT = "accounts@company.example";
const mail = exampleService("sample-mail");

type Row = Record<string, unknown> & { id: string; given: boolean };
/** A connection as the server sends it to the synth's owner. */
const connection = (overrides: Partial<Row> & { id: string }): Row => ({
  name: overrides.id,
  host: "mcp.parts.example",
  service_name: null,
  service_id: null,
  picture: null,
  glyph: null,
  limited: false,
  limit_note: null,
  account_label: null,
  description: "Orders and deliveries",
  given: false,
  given_at: null,
  given_by: null,
  can_give: true,
  reason: null,
  ...overrides,
});
const service = (overrides: Partial<Row> = {}) =>
  connection({
    id: "sample-mail",
    host: "service.example",
    service_name: "Sample Mail",
    service_id: "sample-mail",
    glyph: mail.glyph,
    limited: true,
    limit_note: mail.limit_notes?.company ?? null,
    description: "Sample Mail (company) Read and draft messages.",
    service_description: mail.description,
    ...overrides,
  });
const GIVEN = {
  given: true,
  given_by: "default",
  given_at: "2026-12-03T10:00:00Z",
};

async function synthPage(
  page: Page,
  rows: Row[],
  options: { zh?: boolean; admin?: boolean } = {},
) {
  const state = await setupAgents(page, {
    instance: synth({ shared_count: 2 }),
    role: (options.admin ?? true) ? "admin" : "user",
  });
  state.feature.agent_instances!.connections = true;
  await page.addInitScript(
    (value) => {
      document.cookie = `locale=${value}; path=/`;
    },
    options.zh ? "zh-CN" : "en-US",
  );
  const base = `/api/agent-instances/${state.instance.id}`;
  const writes: string[] = [];
  await page.route(`**${base}/connections`, (route) =>
    route.fulfill({
      json: {
        // Only an administrator is told the company's account.
        connections: rows.map((row) =>
          (options.admin ?? true) ? row : { ...row, account_label: null },
        ),
      },
    }),
  );
  await page.route(`**${base}/my-connections`, (route) =>
    route.fulfill({ json: { connections: [] } }),
  );
  await page.route(`**${base}/connections/*`, (route) => {
    const id = new URL(route.request().url()).pathname.split("/").at(-1)!;
    const give = route.request().method() === "PUT";
    writes.push(`${route.request().method()} ${id}`);
    Object.assign(
      rows.find((row) => row.id === id)!,
      give ? GIVEN : { given: false, given_at: null, given_by: null },
    );
    return route.fulfill({ status: 204 });
  });
  const read = page.waitForResponse("**/api/features");
  await page.goto(
    `/workspace/instances?instance=${state.instance.id}&tab=settings&section=connections`,
  );
  await read;
  await refreshAccount(page);
  await expect(row(page, rows[0]!)).toBeVisible();
  return writes;
}
const section = (page: Page) =>
  page.getByRole("region", { name: /^(?:Company connections|公司连接)$/ });
const row = (page: Page, item: Row) =>
  section(page)
    .getByRole("listitem")
    .filter({
      has: page.locator("bdi", {
        hasText: new RegExp(`^${(item.service_name ?? item.name) as string}$`),
      }),
    });
const settled = (page: Page) =>
  page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        .filter(
          (animation) =>
            animation.effect?.getComputedTiming().endTime !== Infinity,
        )
        .map((animation) => animation.finished.catch(() => undefined)),
    ).then(() => undefined),
  );

/** The letters of `words` that can be scrolled to and stand uncovered. */
const readable = (part: Locator, words: string) =>
  part.evaluate((element, words) => {
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    let node = walker.nextNode();
    while (node && !node.textContent!.includes(words)) node = walker.nextNode();
    if (!node) return "";
    const from = node.textContent!.indexOf(words);
    const window = element.closest('[role="dialog"]')!;
    return [...words]
      .filter((_, place) => {
        const letter = document.createRange();
        letter.setStart(node, from + place);
        letter.setEnd(node, from + place + 1);
        const { top } = letter.getBoundingClientRect();
        window.scrollBy(0, top - window.getBoundingClientRect().top - 80);
        const at = letter.getBoundingClientRect();
        return element.contains(
          document.elementFromPoint(
            (at.left + at.right) / 2,
            (at.top + at.bottom) / 2,
          ),
        );
      })
      .join("");
  }, words);

for (const [width, height] of [
  [320, 568],
  [360, 640],
  [768, 1024],
  [1280, 800],
] as const)
  for (const zh of [false, true])
    test(`@workspace-smoke an owner's company connections hold their form at ${width} px, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile !== width < 768, "The other kind of screen");
      await page.setViewportSize({ width, height });
      const rows = [
        service(GIVEN),
        connection({ id: LONG, host: HOST, ...GIVEN, reason: "switched-off" }),
        connection({ id: OTHER }),
        connection({
          id: "local",
          host: "",
          reason: "not-remote",
          can_give: false,
        }),
      ];
      await synthPage(page, rows, { zh });
      await expect(row(page, rows[1]!)).toContainText(HOST);
      const touch = await page.evaluate(
        () => innerWidth < 768 || matchMedia("(pointer: coarse)").matches,
      );
      const sideways = () =>
        page.evaluate(() =>
          Math.max(
            document.documentElement.scrollWidth - innerWidth,
            ...[
              ...document.querySelectorAll('main li, main ul, [role="dialog"]'),
            ].map((element) => element.scrollWidth - element.clientWidth),
          ),
        );
      for (const large of [false, true]) {
        if (large)
          await page.addStyleTag({
            content: "html{font-size:200%!important}",
          });
        for (const item of rows) {
          const parts = await row(page, item).evaluate((element) => {
            const at = (part: Element) => {
              const { left, right, top, bottom } = part.getBoundingClientRect();
              return { left, right, middle: (top + bottom) / 2 };
            };
            const line = element.firstElementChild!;
            const words = line.children[1]!;
            return {
              edge: at(element),
              picture: at(line.querySelector('[data-theme-part="tile"]')!),
              words: at(words),
              name: at(words.querySelector("bdi")!),
              flip: at(element.querySelector('[role="switch"]')!),
              texts: [
                ...words.querySelectorAll("bdi, div > span"),
                ...element.querySelectorAll(":scope > p"),
              ].map(at),
            };
          });
          for (const part of [parts.picture, parts.flip])
            expect(Math.abs(part.middle - parts.words.middle)).toBeLessThan(2);
          for (const part of parts.texts) {
            // Every text begins right of the tile and ends inside the row.
            expect(part.left).toBeGreaterThanOrEqual(parts.name.left - 1);
            expect(part.right).toBeLessThanOrEqual(parts.edge.right + 1);
          }
          if (item.can_give)
            await expectPressableTarget(
              row(page, item).getByRole("switch"),
              touch ? 44 : 36,
            );
          else await expect(row(page, item).getByRole("switch")).toBeDisabled();
        }
        expect(await sideways()).toBeLessThanOrEqual(1);
      }
      const flip = row(page, rows[2]!).getByRole("switch");
      await flip.scrollIntoViewIfNeeded();
      await pressControl(page, flip);
      const question = page.getByRole("dialog", {
        name: zh
          ? `为 Researcher 开启 ${OTHER}？`
          : `Switch on ${OTHER} for Researcher?`,
      });
      await expect(question).toContainText("mcp.parts.example");
      await settled(page);
      await expectUncoveredFocus(question);
      for (const name of zh ? ["取消", "开启"] : ["Cancel", "Switch on"])
        await expectPressableTarget(
          question.getByRole("button", { name, exact: true }),
          touch ? 44 : 24,
        );
      expect(await sideways()).toBeLessThanOrEqual(1);
      expect(await readable(question.getByRole("heading").first(), OTHER)).toBe(
        OTHER,
      );
    });

for (const admin of [true, false])
  test(`@workspace-smoke an owner reads where a connection leads before switching it on, administrator ${admin}`, async ({
    page,
  }) => {
    const mailRow = service({ account_label: ACCOUNT });
    const parts = connection({ id: "parts" });
    const writes = await synthPage(page, [mailRow, parts], { admin });
    await expect(section(page)).not.toContainText(ACCOUNT);
    await expect(section(page)).not.toContainText("Orders and deliveries");
    const flip = row(page, mailRow).getByRole("switch", {
      name: "Sample Mail",
      exact: true,
    });
    await flip.focus();
    await page.keyboard.press("Space");
    const question = page.getByRole("dialog", {
      name: "Switch on Sample Mail for Researcher?",
    });
    await expect(question).toContainText(mail.description!.en);
    await expect(question).not.toContainText("(company)");
    if (admin)
      await expect(question).toContainText(`Company account: ${ACCOUNT}`);
    else await expect(question).not.toContainText(ACCOUNT);
    await page.keyboard.press("Escape");
    await expect(question).toHaveCount(0);
    await expect(flip).toBeFocused();
    expect(writes).toEqual([]);

    const other = row(page, parts).getByRole("switch", {
      name: "parts",
      exact: true,
    });
    await other.focus();
    await page.keyboard.press("Space");
    const second = page.getByRole("dialog", {
      name: "Switch on parts for Researcher?",
    });
    await expect(second).toContainText("mcp.parts.example");
    await expect(second).toContainText("Orders and deliveries");
    await second.getByRole("button", { name: "Switch on" }).focus();
    await page.keyboard.press("Enter");
    await expect(second).toHaveCount(0);
    await expect(row(page, parts)).toContainText(
      /mcp\.parts\.example · Switched on by you, Dec 3, 2026/,
    );
    await expect(other).toBeFocused();
    await page.keyboard.press("Space");
    await expect(other).not.toBeChecked();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(other).toBeFocused();
    expect(writes).toEqual(["PUT parts", "DELETE parts"]);
  });

test("@workspace-smoke Details of a connection that is on fits large text, and Back closes it, also after a reload", async ({
  page,
  isMobile,
}) => {
  await page.setViewportSize(
    isMobile ? { width: 320, height: 568 } : { width: 1280, height: 800 },
  );
  const parts = connection({ id: "parts", ...GIVEN });
  const writes = await synthPage(page, [parts]);
  const address = page.url();
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  const link = row(page, parts).getByRole("button", { name: "Details: parts" });
  await expectPressableTarget(link, isMobile ? 44 : 24);
  const window = page.getByRole("dialog", { name: "parts", exact: true });
  const openIt = async () => {
    await link.focus();
    await page.keyboard.press("Enter");
    await expect(window).toContainText("Switched on by you, Dec 3, 2026");
  };
  await openIt();
  await settled(page);
  await expectUncoveredFocus(window);
  expect(
    await window.evaluate((e) => e.scrollWidth - e.clientWidth),
  ).toBeLessThanOrEqual(1);
  await expectPressableTarget(
    window.getByRole("button", { name: "Done" }),
    isMobile ? 44 : 24,
  );
  await page.goBack();
  await expect(window).toHaveCount(0);
  await expect(link).toBeFocused();

  await openIt();
  await page.reload();
  await expect(row(page, parts)).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await openIt();
  await page.goBack();
  await expect(window).toHaveCount(0);
  await expect(row(page, parts)).toBeVisible();
  expect(page.url()).toBe(address);
  expect(writes).toEqual([]);
});
