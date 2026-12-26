import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const mock = rs.hoisted(() => ({
  role: "user",
  load: rs.fn(),
  start: rs.fn(),
  check: rs.fn(),
  disconnect: rs.fn(),
  toast: rs.fn(),
  seen: ["", new URLSearchParams()] as [string, URLSearchParams],
}));
rs.mock("sonner", () => ({ toast: mock.toast }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "default", system_role: mock.role } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));
rs.mock("@/core/connections/api", () => ({
  loadConnections: mock.load,
  signIn: mock.start,
  checkConnection: mock.check,
  disconnect: mock.disconnect,
}));
rs.mock("next/navigation", () => ({
  usePathname: () => window.location.pathname,
  useRouter: () => ({
    push: rs.fn(),
    replace: (address: string) =>
      window.history.replaceState(null, "", address),
  }),
  useSearchParams: () => {
    const query = window.location.search;
    if (mock.seen[0] !== query) mock.seen = [query, new URLSearchParams(query)];
    return mock.seen[1];
  },
}));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/components/workspace/settings/tool-settings-page", () => ({
  ToolSettingsPage: () => null,
}));

import { ReconnectCards } from "@/components/workspace/connections/reconnect-cards";
import { ConnectionsSettingsPage } from "@/components/workspace/connections/settings-page";
import { SuggestedConnection } from "@/components/workspace/connections/suggested-connection";
import { WorkspaceConnectionReturn } from "@/components/workspace/connections/workspace-return";
import { syncSettingsLocation } from "@/components/workspace/settings/settings-dialog-store";
import { InstanceApiError } from "@/core/agent-instances/api";
import type {
  Connection,
  Connections,
  ServiceView,
} from "@/core/connections/types";
import { connectionRefusalsEn } from "@/core/i18n/locales/connection-refusals";
import { connectionRefusalsZh } from "@/core/i18n/locales/connection-refusals-zh";

import {
  adminService,
  answer,
  connection,
  memberService,
} from "../../../../fixtures/connection-rows";

import { mount, openList, pageTitle, readRow } from "./support";

const KIM = "kim@example.test";

beforeEach(() => {
  mock.role = "user";
  for (const call of [mock.load, mock.start, mock.check, mock.disconnect])
    call.mockReset();
  mock.toast.mockReset();
});
afterEach(cleanup);

const held = (changes: Partial<Connection> = {}) =>
  connection({ account_label: KIM, ...changes });
const unavailable = {
  state: "app-unavailable",
  state_reason: "app-unavailable",
} as const;
const privateAccount = {
  state: "private-not-allowed",
  state_reason: "private-not-allowed",
} as const;
const replaced = {
  state: "needs-reconnect",
  state_reason: "client-replaced",
} as const;
/** Its own app is gone: it stops within the hour. */
const removed = { other_app: true, app_removed: true } as const;

const service = (admin: boolean, changes: Partial<ServiceView>) =>
  admin
    ? adminService("sample-mail", 1, changes)
    : memberService("sample-mail", changes);
const serve = (row: ServiceView, changes: Partial<Connections> = {}) =>
  mock.load.mockResolvedValue(
    answer([row], { administrator: mock.role === "admin", ...changes }),
  );
/** What a window offers, without what every window has. */
const offers = (window: HTMLElement) =>
  within(window)
    .getAllByRole("button")
    .map((button) => button.textContent)
    .filter((name) => !["Close", "关闭"].includes(name));
const button = (window: HTMLElement, name: string) =>
  within(window).getByRole("button", { name });

for (const zh of [false, true])
  for (const role of ["admin", "user"]) {
    const say = (en: string, cn: string) => (zh ? cn : en);
    const admin = role === "admin";
    const connectedAs = say(`Connected as ${KIM} since`, `以 ${KIM} 连接`);
    const works = say(
      "Works. Sign in again when it suits you",
      "可正常使用。方便时请重新登录",
    );
    const again = say("Sign in again", "重新登录");
    const workAccount = say("Use a work account", "使用工作账号");
    const reconnect = say("Reconnect", "重新连接");
    const check = say("Check", "检查");
    const disconnect = say("Disconnect", "断开连接");
    const done = say("Done", "完成");
    const notNow = say("Not available right now", "目前不可用");
    const refused = say(
      "Private accounts are not allowed",
      "不允许使用私人账号",
    );
    const newSignIn = say(
      "Sample Mail has a new sign-in. Yours still works. Sign in again when it suits you; nothing else changes.",
      "Sample Mail 有了新的登录方式。你的连接仍可使用。方便时请重新登录，其他都不变。",
    );
    const stops = say("Stops soon. Sign in again", "即将停止。请重新登录");
    const stopsOwn = say(
      "The sign-in of Sample Mail was changed. This connection stops within about an hour. Sign in again; nothing else changes.",
      "Sample Mail 的登录方式已更改。此连接会在约一小时内停止。请重新登录，其他都不变。",
    );
    const ended = admin
      ? say(
          "Sample Mail isn't available right now, so nothing uses this connection. It is kept. Ask Example, or use your own Sample Suite app: under Services, open Details.",
          "Sample Mail 目前不可用，因此不会使用此连接。连接会保留。请联系 Example，或使用自己的 Sample Suite 应用：在“服务”中打开“详情”。",
        )
      : say(
          "Sample Mail isn't available right now, so nothing uses this connection. It is kept. Ask an administrator.",
          "Sample Mail 目前不可用，因此不会使用此连接。连接会保留。请联系管理员。",
        );
    const cannotSignIn = admin
      ? say(
          "Signing in to Sample Mail isn't available right now. Ask Example, or use your own Sample Suite app: under Services, open Details.",
          "目前无法登录 Sample Mail。请联系 Example，或使用自己的 Sample Suite 应用：在“服务”中打开“详情”。",
        )
      : say(
          "Signing in to Sample Mail isn't available right now. Ask an administrator.",
          "目前无法登录 Sample Mail。请联系管理员。",
        );
    const privateForPeople = (account: string) =>
      say(
        `${account} is a private Sample Suite account, and your company allows only work accounts. Nothing uses this connection. It is kept.`,
        `${account} 是私人 Sample Suite 账号，而贵公司只允许工作账号。不会使用此连接。连接会保留。`,
      );
    const privateForAdmin = (account: string) =>
      say(
        `${account} is a private Sample Suite account, so nothing uses this connection. It is kept. To allow private accounts, open Details at Sample Mail under Services.`,
        `${account} 是私人 Sample Suite 账号，因此不会使用此连接。连接会保留。如需允许私人账号，请在“服务”中打开 Sample Mail 的“详情”。`,
      );
    const privateHelp = (account = KIM) =>
      admin ? privateForAdmin(account) : privateForPeople(account);

    describe(`a person's own connection, ${role}, Chinese ${zh}`, () => {
      it.each<
        [
          string,
          ServiceView["sign_in_state"],
          Partial<Connection>,
          string,
          string | null,
          string[],
        ]
      >([
        ["of the own app in use", undefined, {}, KIM, null, [check]],
        [
          "of the own app, the provider's in use",
          "open",
          { other_app: true },
          works,
          newSignIn,
          [again, check],
        ],
        [
          "of the own app that was removed",
          "open",
          removed,
          stops,
          stopsOwn,
          [again, check],
        ],
        [
          "of the own app that was removed, new sign-ins stopped",
          "stopped",
          removed,
          stops,
          stopsOwn + cannotSignIn,
          [check],
        ],
        [
          "of the own app that was removed, the provider's ended",
          "ended",
          removed,
          stops,
          stopsOwn + cannotSignIn,
          [check],
        ],
        [
          "of the own app, new sign-ins stopped",
          "stopped",
          { other_app: true },
          KIM,
          null,
          [check],
        ],
        [
          "of the own app, the provider's ended",
          "ended",
          { other_app: true },
          KIM,
          null,
          [check],
        ],
        ["of the provider's app in use", "open", {}, KIM, null, [check]],
        ["of the provider's app, stopped", "stopped", {}, KIM, null, [check]],
        [
          "of the provider's app, ended",
          "ended",
          unavailable,
          notNow,
          ended,
          [],
        ],
        [
          "of a private account",
          "open",
          privateAccount,
          refused,
          privateHelp(),
          [workAccount],
        ],
        [
          "of a private account without a name",
          "open",
          { ...privateAccount, account_label: null },
          refused,
          privateHelp(say("This", "此账号")),
          [workAccount],
        ],
        [
          "of a private account while stopped",
          "stopped",
          privateAccount,
          refused,
          privateHelp(),
          [],
        ],
        [
          "of a private account, the own app in use",
          undefined,
          { ...privateAccount, other_app: true },
          refused,
          // "Details" with its switch is not there then.
          privateForPeople(KIM),
          [again],
        ],
        [
          "of the provider's app, the own one in use",
          undefined,
          { other_app: true },
          works,
          newSignIn,
          [again, check],
        ],
        [
          "that must be made again",
          "open",
          replaced,
          say("Needs reconnecting", "需要重新连接"),
          say(
            "The setup of Sample Mail on this installation was changed",
            "本系统中 Sample Mail 的设置已更改",
          ),
          [reconnect],
        ],
        [
          "that cannot be made again now",
          "stopped",
          replaced,
          say("Needs reconnecting", "需要重新连接"),
          cannotSignIn,
          [],
        ],
      ])("reads: %s", async (_, state, changes, line, help, acts) => {
        mock.role = role;
        serve(
          service(admin, {
            personal: held(changes),
            ...(state && { sign_in_state: state }),
          }),
        );
        await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
        const entry = await screen.findByRole("button", {
          name: "Sample Mail",
        });
        const said = document.getElementById(
          entry.getAttribute("aria-describedby")!,
        )!;
        expect(said.textContent).toBe(line);
        const marked =
          changes.state === "needs-reconnect" || !!changes.app_removed;
        expect(said.classList.contains("text-warn")).toBe(marked);
        fireEvent.click(entry);
        const window = await screen.findByRole("dialog");
        expect(!!window.querySelector(".bg-warn-bg > svg")).toBe(marked);
        const repairs = acts.includes(reconnect);
        expect(offers(window)).toEqual([
          ...acts.filter((name) => name !== reconnect),
          disconnect,
          repairs ? reconnect : done,
        ]);
        if (help) expect(window.textContent).toContain(help);
        else {
          expect(window.textContent).toContain(connectedAs);
          expect(window.textContent).not.toContain(again);
        }
        if (acts.length !== 1 || acts[0] !== check)
          expect(document.activeElement).toBe(
            button(window, repairs ? reconnect : done),
          );
      });

      it.each(["stopped", "ended"] as const)(
        "says why a service cannot be connected while its app is %s",
        async (state) => {
          mock.role = role;
          serve(service(admin, { sign_in_state: state }));
          await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
          const entry = await screen.findByRole("button", {
            name: "Sample Mail",
          });
          expect(
            document.getElementById(entry.getAttribute("aria-describedby")!)!
              .textContent,
          ).toBe(notNow);
          fireEvent.click(entry);
          const window = await screen.findByRole("dialog");
          expect(offers(window)).toEqual([done]);
          expect(window.textContent).toContain(cannotSignIn);
        },
      );
    });

    const company = say("Company connections", "公司连接");
    it.each<[string, Partial<Connections>, Partial<ServiceView>, string]>([
      [
        "without an address to come back to",
        { reason: "no-public-host" },
        {},
        admin
          ? say(
              "Connecting services is not available on this installation. Ask Example to fix this.",
              "当前系统无法连接服务。请联系 Example 修复此问题。",
            )
          : say(
              "Connecting services is not available right now. Ask an administrator.",
              "目前无法连接服务。请联系管理员。",
            ),
      ],
      [
        "without any app",
        {},
        { status: "being-set-up" },
        admin
          ? say(
              "Sample Mail is not set up right now. Press Set up or Change setup beside it under Services.",
              "Sample Mail 目前未完成设置。请在「服务」中点击它旁边的“设置”或“更改设置”。",
            )
          : say(
              "Sample Mail is not set up for your company right now. Ask an administrator to set it up, then sign in again.",
              "公司目前未完成 Sample Mail 的设置。请联系管理员完成设置，然后重新登录。",
            ),
      ],
    ])(
      `a connection that stops says whom to ask ${"%s"}, ${role}, Chinese ${zh}`,
      async (_, answered, changes, ask) => {
        mock.role = role;
        serve(
          service(admin, {
            personal: held(removed),
            ...(admin && { company: held(removed) }),
            ...changes,
          }),
          answered,
        );
        await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
        fireEvent.click(
          await screen.findByRole("button", { name: "Sample Mail" }),
        );
        const window = await screen.findByRole("dialog");
        expect(window.textContent).toContain(stopsOwn + ask);
        expect(offers(window)).toEqual([check, disconnect, done]);
        if (!admin) return;
        fireEvent.click(button(window, done));
        const list = await openList(company);
        expect(readRow(list, "Sample Mail").under).toEqual([ask]);
        fireEvent.click(
          button(list, say("Details: Sample Mail", "详情：Sample Mail")),
        );
        expect((await screen.findByRole("dialog")).textContent).toContain(ask);
      },
    );

    it(`an answer that belongs to nobody any more says what is true of every connection, ${role}, Chinese ${zh}`, async () => {
      mock.role = role;
      window.history.replaceState(
        null,
        "",
        "/workspace?connection_return=invalid",
      );
      await mount(<WorkspaceConnectionReturn />, zh);
      await waitFor(() =>
        expect(mock.toast).toHaveBeenCalledWith(
          say(
            "This sign-in could not be completed here, so nothing was changed. Try again.",
            "此次登录无法在此完成，未做任何更改。请重试。",
          ),
        ),
      );
    });

    if (admin)
      describe(`the company's connection, Chinese ${zh}`, () => {
        const newCompanySignIn = say(
          "Sample Mail has a new sign-in. This connection still works. Sign in again with the company's account when it suits you; nothing else changes.",
          "Sample Mail 有了新的登录方式。此连接仍可使用。方便时请用公司账号重新登录，其他都不变。",
        );
        const details = say("Details", "详情");
        const stopsCompany = say(
          "The sign-in of Sample Mail was changed. This connection stops within about an hour. Sign in again with the company's account; nothing else changes.",
          "Sample Mail 的登录方式已更改。此连接会在约一小时内停止。请用公司账号重新登录，其他都不变。",
        );
        it.each<
          [
            string,
            ServiceView["sign_in_state"],
            Partial<Connection> | null,
            string,
            string[],
            string | null,
            string?,
          ]
        >([
          [
            "moved",
            "open",
            { other_app: true },
            works,
            [again, details],
            newCompanySignIn,
          ],
          [
            "moved, stopped",
            "stopped",
            { other_app: true },
            KIM,
            [details],
            null,
          ],
          ["moved, ended", "ended", { other_app: true }, KIM, [details], null],
          [
            "removed",
            "open",
            removed,
            stops,
            [again, details],
            stopsCompany,
            stopsCompany,
          ],
          [
            "removed, stopped",
            "stopped",
            removed,
            stops,
            [details],
            stopsCompany + cannotSignIn,
            cannotSignIn,
          ],
          [
            "moved, the own app in use",
            undefined,
            { other_app: true },
            works,
            [again, details],
            newCompanySignIn,
          ],
          ["stopped", "stopped", {}, KIM, [details], null],
          ["ended", "ended", unavailable, notNow, [details], ended],
          [
            "private",
            "open",
            privateAccount,
            refused,
            [workAccount, details],
            privateForAdmin(KIM),
          ],
          [
            "private, stopped",
            "stopped",
            privateAccount,
            refused,
            [details],
            privateForAdmin(KIM),
          ],
          [
            "private, the own app in use",
            undefined,
            { ...privateAccount, other_app: true },
            refused,
            [again, details],
            privateForPeople(KIM),
          ],
          [
            "none, open",
            "open",
            null,
            say("Not connected", "未连接"),
            [say("Connect", "连接")],
            null,
          ],
          ["none, stopped", "stopped", null, notNow, [], null],
          ["none, ended", "ended", null, notNow, [], null],
        ])("reads: %s", async (_, state, changes, line, links, help, under) => {
          mock.role = role;
          serve(
            service(true, {
              company: changes && held(changes),
              ...(state && { sign_in_state: state }),
            }),
          );
          await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
          const entry = await screen.findByRole("button", { name: company });
          const summary = document.getElementById(
            entry.getAttribute("aria-describedby")!,
          )!;
          expect(summary.classList.contains("text-warn")).toBe(!!under);
          if (under) expect(summary.textContent).toBe(stops);
          const list = await openList(company);
          const read = readRow(list, "Sample Mail");
          expect(read.state).toBe(line);
          expect(read.links.map(([label]) => label)).toEqual(links);
          expect(read.under).toEqual(under ? [under] : []);
          if (!changes) return;
          fireEvent.click(
            button(list, details + say(": ", "：") + "Sample Mail"),
          );
          const window = await screen.findByRole("dialog");
          expect(!!window.querySelector(".bg-warn-bg > svg")).toBe(!!under);
          expect(offers(window)).toEqual([
            ...links.filter((label) => label !== details),
            ...(changes.state ? [] : [check]),
            disconnect,
            done,
          ]);
          if (help) expect(window.textContent).toContain(help);
          else expect(window.textContent).not.toContain(newCompanySignIn);
        });

        it.each([
          [{}, say("connected", "已连接")],
          [replaced, say("Needs reconnecting", "需要重新连接")],
          [unavailable, notNow],
          [privateAccount, refused],
        ])(
          "stands in the list of services with its state: %j",
          async (changes, line) => {
            mock.role = role;
            serve(
              service(true, {
                offered: { personal: null, company: "sign-in" },
                company: held(changes),
                sign_in_state: "open",
              }),
            );
            await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
            const list = await openList(say("Services", "服务"));
            expect(readRow(list, "Sample Mail").state).toMatch(
              new RegExp(` · ${line}$`),
            );
          },
        );

        it("says that a broken one cannot be made again now", async () => {
          mock.role = role;
          serve(
            service(true, { company: held(replaced), sign_in_state: "ended" }),
          );
          await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
          const read = readRow(await openList(company), "Sample Mail");
          expect(read.links.map(([label]) => label)).toEqual([details]);
          expect(read.under).toEqual([cannotSignIn]);
        });
      });
    else
      it.each([
        ["app-unavailable", notNow],
        ["private-not-allowed", refused],
      ] as const)(
        `shows everybody else a company connection that is ${"%s"}, Chinese ${zh}`,
        async (state, line) => {
          serve(service(false, { company: { state }, sign_in_state: "open" }));
          await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
          const section = await screen.findByRole("region", { name: company });
          expect(within(section).getByText(line)).toBeDefined();
          expect(within(section).queryByRole("button")).toBeNull();
        },
      );

    describe(`back from signing in, ${role}, Chinese ${zh}`, () => {
      const notConnected = say(
        "Sample Mail was not connected.",
        "Sample Mail 未连接。",
      );
      const choose = (account: string) =>
        admin
          ? say(
              `Sample Mail was not connected. ${account} is a private Sample Suite account. Choose a work account. Or allow private accounts: open Details at Sample Mail under Services.`,
              `未连接 Sample Mail。${account} 是私人 Sample Suite 账号。请选择工作账号，或允许私人账号：在“服务”中打开 Sample Mail 的“详情”。`,
            )
          : say(
              `Sample Mail was not connected. ${account} is a private Sample Suite account. Choose your work account, or ask an administrator to allow private ones.`,
              `未连接 Sample Mail。${account} 是私人 Sample Suite 账号。请选择你的工作账号，或请管理员允许私人账号。`,
            );
      const later = admin
        ? say(
            "Signing in to Sample Mail does not work right now, so nothing was changed. Try again in a few minutes. If it goes on, tell Example.",
            "目前无法登录 Sample Mail，因此未做任何更改。请几分钟后重试。如果问题持续，请告知 Example。",
          )
        : say(
            "Signing in to Sample Mail does not work right now, so nothing was changed. Try again in a few minutes.",
            "目前无法登录 Sample Mail，因此未做任何更改。请几分钟后重试。",
          );
      const cancelled = say(
        "You did not allow Workbench to use Sample Mail, so nothing was connected. Press Connect again if you want to.",
        "你没有允许 Workbench 使用 Sample Mail，因此未建立连接。如需连接，请重新点击“连接”。",
      );
      const still = say(
        "Nothing was changed. Sample Mail is still connected.",
        "没有任何更改。Sample Mail 仍保持连接。",
      );
      const chooseAgain = (account: string) =>
        `${still} ${choose(account).replace(say("Sample Mail was not connected. ", "未连接 Sample Mail。"), "")}`;
      const laterAgain = admin
        ? say(
            "Signing in to Sample Mail does not work right now. Try again in a few minutes. If it goes on, tell Example.",
            "目前无法登录 Sample Mail。请几分钟后重试。如果问题持续，请告知 Example。",
          )
        : say(
            "Signing in to Sample Mail does not work right now. Try again in a few minutes.",
            "目前无法登录 Sample Mail。请几分钟后重试。",
          );
      /** What is said for the first time, or where the connection is broken; then where it still works. */
      const outcomes = [
        [
          "private-account",
          "home@example.test",
          choose("home@example.test"),
          chooseAgain("home@example.test"),
        ],
        [
          "private-account",
          undefined,
          choose(say("This", "此账号")),
          chooseAgain(say("This", "此账号")),
        ],
        [
          "sign-in-stopped",
          undefined,
          `${notConnected} ${cannotSignIn}`,
          `${still} ${cannotSignIn}`,
        ],
        [
          "sign-in-unreachable",
          undefined,
          `${notConnected} ${later}`,
          `${still} ${laterAgain}`,
        ],
        ["declined", undefined, `${notConnected} ${cancelled}`, still],
      ] as const;
      for (const before of [
        null,
        held({ other_app: true }),
        held(removed),
        held(replaced),
      ])
        for (const scope of admin
          ? (["personal", "company"] as const)
          : (["personal"] as const))
          it.each(outcomes)(
            `tells of %s, account %s, ${scope}, ${before ? `again: ${before.state}, ${!!before.app_removed}` : "for the first time"}`,
            async (outcome, account, first, again_) => {
              const works = before?.state === "connected";
              const notice = works ? again_ : first;
              mock.role = role;
              const row = service(admin, {
                [scope]: before,
                sign_in_state: "open",
              });
              const returned = {
                service_id: "sample-mail",
                scope,
                outcome,
                detail: null,
                ...(account && { account }),
              };
              mock.load.mockImplementation(
                async (_signal?: unknown, once?: boolean) =>
                  answer([row], {
                    administrator: admin,
                    returned: once ? returned : null,
                  }),
              );
              window.history.replaceState(
                null,
                "",
                "/workspace/chats/new?settings=connections&connection_return=1",
              );
              syncSettingsLocation();
              await mount(
                <>
                  <WorkspaceConnectionReturn />
                  <ConnectionsSettingsPage title={pageTitle} />
                </>,
                zh,
              );
              const told = await screen.findByText(notice);
              expect(told.closest('[role="status"]')).not.toBeNull();
              const name =
                scope === "personal"
                  ? "Sample Mail"
                  : before
                    ? (works ? again : reconnect) +
                      say(": ", "：") +
                      "Sample Mail"
                    : say(
                        "Connect for the company: Sample Mail",
                        "为公司连接：Sample Mail",
                      );
              // A first sign-in that was cancelled leaves the page where it was.
              if (outcome === "declined" && !works && scope === "personal")
                return;
              await waitFor(() =>
                expect(document.activeElement).toBe(
                  screen.getByRole("button", { name }),
                ),
              );
            },
          );

      const sentences = zh ? connectionRefusalsZh : connectionRefusalsEn;
      it.each(
        Object.keys(sentences).filter((code) => !code.endsWith("ForAdmin")),
      )(
        "never says of a connection that works that it is not there: %s",
        async (outcome) => {
          mock.role = role;
          const at = "/workspace/chats/c-1?connection_return=1";
          window.history.replaceState(null, "", at);
          mock.load.mockResolvedValue(
            answer([service(admin, { personal: held({ other_app: true }) })], {
              administrator: admin,
              returned: {
                service_id: "sample-mail",
                scope: "personal",
                outcome,
                detail: "slow down",
              },
            }),
          );
          await mount(<WorkspaceConnectionReturn />, zh);
          await waitFor(() => expect(mock.toast).toHaveBeenCalledTimes(1));
          const said = String(mock.toast.mock.calls[0]![0]);
          expect(said.startsWith(still)).toBe(true);
          const after = said.slice(still.length);
          if (outcome === "declined") expect(after).toBe("");
          else {
            expect(after.length).toBeGreaterThan(5);
            expect(after.includes("slow down")).toBe(admin);
          }
          expect(after).not.toMatch(
            /not connected|nothing was|Press Connect|connect it again|\{|未连接|未建立|未做任何|“连接”|重新连接/,
          );
        },
      );
    });

    describe(`in a chat, ${role}, Chinese ${zh}`, () => {
      const card = (scope: "personal" | "company") => ({
        kind: "reconnect" as const,
        service_id: "sample-mail",
        service_name: "Sample Mail",
        scope,
        owner_user_id: scope === "personal" ? "default" : null,
      });
      const endedLine = say(
        "Sample Mail isn't available right now. " +
          (admin ? "Ask Example." : "Ask an administrator."),
        "Sample Mail 目前不可用。" +
          (admin ? "请联系 Example。" : "请联系管理员。"),
      );
      for (const scope of ["personal", "company"] as const)
        it.each([
          ["broken, stopped", "stopped", replaced, cannotSignIn],
          ["broken, ended", "ended", replaced, cannotSignIn],
          ["not available", "ended", unavailable, endedLine],
          ["private", "open", privateAccount, ""],
        ] as const)(
          `draws no card where reconnecting does not help: ${scope}, %s`,
          async (_, sign_in_state, changes, line) => {
            mock.role = role;
            const c =
              admin || scope === "personal"
                ? held(changes)
                : { state: changes.state };
            serve(service(admin, { [scope]: c, sign_in_state }));
            await mount(
              <main>
                <ReconnectCards cards={[card(scope)]} />
              </main>,
              zh,
            );
            await waitFor(() => expect(mock.load).toHaveBeenCalled());
            await act(async () => undefined);
            const place = screen.getByRole("main");
            expect(place.textContent).toBe(line);
            expect(within(place).queryByRole("complementary")).toBeNull();
            expect(within(place).queryByRole("button")).toBeNull();
          },
        );

      it("keeps the card where signing in repairs it", async () => {
        mock.role = role;
        serve(
          service(admin, { personal: held(replaced), sign_in_state: "open" }),
        );
        await mount(<ReconnectCards cards={[card("personal")]} />, zh);
        expect(
          await screen.findByRole("button", { name: reconnect }),
        ).toBeDefined();
      });

      it.each(["stopped", "ended"] as const)(
        "offers no connecting while the app is %s",
        async (state) => {
          mock.role = role;
          serve(service(admin, { sign_in_state: state }));
          await mount(
            <SuggestedConnection
              threadId="thread"
              card={{
                callId: "one",
                serviceId: "sample-mail",
                serviceName: "Sample Mail",
              }}
            />,
            zh,
          );
          await screen.findByText(
            say(
              "Sample Mail cannot be connected right now.",
              "目前无法连接 Sample Mail。",
            ),
          );
          expect(screen.queryByRole("button")).toBeNull();
        },
      );
    });
  }

describe("signing in again", () => {
  const again = "Sign in again";
  const reads = (changes: Partial<ServiceView>) =>
    service(mock.role === "admin", { sign_in_state: "open", ...changes });
  async function open(personal: Connection) {
    serve(reads({ personal }));
    await mount(<ConnectionsSettingsPage title={pageTitle} />);
    fireEvent.click(await screen.findByRole("button", { name: "Sample Mail" }));
    return screen.findByRole("dialog");
  }

  it.each([
    [again, held({ other_app: true })],
    ["Use a work account", held(privateAccount)],
  ] as const)(
    "%s waits, is refused beside itself, and starts again",
    async (name, personal) => {
      const window = await open(personal);
      const press = button(window, name);
      let refuse!: (cause: Error) => void;
      mock.start.mockReturnValueOnce(
        new Promise((_, reject) => (refuse = reject)),
      );
      press.focus();
      fireEvent.click(press);
      expect(press.textContent).toBe("Opening Sample Mail…");
      expect(press.getAttribute("aria-disabled")).toBe("true");
      const check = within(window).queryByRole("button", { name: /^Check/ });
      if (check) expect(check.textContent).toBe("Check");
      fireEvent.click(press);
      expect(mock.start).toHaveBeenCalledTimes(1);
      expect(mock.start.mock.calls[0]!.slice(0, 3)).toEqual([
        "sample-mail",
        "personal",
        true,
      ]);
      await act(async () =>
        refuse(new InstanceApiError(502, "", "sign-in-unreachable")),
      );
      expect(within(window).getByRole("alert").textContent).toBe(
        "Signing in to Sample Mail does not work right now, so nothing was changed. Try again in a few minutes.",
      );
      expect(press.textContent).toBe(name);
      expect(document.activeElement).toBe(press);

      // An answer that never came says so in the same place.
      mock.start.mockRejectedValueOnce(new TypeError("offline"));
      fireEvent.click(press);
      await waitFor(() =>
        expect(within(window).getByRole("alert").textContent).toBe(
          "That did not work, and nothing was changed. Try again.",
        ),
      );
      expect(document.activeElement).toBe(press);

      mock.start.mockResolvedValueOnce(undefined);
      fireEvent.click(press);
      await waitFor(() => expect(mock.start).toHaveBeenCalledTimes(3));
      expect(within(window).queryByRole("alert")).toBeNull();
    },
  );

  it("goes, and leaves its reason and the focus in the window, where sign-ins were stopped meanwhile", async () => {
    const window = await open(held({ other_app: true }));
    mock.start.mockImplementationOnce(async () => {
      serve(
        reads({
          personal: held({ other_app: true }),
          sign_in_state: "stopped",
        }),
      );
      throw new InstanceApiError(409, "", "sign-in-stopped");
    });
    const press = button(window, again);
    press.focus();
    fireEvent.click(press);
    await waitFor(() => expect(press.isConnected).toBe(false));
    expect(within(window).getByRole("alert").textContent).toBe(
      "Signing in to Sample Mail isn't available right now. Ask an administrator.",
    );
    expect(document.activeElement).toBe(button(window, "Done"));
  });

  it("says once whom to ask where sign-ins were stopped meanwhile at a connection that stops", async () => {
    const window = await open(held(removed));
    mock.start.mockImplementationOnce(async () => {
      serve(reads({ personal: held(removed), sign_in_state: "stopped" }));
      throw new InstanceApiError(409, "", "sign-in-stopped");
    });
    const press = button(window, again);
    press.focus();
    fireEvent.click(press);
    await waitFor(() => expect(press.isConnected).toBe(false));
    const ask =
      "Signing in to Sample Mail isn't available right now. Ask an administrator.";
    expect(within(window).getByRole("alert").textContent).toBe(ask);
    expect(window.textContent.split(ask)).toHaveLength(2);
    expect(window.textContent).toContain("stops within about an hour");
    expect(document.activeElement).toBe(button(window, "Done"));
  });

  it.each([
    [
      "Reconnect",
      held(replaced),
      "Signing in to Sample Mail isn't available right now. Ask an administrator.",
    ],
    ["Connect", null, "Sample Mail cannot be connected right now."],
  ] as const)(
    "%s in a chat waits, is refused, and leaves a sentence with the focus where it helps no more",
    async (name, personal, sentence) => {
      serve(reads({ personal }));
      await mount(
        personal ? (
          <ReconnectCards
            cards={[
              {
                kind: "reconnect",
                service_id: "sample-mail",
                service_name: "Sample Mail",
                scope: "personal",
                owner_user_id: "default",
              },
            ]}
          />
        ) : (
          <SuggestedConnection
            threadId="thread"
            card={{
              callId: "one",
              serviceId: "sample-mail",
              serviceName: "Sample Mail",
            }}
          />
        ),
      );
      const press = await screen.findByRole("button", { name });
      let refuse!: (cause: Error) => void;
      mock.start.mockReturnValue(new Promise((_, reject) => (refuse = reject)));
      press.focus();
      fireEvent.click(press);
      expect(press.getAttribute("aria-disabled")).toBe("true");
      fireEvent.click(press);
      expect(mock.start).toHaveBeenCalledTimes(1);
      await act(async () =>
        refuse(new InstanceApiError(502, "", "sign-in-unreachable")),
      );
      expect((await screen.findByRole("alert")).textContent).toMatch(
        /^Signing in to Sample Mail does not work right now/,
      );
      expect(document.activeElement).toBe(press);
      await waitFor(() =>
        expect(press.getAttribute("aria-disabled")).toBeNull(),
      );
      fireEvent.click(press);
      serve(reads({ personal, sign_in_state: "stopped" }));
      await act(async () =>
        refuse(new InstanceApiError(409, "", "sign-in-stopped")),
      );
      const said = await screen.findByText(sentence);
      expect(screen.queryByRole("button")).toBeNull();
      await waitFor(() => expect(document.activeElement).toBe(said));
    },
  );

  const LOST = "That did not work, and nothing was changed. Try again.";
  const chatCard = (whose: "personal" | "company" | "suggested") =>
    whose === "suggested" ? (
      <SuggestedConnection
        threadId="thread"
        card={{
          callId: "one",
          serviceId: "sample-mail",
          serviceName: "Sample Mail",
        }}
      />
    ) : (
      <ReconnectCards
        cards={[
          {
            kind: "reconnect",
            service_id: "sample-mail",
            service_name: "Sample Mail",
            scope: whose,
            owner_user_id: whose === "company" ? null : "default",
          },
        ]}
      />
    );
  it.each([
    [
      "personal",
      "a private account now",
      { personal: held(privateAccount) },
      null,
    ],
    [
      "personal",
      "ended now",
      { personal: held(unavailable), sign_in_state: "ended" },
      "Sample Mail isn't available right now. Ask an administrator.",
    ],
    [
      "personal",
      "stopped now",
      { personal: held(replaced), sign_in_state: "stopped" },
      "Signing in to Sample Mail isn't available right now. Ask an administrator.",
    ],
    [
      "company",
      "a private account now",
      { company: held(privateAccount) },
      null,
    ],
    [
      "company",
      "ended now",
      { company: held(unavailable), sign_in_state: "ended" },
      "Sample Mail isn't available right now. Ask Example.",
    ],
    [
      "suggested",
      "stopped now",
      { sign_in_state: "stopped" },
      "Sample Mail cannot be connected right now.",
    ],
  ] as const)(
    "what a chat was refused stays to be read when its card goes: %s, %s",
    async (whose, _now, after, sentence) => {
      const company = whose === "company";
      const suggested = whose === "suggested";
      if (company) mock.role = "admin";
      serve(reads(suggested ? {} : { [whose]: held(replaced) }));
      await mount(chatCard(whose));
      let press = await screen.findByRole("button", {
        name: suggested ? "Connect" : "Reconnect",
      });
      if (company) {
        press.focus();
        fireEvent.click(press);
        press = await screen.findByRole("button", {
          name: "Continue to Sample Mail",
        });
      }
      press.focus();
      serve(reads(after));
      mock.start.mockRejectedValueOnce(new TypeError("lost"));
      fireEvent.click(press);
      if (sentence) await screen.findByText(sentence);
      await waitFor(() => expect(screen.queryByRole("button")).toBeNull());
      const refused = await screen.findByText(LOST);
      await act(async () => new Promise((done) => setTimeout(done, 20)));
      expect(document.activeElement).toBe(
        sentence ? screen.getByText(sentence) : refused,
      );
    },
  );

  /** Every alert that comes into the page is read out. */
  function readOut() {
    const said: string[] = [];
    const watch = new MutationObserver((changes) => {
      for (const { addedNodes } of changes)
        for (const node of addedNodes)
          if (node instanceof HTMLElement)
            for (const alert of [node, ...node.querySelectorAll("*")])
              if (alert.getAttribute("role") === "alert")
                said.push(alert.textContent);
    });
    watch.observe(document.body, { childList: true, subtree: true });
    return said;
  }
  /** Refuses the next sign-in, and holds what the list says after it. */
  function refuseThen(cause: Error, after: ServiceView) {
    let release!: () => void;
    mock.start.mockImplementationOnce(async () => {
      mock.load.mockReturnValue(
        new Promise(
          (resolve) =>
            (release = () =>
              resolve(
                answer([after], { administrator: mock.role === "admin" }),
              )),
        ),
      );
      throw cause;
    });
    return () => act(async () => release());
  }

  it.each([
    ["stopped", { personal: held({ other_app: true }) }],
    ["ended", { personal: held(unavailable) }],
    ["ended", { personal: held(replaced) }],
  ] as const)(
    "reads a refusal out once in a window whose button goes: %s, %j",
    async (sign_in_state, after) => {
      const window = await open(held({ other_app: true }));
      const said = readOut();
      const release = refuseThen(
        new TypeError("lost"),
        reads({ ...after, sign_in_state }),
      );
      const press = button(window, again);
      fireEvent.click(press);
      const alert = await within(window).findByRole("alert");
      await release();
      await waitFor(() => expect(press.isConnected).toBe(false));
      expect(within(window).getByRole("alert")).toBe(alert);
      expect(alert.textContent).toBe(LOST);
      expect(said).toEqual([LOST]);
    },
  );

  it.each(["personal", "company", "suggested"] as const)(
    "reads a refusal out once in a chat whose card goes: %s",
    async (whose) => {
      const company = whose === "company";
      if (company) mock.role = "admin";
      serve(reads(whose === "suggested" ? {} : { [whose]: held(replaced) }));
      await mount(chatCard(whose));
      let press = await screen.findByRole("button", {
        name: whose === "suggested" ? "Connect" : "Reconnect",
      });
      if (company) {
        fireEvent.click(press);
        press = await screen.findByRole("button", {
          name: "Continue to Sample Mail",
        });
      }
      const said = readOut();
      const release = refuseThen(
        new TypeError("lost"),
        reads(
          whose === "suggested"
            ? { sign_in_state: "stopped" }
            : { [whose]: held(unavailable), sign_in_state: "ended" },
        ),
      );
      fireEvent.click(press);
      await screen.findByRole("alert");
      await release();
      await waitFor(() => expect(press.isConnected).toBe(false));
      expect(screen.getByText(LOST)).toBeDefined();
      expect(said).toEqual([LOST]);
    },
  );

  it("drops a refusal once the connection works again", async () => {
    serve(reads({ personal: held(replaced) }));
    await mount(chatCard("personal"));
    const release = refuseThen(
      new TypeError("lost"),
      reads({ personal: held() }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Reconnect" }));
    await screen.findByText(LOST);
    await release();
    await screen.findByText(/is connected again/);
    expect(screen.queryByText(LOST)).toBeNull();
  });

  it("names the vendor to an administrator whose suggested connection is refused", async () => {
    mock.role = "admin";
    serve(reads({}));
    await mount(chatCard("suggested"));
    mock.start.mockRejectedValueOnce(
      new InstanceApiError(409, "", "sign-in-stopped"),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Connect" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Signing in to Sample Mail isn't available right now. Ask Example, or use your own Sample Suite app: under Services, open Details.",
    );
  });

  it.each([
    ["Connect", null],
    ["Reconnect", held(replaced)],
  ] as const)(
    "%s in a window says once that signing in was stopped",
    async (name, personal) => {
      serve(reads({ personal }));
      await mount(<ConnectionsSettingsPage title={pageTitle} />);
      fireEvent.click(
        await screen.findByRole("button", { name: "Sample Mail" }),
      );
      const window = await screen.findByRole("dialog");
      mock.start.mockImplementationOnce(async () => {
        serve(reads({ personal, sign_in_state: "stopped" }));
        throw new InstanceApiError(409, "", "sign-in-stopped");
      });
      fireEvent.click(button(window, name));
      await within(window).findByRole("button", { name: "Done" });
      expect(
        window.textContent.split(
          "Signing in to Sample Mail isn't available right now.",
        ),
      ).toHaveLength(2);
    },
  );

  it.each([
    [again, held({ other_app: true })],
    ["Use a work account", held(privateAccount)],
  ] as const)(
    "%s in the company's window asks first, and has the focus after a Cancel",
    async (name, company) => {
      mock.role = "admin";
      serve(reads({ company }));
      await mount(<ConnectionsSettingsPage title={pageTitle} />);
      const list = await openList("Company connections");
      fireEvent.click(button(list, "Details: Sample Mail"));
      const details = await screen.findByRole("dialog", {
        name: "Sample Mail",
      });
      const press = button(details, name);
      press.focus();
      fireEvent.click(press);
      expect(mock.start).not.toHaveBeenCalled();
      const question = await screen.findByRole("dialog", {
        name: "Connect Sample Mail for the company?",
      });
      mock.start.mockRejectedValueOnce(
        new InstanceApiError(502, "", "sign-in-unreachable"),
      );
      fireEvent.click(button(question, "Continue to Sample Mail"));
      expect(await within(question).findByRole("alert")).toBeDefined();
      expect(mock.start.mock.calls[0]!.slice(0, 2)).toEqual([
        "sample-mail",
        "company",
      ]);
      await waitFor(() =>
        expect(button(question, "Cancel").hasAttribute("disabled")).toBe(false),
      );
      fireEvent.click(button(question, "Cancel"));
      await waitFor(() => expect(document.activeElement).toBe(press));
      expect(within(details).queryByRole("alert")).toBeNull();
    },
  );

  it("does not take a refusal for the company as done while the old connection works", async () => {
    mock.role = "admin";
    serve(reads({ company: held({ other_app: true }) }));
    await mount(<ConnectionsSettingsPage title={pageTitle} />);
    const list = await openList("Company connections");
    fireEvent.click(button(list, "Sign in again: Sample Mail"));
    const question = await screen.findByRole("dialog", {
      name: "Connect Sample Mail for the company?",
    });
    mock.start.mockRejectedValueOnce(
      new InstanceApiError(502, "", "sign-in-unreachable"),
    );
    fireEvent.click(button(question, "Continue to Sample Mail"));
    expect((await within(question).findByRole("alert")).textContent).toBe(
      "Signing in to Sample Mail does not work right now, so nothing was changed. Try again in a few minutes. If it goes on, tell Example.",
    );
    await act(async () => new Promise((done) => setTimeout(done, 20)));
    expect(question.isConnected).toBe(true);
    fireEvent.click(button(question, "Cancel"));
    await waitFor(() =>
      expect(document.activeElement).toBe(
        button(list, "Sign in again: Sample Mail"),
      ),
    );
  });

  it("offers nothing that needs a public address where there is none", async () => {
    serve(reads({ personal: held({ other_app: true }) }), {
      reason: "no-public-host",
      sign_in: false,
    });
    await mount(<ConnectionsSettingsPage title={pageTitle} />);
    const entry = await screen.findByRole("button", { name: "Sample Mail" });
    expect(
      document.getElementById(entry.getAttribute("aria-describedby")!)!
        .textContent,
    ).toBe(KIM);
    fireEvent.click(entry);
    const window = await screen.findByRole("dialog");
    expect(offers(window)).toEqual(["Check", "Disconnect", "Done"]);
  });
});

describe("a check", () => {
  async function check(result: unknown, after: Partial<Connection>) {
    serve(
      service(false, {
        personal: held(),
        sign_in_state: "open",
      }),
    );
    await mount(<ConnectionsSettingsPage title={pageTitle} />);
    fireEvent.click(await screen.findByRole("button", { name: "Sample Mail" }));
    const window = await screen.findByRole("dialog");
    mock.check.mockImplementationOnce(async () => {
      serve(service(false, { personal: held(after), sign_in_state: "open" }));
      return result;
    });
    fireEvent.click(button(window, "Check"));
    return window;
  }

  it("says that a silent sign-in service mends itself", async () => {
    const window = await check(
      { state: "connected", problem: "sign-in-unreachable" },
      {},
    );
    expect((await within(window).findByRole("status")).textContent).toBe(
      "It does not work right now. Nothing needs to be done: it works again by itself.",
    );
    expect(offers(window)).toEqual(["Check", "Disconnect", "Done"]);
  });

  it.each([
    [
      unavailable,
      "Sample Mail isn't available right now, so nothing uses this connection. It is kept. Ask an administrator.",
    ],
    [
      privateAccount,
      `${KIM} is a private Sample Suite account, and your company allows only work accounts. Nothing uses this connection. It is kept.`,
    ],
  ])("shows what it found: $state", async (after, help) => {
    const window = await check({ state: after.state, problem: null }, after);
    await within(window).findByText(help);
    expect(within(window).queryByRole("button", { name: "Check" })).toBeNull();
    // The pressed button is gone, and the window's own holds the focus.
    await waitFor(() =>
      expect(document.activeElement).toBe(button(window, "Done")),
    );
  });
});
