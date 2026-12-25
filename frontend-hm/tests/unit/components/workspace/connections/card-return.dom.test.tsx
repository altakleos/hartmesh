import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { cleanup, waitFor } from "@testing-library/react";
import { StrictMode } from "react";

const mock = rs.hoisted(() => ({
  load: rs.fn(),
  toast: rs.fn(),
  tell: rs.fn(),
  seen: ["", new URLSearchParams()] as [string, URLSearchParams],
}));
rs.mock("sonner", () => ({ toast: mock.toast }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "kim", system_role: "user" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));
rs.mock("@/core/connections/api", () => ({ loadConnections: mock.load }));
rs.mock("@/core/agent-instances/needed-services", () => ({
  tellCard: mock.tell,
}));
rs.mock("next/navigation", () => ({
  usePathname: () => window.location.pathname,
  useRouter: () => ({
    replace: (address: string) =>
      window.history.replaceState(null, "", address),
  }),
  useSearchParams: () => {
    const query = window.location.search;
    if (mock.seen[0] !== query) mock.seen = [query, new URLSearchParams(query)];
    return mock.seen[1];
  },
}));

import { WorkspaceConnectionReturn } from "@/components/workspace/connections/workspace-return";
import type { Connections } from "@/core/connections/types";

import {
  answer,
  connection,
  memberService,
} from "../../../../fixtures/connection-rows";

import { mount } from "./support";

const NOVA = { id: "a".repeat(32), name: "Nova" };
beforeEach(() => {
  mock.load.mockReset();
  mock.toast.mockReset();
  mock.tell.mockReset();
});
afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/");
});

/** Somebody comes back into a synth's conversation, with or without an account there now. */
async function comeBack(
  returned: Partial<NonNullable<Connections["returned"]>>,
  account: string | null = "kim@example.test",
  locale: "en-US" | "zh-CN" = "en-US",
) {
  const service = memberService("sample-mail", {
    personal:
      account === "none" ? null : connection({ account_label: account }),
  });
  mock.load.mockResolvedValue(
    answer([service], {
      administrator: false,
      returned: {
        service_id: "sample-mail",
        scope: "personal",
        outcome: "connected",
        detail: null,
        ...returned,
      },
    }),
  );
  window.history.replaceState(
    null,
    "",
    `/workspace/agents/${NOVA.id}/chats/one?connection_return=1`,
  );
  await mount(
    <StrictMode>
      <WorkspaceConnectionReturn />
    </StrictMode>,
    locale === "zh-CN",
  );
  await waitFor(() =>
    expect(mock.tell.mock.calls.length + mock.toast.mock.calls.length).toBe(1),
  );
  const [call] = mock.tell.mock.calls;
  return call
    ? { synth: call[2], ...call[3], otherwise: call[4] }
    : { toast: mock.toast.mock.calls[0]![0] };
}

test("the card of the synth that has the account now says so", async () => {
  const told = await comeBack({ synth: NOVA, switched_on: true });
  expect(told).toMatchObject({
    synth: NOVA.id,
    connected: true,
    text: "Sample Mail is connected as kim@example.test. Nova can use it from your next message on.",
  });
  told.otherwise();
  expect(mock.toast).toHaveBeenCalledWith(told.text);
});

test("an account without a name leaves it out", async () => {
  expect((await comeBack({ synth: NOVA, switched_on: true }, null)).text).toBe(
    "Sample Mail is connected. Nova can use it from your next message on.",
  );
  cleanup();
  mock.tell.mockReset();
  expect(
    (await comeBack({ synth: null, switched_on: false }, null)).toast,
  ).toBe("Sample Mail is connected. It is not switched on for a synth.");
});

test("an account that was there already is told of the synth, not of everything else", async () => {
  expect(
    await comeBack({
      synth: NOVA,
      switched_on: false,
      outcome: "reconnected",
    }),
  ).toMatchObject({
    service: "sample-mail",
    connected: true,
    text: "Sample Mail is connected as kim@example.test. It is not switched on for a synth.",
  });
  cleanup();
  mock.tell.mockReset();
  expect(
    (
      await comeBack({
        synth: NOVA,
        switched_on: true,
        outcome: "reconnected",
      })
    ).text,
  ).toBe(
    "Sample Mail is connected as kim@example.test. Nova can use it from your next message on.",
  );
});

test("a synth that is out of reach by now has nothing switched on", async () => {
  expect(await comeBack({ synth: null, switched_on: false })).toEqual({
    toast:
      "Sample Mail is connected as kim@example.test. It is not switched on for a synth.",
  });
});

test("a cancelled sign-in changed nothing, and another refusal keeps its reason", async () => {
  expect(
    await comeBack({ synth: NOVA, outcome: "declined" }, "none"),
  ).toMatchObject({
    synth: NOVA.id,
    connected: false,
    text: "Sample Mail was not connected. Nothing has changed.",
  });
  cleanup();
  mock.tell.mockReset();
  const { text } = await comeBack(
    { synth: NOVA, outcome: "exchange-failed" },
    "none",
  );
  expect(text).toBe(
    "Sample Mail was not connected. Sample Mail did not finish the sign-in, so nothing was connected. Press Connect again.",
  );
});

test("a switch nobody recorded is claimed neither way", async () => {
  expect(await comeBack({ synth: NOVA })).toEqual({
    toast:
      "Sample Mail is connected as kim@example.test. Ask your question again to use it.",
  });
});

test("a sign-in begun elsewhere is told as before", async () => {
  expect(await comeBack({})).toEqual({
    toast:
      "Sample Mail is connected as kim@example.test. Ask your question again to use it.",
  });
});

test("the line has its Chinese words", async () => {
  expect(
    (
      await comeBack(
        { synth: NOVA, switched_on: true },
        "kim@example.test",
        "zh-CN",
      )
    ).text,
  ).toBe(
    "已使用 kim@example.test 连接 Sample Mail。从你的下一条消息开始，Nova 就可以使用它。",
  );
});
