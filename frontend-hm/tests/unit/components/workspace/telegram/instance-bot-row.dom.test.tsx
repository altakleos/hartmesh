import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { cleanup, screen } from "@testing-library/react";

const state = rs.hoisted(() => ({ admin: false, t: {} as unknown }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "alice", system_role: state.admin ? "admin" : "user" },
  }),
}));
rs.mock("@/core/i18n/hooks", () => ({ useI18n: () => ({ t: state.t }) }));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({
    administrator: state.admin,
    providerName: state.admin ? "Acme" : null,
    providerLabel: state.admin ? "Acme" : null,
    supportURL: state.admin ? "https://help.example.test" : null,
  }),
  useTelegram: () => ({ known: true }),
  useStorage: () => ({ reason: "host-unqualified" }),
}));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));

import { TelegramBotRow } from "@/components/workspace/telegram/bot-row";
import type { SynthView } from "@/core/agent-instances/synths";
import { CLOSED_TELEGRAM } from "@/core/features/api";
import { createEnUS } from "@/core/i18n/locales/en-US";
import { pictureOf } from "@/core/telegram-bots/picture";
import { rowOf } from "@/core/telegram-bots/rows";

import {
  bot,
  clearClients,
  instance as instanceOf,
  json,
  listOf,
  renderWithClient,
} from "./support";

const entry: SynthView = instanceOf({ id: "agent-a", name: "Mira Rose" });
function show(instance: SynthView, unavailable = false) {
  const link = bot({ agent_kind: "instance", agent_ref: instance.id });
  const view = rowOf({
    name: instance.name,
    instance,
    bot: link,
    feature: { ...CLOSED_TELEGRAM, enabled: true, bots: "ready" },
    reader: { admin: state.admin, provider: "Acme" },
    now: Date.now(),
    ...(unavailable
      ? {
          execution: {
            execution: "unavailable",
            reason: "storage-unavailable",
          } as const,
        }
      : {}),
  });
  return renderWithClient(
    <ul>
      <TelegramBotRow
        row={{
          target: { kind: "agent", id: instance.id, name: instance.name },
          name: instance.name,
          instance,
          bot: link,
        }}
        view={view}
        now={Date.now()}
        disabledBecause={null}
        onDialog={rs.fn()}
      />
    </ul>,
  );
}
beforeEach(() => {
  state.admin = false;
  state.t = createEnUS("HartMesh");
  rs.stubGlobal(
    "fetch",
    rs.fn(async (url: string) =>
      url.startsWith("/api/v1/auth/users")
        ? json({
            users: [
              {
                id: "bob",
                name: "Bob",
                email: "bob@example.test",
                active: true,
              },
            ],
          })
        : json(listOf([])),
    ),
  );
});
afterEach(() => {
  cleanup();
  clearClients();
  rs.unstubAllGlobals();
});
it("shows a connected synth by its state and its Telegram avatar", () => {
  show(entry);
  expect(screen.getByText("Connected as Rosa")).toBeDefined();
  expect(screen.queryByText("Your synth")).toBeNull();
  const picture = pictureOf(entry.name, entry.id);
  const swatch = document.createElement("span");
  swatch.style.backgroundColor = picture.color;
  expect(screen.getByText(picture.initials).style.backgroundColor).toBe(
    swatch.style.backgroundColor,
  );
  expect(
    rs
      .mocked(fetch)
      .mock.calls.some(
        ([url]) => typeof url === "string" && url.includes("/auth/users"),
      ),
  ).toBe(false);
});
it("resolves a colleague's name through the existing person directory", async () => {
  show({ ...entry, owner_id: "bob", access: "shared" }, true);
  await screen.findByText("Synth, owned by Bob");
  expect(
    rs
      .mocked(fetch)
      .mock.calls.some(([url]) => url === "/api/v1/auth/users?ids=bob"),
  ).toBe(true);
});
it.each([false, true])(
  "shows execution help on a synth without an owner for administrator=%s",
  (admin) => {
    state.admin = admin;
    show({ ...entry, access: "shared", owner_id: null }, true);
    expect(screen.getByText("Synth, no owner")).toBeDefined();
    expect(
      screen.getByText("Connected. Mira Rose cannot work right now."),
    ).toBeDefined();
    if (admin)
      expect(
        screen.getByRole("link", { name: /Acme/ }).getAttribute("href"),
      ).toBe("https://help.example.test/");
    else expect(screen.getByText("Ask an administrator.")).toBeDefined();
  },
);
