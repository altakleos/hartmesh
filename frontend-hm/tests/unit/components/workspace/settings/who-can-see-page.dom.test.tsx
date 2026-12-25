import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const gateway = rs.hoisted(() => ({ respond: rs.fn(), role: "admin" }));
rs.mock("@/core/api/fetcher", () => ({ fetch: gateway.respond }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "u1", system_role: gateway.role } }),
}));

import { getSettingsDialogSnapshot } from "@/components/workspace/settings/settings-dialog-store";
import { openWhoCanSee } from "@/components/workspace/settings/who-can-see";
import { WhoCanSeePage } from "@/components/workspace/settings/who-can-see-page";
import { I18nContext } from "@/core/i18n/context";
import { companySetupEn } from "@/core/i18n/locales/company-setup-en";
import { companySetupZh } from "@/core/i18n/locales/company-setup-zh";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

/** The words of the real route: `support/page_answers.py` of the Gateway's tests. */
const answers = JSON.parse(
  readFileSync(
    resolve(process.cwd(), "../contracts/where_text_goes_answers.v1.json"),
    "utf-8",
  ),
);
const voice = { enabled: true, max_audio_bytes: 1, max_duration_seconds: 1 };
let features: Record<string, unknown>;
let page: () => Response;
let asked: string[];

beforeEach(() => {
  gateway.role = "admin";
  features = { where_text_goes: true };
  page = () => Response.json(answers.who_administrator);
  asked = [];
  gateway.respond.mockImplementation(async (url: string) => {
    asked.push(url);
    if (url.endsWith("/api/features")) return Response.json(features);
    if (url.includes("/api/who-can-see")) return page();
    return Response.json({}, { status: 404 });
  });
  window.history.replaceState(null, "", "/workspace");
});
afterEach(() => {
  cleanup();
  rs.unstubAllGlobals();
});

function show(chinese = false) {
  const value = {
    locale: chinese ? "zh-CN" : "en-US",
    setLocale: rs.fn(),
    t: chinese ? zhCN : enUS,
  } as never;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <I18nContext.Provider value={value}>
        <WhoCanSeePage />
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
}
const heading = (name: string) => screen.findByRole("heading", { name });

describe("where the server words it", () => {
  it("shows each part as it was given", async () => {
    show();
    await heading("The AI models");
    const all = screen.getByRole("region").textContent;
    for (const { title, blocks } of answers.who_administrator.parts) {
      expect(all).toContain(title);
      for (const block of blocks)
        for (const text of [
          block.pieces?.map((one: { text: string }) => one.text).join(""),
          block.title,
          block.text,
          ...(block.companies ?? []).flatMap(
            (one: { name: string; from: string; facts: string[][] }) => [
              one.name,
              one.from,
              ...one.facts.flat(),
            ],
          ),
        ])
          if (text) expect(all).toContain(text);
    }
    expect(asked).toContain("/api/who-can-see?language=en-US");
    expect(asked.some((url) => url.includes("ai-models"))).toBe(false);
  });

  it("marks the one company a sentence is about", async () => {
    gateway.role = "user";
    page = () => Response.json(answers.who_person);
    show();
    const name = (await screen.findAllByText("Rillgate Works")).map(
      (one) => one.closest("strong") !== null,
    );
    expect(name).toContain(true);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it.each([
    ["the browser can't listen", undefined, null, false],
    ["the browser listens", class {}, null, true],
    ["the server listens instead", class {}, voice, false],
  ])("names dictation only where %s", async (_, listens, server, there) => {
    if (listens) rs.stubGlobal("SpeechRecognition", listens);
    if (server) features.voice_input = server;
    show();
    await heading("Others who get something");
    expect(screen.queryByText("Speaking") !== null).toBe(there);
    screen.getByText("Slate");
  });

  it("leads an administrator to the models, and Back returns", async () => {
    const entries = window.history.length;
    show();
    fireEvent.click(
      await screen.findByRole("button", { name: "Open AI models" }),
    );
    expect(window.location.search).toBe("?settings=aiModels");
    expect(window.history.length).toBe(entries + 1);
  });

  it("starts at the part somebody was led to, once", async () => {
    openWhoCanSee(document.body, "models");
    expect(getSettingsDialogSnapshot().section).toBe("who");
    show();
    const title = await heading("The AI models");
    await waitFor(() => expect(document.activeElement).toBe(title));
    cleanup();
    show();
    await heading("The AI models");
    expect(document.activeElement).toBe(document.body);
  });

  it("shows nothing of it where it can't be read, and tries again", async () => {
    const whole = page;
    page = () => Response.json({}, { status: 503 });
    show();
    const failed = await screen.findByRole(
      "group",
      { name: companySetupEn.who.failed },
      { timeout: 4000 },
    );
    expect(screen.queryByRole("heading")).toBeNull();
    page = whole;
    fireEvent.click(within(failed).getByRole("button", { name: "Try again" }));
    await heading("The AI models");
  });

  it("asks in the reader's language", async () => {
    show(true);
    await heading("The AI models");
    expect(asked).toContain("/api/who-can-see?language=zh-CN");
    screen.getByRole("region", { name: companySetupZh.whoTitle });
  });
});

it.each([
  ["the page from before", 404, companySetupEn.who.chatsText.person],
  ["an error", 503, companySetupEn.who.failed],
])("is %s where only the route can say", async (_, status, text) => {
  gateway.role = "user";
  const whole = gateway.respond.getMockImplementation()!;
  gateway.respond.mockImplementation(async (url: string) =>
    url.endsWith("/api/features")
      ? Response.json({}, { status: 503 })
      : whole(url),
  );
  page = () => Response.json({ detail: "No" }, { status });
  show();
  await screen.findByText(text, {}, { timeout: 4000 });
});

it("is the page from before where the server doesn't tell", async () => {
  gateway.role = "user";
  features = {};
  show();
  await screen.findByText(companySetupEn.who.chatsText.person);
  screen.getByText(companySetupEn.who.keptText);
  expect(asked.some((url) => url.includes("who-can-see"))).toBe(false);
});

it("announces a failure, and goes on in the text once it is there", async () => {
  const whole = page;
  page = () => Response.json({}, { status: 503 });
  show();
  const said = await screen.findByRole("alert", {}, { timeout: 4000 });
  expect(said.textContent).toContain(companySetupEn.who.failed);
  const again = within(said).getByRole("button");
  again.focus();
  // It fails once more: the button keeps the focus throughout, and the
  // failure is said anew.
  let answer!: (response: Response) => void;
  const waiting = new Promise<Response>((resolve) => (answer = resolve));
  page = () => waiting as never;
  fireEvent.click(again);
  await waitFor(() =>
    expect(said.textContent).toContain(companySetupEn.who.loading),
  );
  expect(document.activeElement).toBe(again);
  page = () => Response.json({}, { status: 503 });
  answer(page());
  await waitFor(
    () => expect(said.textContent).toContain(companySetupEn.who.failed),
    { timeout: 4000 },
  );
  expect(document.activeElement).toBe(again);
  page = whole;
  fireEvent.click(again);
  const text = await screen.findByRole("region", {
    name: companySetupEn.whoTitle,
  });
  await waitFor(() => expect(document.activeElement).toBe(text));
});

it("has no heading over rows that this browser doesn't need", async () => {
  const row = { title: "Speaking", text: "Said.", speaking: true };
  const parts = [
    { id: "kept", title: "Kept", blocks: [{ kind: "note", text: "Here." }] },
    { id: "others", title: "Others", blocks: [{ kind: "rows", rows: [row] }] },
  ];
  page = () => Response.json({ parts });
  show();
  await heading("Kept");
  expect(screen.queryByRole("heading", { name: "Others" })).toBeNull();
  cleanup();
  rs.stubGlobal("SpeechRecognition", class {});
  show();
  await heading("Others");
});
