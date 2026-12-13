import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { act, cleanup, render, screen } from "@testing-library/react";

const state = rs.hoisted(() => ({
  role: "user",
  supportURL: "https://support.example/help",
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { system_role: state.role } }),
}));
rs.mock("@/core/features", () => ({
  useBranding: () => ({
    administrator: state.role === "admin",
    providerName: state.role === "admin" ? "Provider" : null,
    providerLabel: state.role === "admin" ? "Provider" : null,
    supportURL: state.role === "admin" ? state.supportURL : null,
  }),
  useStorage: () => ({ reason: null }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Casey",
}));

import { InstanceRunNotice } from "@/components/workspace/chats/instance-run-notice";
import type { Refusal } from "@/core/agent-instances/errors";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { I18nProvider } from "@/core/i18n/context";
import { setLocaleInCookie } from "@/core/i18n/cookies";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthDetail } from "../../../fixtures/synth";

const binding = {
  id: "a".repeat(32),
  name: "Researcher",
  requester_id: "reader",
  status: "active" as const,
};
function show(
  refusal: Partial<Refusal>,
  detail: Partial<SynthDetail> = {},
  locale: "en-US" | "zh-CN" = "en-US",
) {
  setLocaleInCookie(locale);
  return render(
    <I18nProvider initialLocale={locale}>
      <InstanceRunNotice
        binding={binding}
        detail={synthDetail({ name: "Researcher", ...detail })}
        refusal={{ detail: "PRIVATE DIAGNOSTIC", extra: {}, ...refusal }}
      />
    </I18nProvider>,
  );
}
beforeEach(() => {
  state.role = "user";
  state.supportURL = "https://support.example/help";
});
afterEach(cleanup);
test.each([
  [
    { name: "ResidentRunLimit" },
    "Researcher is already working on two things. Send your message again when one of them finishes.",
  ],
  [
    { name: "ResidentFilesBusy" },
    "Researcher's files are being changed right now and cannot be used. Try again in a few minutes.",
  ],
  [
    { name: "ResidentInterrupted", reason: "lifecycle" },
    "Researcher's owner changed Researcher's settings, which restarted Researcher's workspace and stopped this reply. Nothing saved in Researcher's files was lost. Send your message again to continue.",
  ],
  [
    { name: "BackingUnavailable" },
    "Researcher's workspace was restarted, which stopped this reply. Send your message again.",
  ],
])("known frame selects fixed localized copy: %j", (refusal, sentence) => {
  show(refusal);
  expect(screen.getByRole("alert").textContent).toBe(sentence);
  expect(screen.queryByText(/PRIVATE/)).toBeNull();
});
test.each([
  [
    "en-US",
    "Check its saved files or the service it used before running it again.",
  ],
  ["zh-CN", "请先检查已保存的文件或命令使用的服务，再决定是否重新运行。"],
] as const)(
  "explains how to verify an uncertain command in %s",
  async (locale, guidance) => {
    await act(async () => {
      show(
        {
          name: "ExecutionUnavailable",
          reason: "execution-unavailable",
          executionReason: "workspace-outcome-unverified",
        },
        {},
        locale,
      );
    });
    expect(screen.getByRole("alert").textContent).toContain(guidance);
    expect(screen.queryByRole("link")).toBeNull();
  },
);

test("full files name only what each reader can do, and never a support link", () => {
  const copy = enUS.synths.refusals["files-full"];
  for (const [detail, sentence] of [
    [{}, copy.owner("Researcher")],
    [{ access: "shared" }, copy.participant("Researcher", "Casey")],
    [
      { access: "shared", owner_id: null },
      copy.participantOwnerless("Researcher"),
    ],
  ] as const) {
    const view = show({ reason: "files-full" }, detail);
    expect(screen.getByRole("alert").textContent).toBe(sentence);
    expect(screen.queryByRole("link")).toBeNull();
    view.unmount();
  }
});
test("an administrator receives only the validated configured support link", () => {
  state.role = "admin";
  const view = show({ name: "ResidentStartFailed" });
  const link = screen.getByRole("link");
  expect(link.getAttribute("href")).toBe(state.supportURL);
  expect(link.getAttribute("referrerpolicy")).toBe("no-referrer");
  view.unmount();
  state.supportURL = "http://unsafe.example/help";
  show({ name: "ResidentStartFailed" });
  expect(screen.queryByRole("link")).toBeNull();
});
test("execution refusals use the execution notice, and owner-only refusals remain on the network card", () => {
  const view = show({
    reason: "execution-unavailable",
    executionReason: "operator-hold",
  });
  expect(screen.getByRole("alert").textContent).toContain("paused");
  expect(screen.queryByText(/PRIVATE/)).toBeNull();
  view.unmount();
  show({ reason: "not-owner" }, { access: "shared" });
  expect(screen.queryByRole("alert")).toBeNull();
});

test.each([
  [
    "en-US",
    "Researcher's workspace closed during this reply. Check the files before continuing.",
  ],
  ["zh-CN", "这次回复期间，Researcher 的工作区已关闭。请先检查文件，再继续。"],
] as const)(
  "reports the observed workspace closure in %s",
  async (locale, message) => {
    await act(async () => {
      show(
        { name: "ResidentInterrupted", reason: "storage-recovery" },
        {},
        locale,
      );
    });
    expect(screen.getByRole("alert").textContent).toBe(message);
  },
);
