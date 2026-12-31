/**
 * Where Gateway does not report a synth's new beginning, nobody meets anything of it.
 *
 * `fixtures/synth-start-closed` holds what the screens of the release before this
 * work said, and which addresses they asked. The whole of both is compared. If
 * another change alters them on purpose, record again with `RECORD_AS_BEFORE=1`
 * and read the difference: it must hold that change alone.
 */
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";
import { zhCN } from "../../src/core/i18n/locales/zh-CN";
import {
  agent,
  AGENT_ID,
  COLLEAGUE,
  MOCK_THREAD_ID,
  NOW,
  setupAgents,
  SHARED,
} from "../e2e-real-backend/utils/compose-agents";
import { exampleService } from "../fixtures/connection-catalogue";

import { openConversationMenu } from "./utils/conversation-menu";

test.use({ timezoneId: "UTC", viewport: { width: 1280, height: 900 } });

const RECORDED = join(process.cwd(), "tests/fixtures/synth-start-closed");
const chat = `/workspace/chats/${MOCK_THREAD_ID}`;
const settings = `/workspace/instances?instance=${AGENT_ID}&tab=settings`;
const mail = exampleService("sample-mail");
const company = {
  id: "sample-mail",
  name: "sample-mail",
  host: "service.example",
  service_name: "Sample Mail",
  service_id: "sample-mail",
  picture: null,
  glyph: mail.glyph,
  limited: true,
  limit_note: mail.limit_notes?.company ?? null,
  account_label: "accounts@example.com",
  description: "Read and draft messages.",
  given: true,
  given_at: NOW,
  given_by: "default",
  can_give: true,
  reason: null,
};
const own = {
  service_id: "sample-mail",
  name: "Sample Mail",
  account_label: "toni@example.com",
  state: "connected",
  granted: true,
  granted_at: NOW,
  limited: false,
};

type Words = typeof enUS;
type Told = (part: string) => Promise<void>;
const visits: Record<
  string,
  {
    synth: Parameters<typeof agent>[0];
    people?: string[];
    visit: (page: Page, words: Words, told: Told) => Promise<void>;
  }
> = {
  "a shared synth's conversation": {
    synth: { sharing: "shared", shared_count: 1 },
    people: [COLLEAGUE.id],
    async visit(page, _words, told) {
      await page.goto(chat);
      await told("the conversation");
      await openConversationMenu(page);
      await told("its menu");
    },
  },
  "a shared synth's page": {
    synth: { sharing: "shared", shared_count: 1 },
    people: [COLLEAGUE.id],
    async visit(page, { synths }, told) {
      for (const section of ["brief", "connections", "my-connections"]) {
        await page.goto(`${settings}&section=${section}`);
        await told(section);
      }
      await page
        .locator("header")
        .getByRole("button", { name: synths.select.share, exact: true })
        .click();
      await told("the window that shares it");
      await page.goto(`${settings}&section=people`);
      await told("people");
      await page
        .getByRole("button", {
          name: `${synths.people.remove} ${COLLEAGUE.name}`,
        })
        .click();
      await told("the window that removes a person");
    },
  },
  "a colleague's synth": {
    synth: SHARED,
    async visit(page, _words, told) {
      await page.goto(chat);
      await told("the conversation");
      await openConversationMenu(page);
      await told("its menu");
      await page.goto(settings);
      await told("its settings");
    },
  },
  "a private synth": {
    synth: { sharing: "private" },
    async visit(page, _words, told) {
      await page.goto(chat);
      await told("the conversation");
      await openConversationMenu(page);
      await told("its menu");
      await page.goto(settings);
      await told("its settings");
    },
  },
  "a new synth": {
    synth: {},
    async visit(page, _words, told) {
      await page.goto("/workspace/synths");
      await told("the list");
      await page.goto("/workspace/synths/new");
      await told("the form");
      await page.getByRole("textbox").first().fill("Orchard helper");
      await page.locator("main a[href='/workspace/synths']").first().click();
      await told("the question before leaving");
    },
  },
};

/**
 * What the page, or the window open over it, says once it has stopped changing:
 * the text of before for a moment is not enough, and a slow page has its time.
 */
async function whole(page: Page, before?: string) {
  let last = "";
  const said = expect.poll(
    async () => {
      const window = page.getByRole("dialog");
      const part = (await window.count()) ? window : page.getByRole("main");
      const now = await part.ariaSnapshot();
      const quiet = now === last;
      last = now;
      return quiet ? now : "";
    },
    { intervals: [700], timeout: 30_000 },
  );
  await (before === undefined ? said.not.toBe("") : said.toBe(before));
  return last;
}

for (const [locale, words] of Object.entries({
  "en-US": enUS,
  "zh-CN": zhCN,
}))
  for (const [name, { synth, people = [], visit }] of Object.entries(visits))
    test(`says and asks what it did before, ${locale}: ${name}`, async ({
      page,
      baseURL,
    }) => {
      test.setTimeout(120_000);
      await page.clock.setFixedTime(NOW);
      await page
        .context()
        .addCookies([{ name: "locale", value: locale, url: baseURL! }]);
      const state = await setupAgents(page, { instance: agent(synth) });
      page.setDefaultTimeout(30_000);
      state.people = people;
      state.feature.agent_instances!.connections = true;
      const base = `**/api/agent-instances/${AGENT_ID}`;
      await page.route(`${base}/connections`, (route) =>
        route.fulfill({ json: { connections: [company] } }),
      );
      await page.route(`${base}/my-connections`, (route) =>
        route.fulfill({ json: { connections: [own] } }),
      );
      const asked = new Set<string>();
      page.on("request", (request) => {
        const { pathname } = new URL(request.url());
        if (pathname.startsWith("/api/"))
          asked.add(`${request.method()} ${pathname}`);
      });
      const file = join(
        RECORDED,
        `${name.replaceAll("'", "").replaceAll(" ", "-")}.${locale}.txt`,
      );
      if (process.env.RECORD_AS_BEFORE) {
        const parts: string[] = [];
        await visit(page, words, async (part) => {
          parts.push(`## ${part}\n${await whole(page)}\n`);
        });
        parts.push(`## asked\n${[...asked].sort().join("\n")}\n`);
        mkdirSync(RECORDED, { recursive: true });
        writeFileSync(file, parts.join("\n"));
        return;
      }
      // Keep the earlier recordings intact. Only the instructions warning
      // changed to explain how to continue a conversation after saving.
      const before = new Map(
        readFileSync(file, "utf-8")
          .replace(
            "Saving the instructions stops what Researcher is doing now; the next message starts it again. After that, unfinished tasks wait until you confirm them on the Tasks tab.",
            "Saving the instructions stops what Researcher is doing now. Send a new message to continue the conversation. Unfinished tasks wait until you confirm them on the Tasks tab.",
          )
          .replace(
            "保存职责说明会停止 Researcher 当前的工作，下一条消息会让它重新开始。之后，未完成的任务需要你在任务标签页确认后才能继续。",
            "保存职责说明会停止 Researcher 当前的工作。如需继续对话，请发送新消息。未完成的任务需要你在任务标签页确认后才能继续。",
          )
          .split(/^## /m)
          .slice(1)
          .map((part) => {
            const end = part.indexOf("\n");
            return [part.slice(0, end), part.slice(end + 1).trimEnd()];
          }),
      );
      const seen = ["asked"];
      await visit(page, words, async (part) => {
        await whole(page, before.get(part) ?? "a part that is not recorded");
        seen.push(part);
      });
      expect(seen.sort()).toEqual([...before.keys()].sort());
      const known = before.get("asked")!.split("\n");
      expect([...asked].filter((one) => !known.includes(one))).toEqual([]);
    });
