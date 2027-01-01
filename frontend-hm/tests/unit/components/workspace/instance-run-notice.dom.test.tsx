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
import { subagentBatchesTranslations } from "@/core/i18n/locales/subagent-batches";
import { zhCN } from "@/core/i18n/locales/zh-CN";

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
test.each(["en-US", "zh-CN"] as const)(
  "uses preparation and waiting text for ambiguous failures in %s",
  async (locale) => {
    const copy = locale === "zh-CN" ? zhCN : enUS;
    const reasons = subagentBatchesTranslations(locale).jobReasons;
    for (const reason of ["restarting", "starting-elsewhere", "start-failed"]) {
      await act(async () => {
        show({ reason }, {}, locale);
      });
      const message = screen.getByRole("alert").textContent;
      expect(message).toContain("Researcher");
      expect(message).not.toMatch(
        /workspace|sandbox|工作区|工作环境|沙箱|启动|restart|is starting|PRIVATE/i,
      );
      if (reason === "start-failed") {
        expect(message).toContain(
          locale === "zh-CN" ? "未能准备就绪" : "could not get ready",
        );
        expect(reasons[reason]).toBe(
          locale === "zh-CN" ? "准备失败。" : "Preparation failed.",
        );
      } else {
        expect(reasons[reason]).toBe(
          locale === "zh-CN" ? "正在等待继续。" : "Waiting to continue.",
        );
      }
      cleanup();
    }
    expect(copy.agentWork.contained.candidate("Workspace")).toContain(
      "Workspace",
    );
    expect(copy.agentWork.contained.operator("Researcher", null)).not.toContain(
      "Support",
    );
    expect(
      copy.agentWork.contained.operator("Researcher", "Support"),
    ).toContain("Support");
  },
);
test.each([
  [
    { name: "ResidentRunLimit" },
    "Researcher is busy with other work. Send your message again shortly.",
  ],
  [
    { name: "ResidentFilesBusy" },
    "Researcher's files are being changed right now and cannot be used. Try again in a few minutes.",
  ],
  [
    { name: "ResidentInterrupted", reason: "lifecycle" },
    "Researcher's reply stopped because of an action by its owner. Your saved files are safe. Send your message again to continue.",
  ],
  [
    { reason: "orphan_recovered" },
    "Researcher's reply stopped. Send your message again.",
  ],
  [
    { name: "BackingUnavailable" },
    "Researcher's reply stopped. Send your message again.",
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
  ["en-US", "Researcher's reply stopped. Check the files before continuing."],
  ["zh-CN", "Researcher 的回复已停止。请先检查文件，再继续。"],
] as const)(
  "reports a stopped reply during file recovery in %s",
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

test.each(["en-US", "zh-CN"] as const)(
  "uses the same busy reason across replies, tasks and jobs in %s",
  (locale) => {
    const copy = locale === "zh-CN" ? zhCN : enUS;
    for (const message of [
      copy.agentInstances.conversationLimit("Researcher"),
      copy.agentWork.attempt.runLimit("Researcher", "Start"),
      subagentBatchesTranslations(locale).jobReasons["run-limit"],
    ]) {
      expect(message).toContain(
        locale === "zh-CN" ? "忙于其他工作" : "busy with other work",
      );
      expect(message).not.toMatch(/two|两/);
    }
  },
);
test.each(["en-US", "zh-CN"] as const)(
  "explains only known causes of stopped replies in %s",
  async (locale) => {
    for (const reason of ["operator", "lifecycle"]) {
      await act(async () => {
        show({ name: "ResidentInterrupted", reason }, {}, locale);
      });
      const message = screen.getByRole("alert").textContent;
      expect(message).toMatch(/reply stopped|回复已停止/);
      expect(message).toMatch(/Send your message again|再次发送消息/);
      expect(message).not.toMatch(/restart|workspace|重启|工作区/);
      expect(message).not.toMatch(/settings|设置/);
      expect(/its owner|所有者/.test(message)).toBe(reason === "lifecycle");
      cleanup();
    }
  },
);
