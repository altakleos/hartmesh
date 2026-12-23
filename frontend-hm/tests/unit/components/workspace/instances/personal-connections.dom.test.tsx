import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const state = rs.hoisted(() => ({ role: "user" }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "kim",
      system_role: state.role,
      permissions: ["agents:read", "agents:write"],
    },
  }),
}));
const features = rs.hoisted(() => ({
  useAgentInstances: () => ({ connections: true }),
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));
rs.mock("@/core/features", () => features);
rs.mock("@/core/features/hooks", () => features);
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  request: rs.fn(),
}));

import { PersonalConnections } from "@/components/workspace/instances/personal-connections";
import * as api from "@/core/agent-instances/api";
import type { PersonalGrant } from "@/core/agent-instances/connections";

import { synthView } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const grant = (changes: Partial<PersonalGrant> = {}): PersonalGrant => ({
  service_id: "sample-mail",
  name: "Sample Mail",
  account_label: "kim@example.test",
  state: "connected",
  granted: false,
  granted_at: null,
  limited: false,
  ...changes,
});
let rows: PersonalGrant[];
beforeEach(() => {
  state.role = "user";
  rows = [grant()];
  rs.mocked(api.request)
    .mockReset()
    .mockImplementation(async () => ({ connections: rows }) as never);
});
afterEach(cleanSynth);

const show = (locale?: "zh-CN") =>
  renderSynth(<PersonalConnections instance={synthView()} />, locale);
const flip = () => screen.findByRole<HTMLButtonElement>("switch");

test.each([
  ["connected", "Connected", "已连接", true],
  ["needs-reconnect", "Needs reconnecting", "需要重新连接", true],
  ["switched-off", "Switched off by an administrator", "已被管理员关闭", false],
  ["no-longer-offered", "Not available", "不可用", false],
  ["app-unavailable", "Not available right now", "目前不可用", true],
  [
    "private-not-allowed",
    "Private accounts are not allowed",
    "不允许使用私人账号",
    true,
  ],
] as const)(
  "says beside the account how the connection is: %s",
  async (is, en, zh, enabled) => {
    rows = [grant({ state: is })];
    for (const locale of [undefined, "zh-CN"] as const) {
      // A language other than English is loaded on first use.
      const view = await act(async () => show(locale));
      await flip();
      const item = screen.getByRole("listitem");
      expect(within(item).getByText("Sample Mail").tagName).toBe("BDI");
      expect(
        within(item).getByText(`kim@example.test · ${locale ? zh : en}`),
      ).toBeDefined();
      expect((await flip()).disabled).toBe(!enabled);
      view.unmount();
    }
  },
);

test("leaves the account out where it has no name, and says what a limited one may do", async () => {
  rows = [
    grant({
      account_label: null,
      limited: true,
      limit_note: { en: "Only {service} reads.", zh: "只读" },
    }),
  ];
  show();
  await flip();
  expect(screen.getByText("Connected")).toBeDefined();
  expect(screen.getByText("Only Sample Mail reads.")).toBeDefined();
});

test.each([
  [true, ""],
  [false, "That did not work, and nothing was changed. Try again."],
])(
  "a switch whose answer was lost shows what became of it, done: %s",
  async (done, told) => {
    show();
    const control = await flip();
    rs.mocked(api.request).mockImplementation(async (_, init) => {
      if (!init?.method) return { connections: rows } as never;
      rows = [grant({ granted: done })];
      throw new TypeError("offline");
    });
    control.focus();
    fireEvent.click(control);
    await waitFor(() =>
      expect(screen.queryByRole("alert")?.textContent ?? "").toBe(told),
    );
    await waitFor(() =>
      expect(control.getAttribute("aria-checked")).toBe(String(done)),
    );
    expect(document.activeElement).toBe(control);
  },
);

test("a slow switch keeps the focus and is pressed once, and a refused one says why", async () => {
  show();
  const control = await flip();
  let refuse!: (cause: Error) => void;
  rs.mocked(api.request).mockImplementation(async (_, init) =>
    init?.method
      ? new Promise<never>((_resolve, reject) => (refuse = reject))
      : ({ connections: rows } as never),
  );
  const writes = () =>
    rs.mocked(api.request).mock.calls.filter(([, init]) => init?.method);
  control.focus();
  fireEvent.click(control);
  await waitFor(() => expect(writes()).toHaveLength(1));
  expect(control.disabled).toBe(false);
  expect(control.getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(control);
  expect(writes()).toHaveLength(1);
  await act(async () =>
    refuse(new api.InstanceApiError(409, "", "service-off")),
  );
  expect(screen.getByRole("alert").textContent).toBe(
    "Sample Mail is switched off for your company. Ask an administrator to switch it on.",
  );
  expect(document.activeElement).toBe(control);
  expect(control.getAttribute("aria-disabled")).not.toBe("true");
});
