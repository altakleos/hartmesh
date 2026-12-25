import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const mock = rs.hoisted(() => ({ load: rs.fn(), role: "admin" }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "default", system_role: mock.role } }),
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

import { ReconnectCards } from "@/components/workspace/connections/reconnect-cards";
import { ConnectionsSettingsPage } from "@/components/workspace/connections/settings-page";
import { SuggestedConnection } from "@/components/workspace/connections/suggested-connection";
import type { Connection, ReconnectCard } from "@/core/connections/types";

import {
  adminService,
  answer,
  connection,
  memberService,
  withdrawn,
} from "../../../../fixtures/connection-rows";

import { mount, openList, pageTitle } from "./support";

beforeEach(() => mock.load.mockReset());
afterEach(cleanup);

/** Every element with the letters of its own and what else a person is told by it. */
function outline(root: Element) {
  return [root, ...root.querySelectorAll("*")].flatMap((part) => {
    const own = [...part.childNodes]
      .filter((node) => node.nodeType === Node.TEXT_NODE)
      .map((node) => node.textContent)
      .join("|");
    const marks = ["role", "aria-label", "aria-disabled", "disabled"].flatMap(
      (name) =>
        part.hasAttribute(name) ? `${name}=${part.getAttribute(name)}` : [],
    );
    return own || marks.length
      ? [`${part.tagName.toLowerCase()} [${marks.join(", ")}] ${own}`]
      : [];
  });
}

const broken = (state_reason: Connection["state_reason"]) =>
  connection({
    state: "needs-reconnect",
    state_reason,
    account_label: "kim@example.test",
  });
/** What a connection could be before the provider had an app to offer. */
const HELD = [
  ["sample-mail", connection({ account_label: "kim@example.test" })],
  ["sample-notes", broken("token-refused")],
  ["sample-crm", broken("client-replaced")],
  ["sample-board", broken("secret-unreadable")],
  ["sample-desk", connection({ state: "switched-off" })],
] as const;

function services(admin: boolean, scope: "personal" | "company") {
  const row = (id: string, held: Connection | null) => {
    const changes = {
      [scope]:
        held && !admin && scope === "company" ? { state: held.state } : held,
      status: held?.state === "switched-off" ? "off" : "on",
    } as const;
    return admin ? adminService(id, 1, changes) : memberService(id, changes);
  };
  return [
    ...HELD.map(([id, held]) => row(id, held)),
    row("sample-calendar", null),
    withdrawn("sample-pay", admin ? 1 : undefined, {
      [scope]: connection({ state: "no-longer-offered" }),
    }),
  ];
}

const card = (service_id: string, scope: "personal" | "company") =>
  ({
    kind: "reconnect",
    service_id,
    service_name: service_id,
    scope,
    owner_user_id: scope === "personal" ? "default" : null,
  }) satisfies ReconnectCard;

for (const role of ["admin", "user"])
  for (const zh of [false, true]) {
    const admin = role === "admin";
    it(`draws a person's connections as before for an answer without the provider's app, ${role}, Chinese ${zh}`, async () => {
      mock.role = role;
      const rows = services(admin, "personal");
      const drawn: Record<string, string[]> = {};
      mock.load.mockResolvedValue(answer(rows, { administrator: admin }));
      await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
      await screen.findByRole("button", { name: "Sample Mail" });
      drawn.list = outline(document.querySelector("section")!.parentElement!);
      for (const { name } of rows) {
        fireEvent.click(screen.getByRole("button", { name }));
        const window = await screen.findByRole("dialog");
        drawn[name] = outline(window);
        fireEvent.keyDown(window, { key: "Escape" });
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      }
      expect(drawn).toMatchSnapshot();
    });

    it(`draws the company's connections as before, ${role}, Chinese ${zh}`, async () => {
      mock.role = role;
      const rows = services(admin, "company");
      const drawn: Record<string, string[]> = {};
      mock.load.mockResolvedValue(answer(rows, { administrator: admin }));
      await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
      const heading = zh ? "公司连接" : "Company connections";
      if (!admin) {
        const section = await screen.findByRole("region", { name: heading });
        expect(outline(section)).toMatchSnapshot();
        return;
      }
      const list = await openList(heading);
      drawn.list = outline(list);
      for (const details of within(list).getAllByRole("button", {
        name: zh ? /^详情/ : /^Details/,
      })) {
        fireEvent.click(details);
        const window = await screen.findByRole("dialog");
        drawn[details.getAttribute("aria-label")!] = outline(window);
        fireEvent.keyDown(window, { key: "Escape" });
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      }
      expect(drawn).toMatchSnapshot();
    });

    it(`draws the cards in a chat as before, ${role}, Chinese ${zh}`, async () => {
      mock.role = role;
      mock.load.mockResolvedValue(
        answer(
          services(admin, "personal").map((row, place) => ({
            ...row,
            company: services(admin, "company")[place]!.company,
          })),
          { administrator: admin },
        ),
      );
      const ids = [
        ...HELD.map(([id]) => id),
        "sample-calendar",
        "sample-pay",
        "sample-nowhere",
      ];
      await mount(
        <main>
          <ReconnectCards
            cards={ids.flatMap((id) => [
              card(id, "personal"),
              card(id, "company"),
            ])}
          />
          {ids.map((serviceId) => (
            <SuggestedConnection
              key={serviceId}
              threadId="thread"
              card={{ callId: serviceId, serviceId, serviceName: serviceId }}
            />
          ))}
        </main>,
        zh,
      );
      const place = screen.getByRole("main");
      await waitFor(() =>
        expect(within(place).getAllByRole("complementary")).toHaveLength(
          2 * ids.length + 1,
        ),
      );
      expect(outline(place)).toMatchSnapshot();
    });
  }
