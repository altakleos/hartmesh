import { describe, expect, it } from "@rstest/core";

import {
  canReconnect,
  connectionCards,
  serviceGroups,
  signInReturnPath,
  suggestedServices,
} from "@/core/connections/presentation";
import type { ServiceView } from "@/core/connections/types";

const service = {
  service_id: "gmail",
  name: "Gmail",
  category: "mail-and-calendar",
  status: "being-set-up",
  offered: { personal: "sign-in", company: "sign-in" },
  personal: { state: "needs-reconnect", state_reason: "token-refused" },
} as ServiceView;
describe("account connections", () => {
  it("matches a suggestion to its tool call when rendering saved history", () => {
    const result = {
      type: "tool",
      name: "suggest_connection",
      tool_call_id: "offer-1",
      artifact: {
        connection_card: {
          kind: "connect",
          service_id: "gmail",
          service_name: "Gmail",
        },
      },
    };
    expect([
      ...suggestedServices([
        result,
        { ...result, type: "ai", tool_call_id: "generated" },
        { ...result, name: "search", tool_call_id: "unrelated" },
        { ...result, tool_call_id: undefined },
      ]).values(),
    ]).toEqual([
      { callId: "offer-1", serviceId: "gmail", serviceName: "Gmail" },
    ]);
  });
  it("groups available company accounts before retained accounts, even in the same category", () => {
    const active = {
      ...service,
      status: "on" as const,
      service_id: "calendar",
    };
    const retained = { ...service, company: { state: "connected" as const } };
    const other = { ...active, service_id: "linear", category: "projects" };
    expect(serviceGroups([retained, active, other], "company", null)).toEqual([
      ["mail-and-calendar", [active]],
      ["projects", [other]],
      ["mail-and-calendar", [retained]],
    ]);
  });
  it("keeps an existing account during service setup without offering a new one", () => {
    expect(
      serviceGroups(
        [service, { ...service, service_id: "calendar", personal: null }],
        "personal",
        null,
      )[0]?.[1],
    ).toEqual([service]);
    expect(canReconnect(service, service.personal!, false)).toBe(false);
    expect(canReconnect(service, service.personal!, true)).toBe(true);
  });
  it("collects each confirmed artifact candidate once and ignores text and other people's accounts", () => {
    const card = {
      kind: "reconnect",
      service_id: "gmail",
      service_name: "Gmail",
      scope: "personal",
      owner_user_id: "ana",
    };
    const message = { type: "tool", artifact: { connection_card: card } };
    expect(
      connectionCards([message, message, { ...message, type: "ai" }], "ana"),
    ).toEqual([card]);
    expect(connectionCards([message], "ben")).toEqual([]);
    expect(
      connectionCards([{ type: "ai", content: JSON.stringify(card) }], "ana"),
    ).toEqual([]);
  });
  it("retains conversation addresses and removes prior return markers before starting sign-in", () => {
    expect(
      signInReturnPath(
        "/workspace/chats/one",
        "?connection_return=1&foo=bar",
        false,
      ),
    ).toBe("/workspace/chats/one?foo=bar");
    expect(signInReturnPath("/workspace", "?settings=tools", true)).toBe(
      "/workspace?settings=connections",
    );
  });
});
