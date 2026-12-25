import { afterEach, expect, it, rs } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const mock = rs.hoisted(() => ({ load: rs.fn() }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "default", system_role: "admin" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useFeatures: () => ({ data: false }),
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));
rs.mock("@/core/connections/api", () => ({ loadConnections: mock.load }));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: rs.fn() }) }));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/components/workspace/settings/tool-settings-page", () => ({
  ToolSettingsPage: () => null,
}));

import { ConnectionsSettingsPage } from "@/components/workspace/connections/settings-page";
import type { ServiceView } from "@/core/connections/types";

import {
  adminService,
  answer,
  connection,
} from "../../../../fixtures/connection-rows";

import { mount, openList, pageTitle } from "./support";

afterEach(cleanup);

/** Every element with the letters of its own and what else a person is told by it. */
function outline(root: HTMLElement) {
  return [root, ...root.querySelectorAll<HTMLElement>("*")].flatMap((part) => {
    const own = [...part.childNodes]
      .filter((node) => node.nodeType === Node.TEXT_NODE)
      .map((node) => node.textContent)
      .join("|");
    const marks = [
      "role",
      "type",
      "aria-label",
      "aria-checked",
      "aria-disabled",
      "aria-expanded",
      "disabled",
      "readonly",
      "href",
    ].flatMap((name) =>
      part.hasAttribute(name) ? `${name}=${part.getAttribute(name)}` : [],
    );
    if (part instanceof HTMLInputElement) marks.push(`value=${part.value}`);
    return own || marks.length
      ? [`${part.tagName.toLowerCase()} [${marks.join(", ")}] ${own}`]
      : [];
  });
}

function rows() {
  const as = (
    id: string,
    count: number,
    state: NonNullable<ServiceView["setup"]>["state"],
    changes: Partial<ServiceView> = {},
  ) => {
    const row = adminService(id, count, changes);
    return { ...row, setup: { ...row.setup!, state } };
  };
  return [
    as("sample-mail", 5, "ready"),
    as("sample-calendar", 3, "refused", { status: "being-set-up" }),
    as("sample-crm", 0, "needed", { status: "being-set-up" }),
    adminService("sample-notes", 2, { status: "off" }),
    adminService("sample-pay", 1, { company: connection({ method: "key" }) }),
  ];
}

for (const zh of [false, true])
  it(`draws the services and their windows as before for an answer without the provider's app, Chinese ${zh}`, async () => {
    const drawn: Record<string, string[]> = {};
    mock.load.mockResolvedValue(answer(rows()));
    await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
    const list = await openList(zh ? "服务" : "Services");
    drawn.list = outline(list);
    const change = (zh ? "更改设置：" : "Change setup: ") + "Sample Mail";
    fireEvent.click(within(list).getByRole("button", { name: change }));
    const form = await screen.findByRole("dialog");
    drawn.form = outline(form);
    fireEvent.click(
      within(form).getByRole("button", {
        name: zh ? "移除设置" : "Remove setup",
      }),
    );
    // The question stands in place of the form.
    await waitFor(() => expect(form.isConnected).toBe(false));
    drawn.question = outline(screen.getByRole("dialog"));
    expect(drawn).toMatchSnapshot();
  });
