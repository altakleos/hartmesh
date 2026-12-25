import { afterEach, beforeAll, expect, test, rs } from "@rstest/core";
import { act, screen } from "@testing-library/react";

rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace/instances",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: rs.fn() }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "owner-1", permissions: ["agents:write"] },
  }),
}));
const features = rs.hoisted(() => ({
  useSynthTasks: () => false,
  useAgentInstances: () => ({
    known: true,
    enabled: true,
    execution: "ready",
    reason: null,
  }),
  useStorage: () => null,
  useBranding: () => ({}),
  useTelegram: () => ({ known: false }),
}));
rs.mock("@/core/features", () => features);
rs.mock("@/core/features/hooks", () => features);
const gate = rs.hoisted(() => ({ start: false }));
rs.mock("@/core/features/synth-start", () => ({
  useSynthStart: () => gate.start,
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Kim",
  usePersonNames: () => new Map([["kim", "Kim"]]),
}));
rs.mock("@/components/workspace/people-picker", () => ({
  PeoplePicker: () => null,
}));
rs.mock("@/core/agent-instances/synths", { spy: true });
rs.mock("@/components/ai-elements/prompt-input", () => ({
  usePromptInputController: () => ({
    textInput: { value: "", setInput: rs.fn() },
  }),
}));

import { AgentWelcome } from "@/components/workspace/chats/agent-welcome";
import { ConversationPrivacy } from "@/components/workspace/chats/conversation-privacy";
import { AgentHeader } from "@/components/workspace/instances/agent-header";
import { ShareDialog } from "@/components/workspace/instances/share-dialog";
import * as synths from "@/core/agent-instances/synths";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

import { synthDetail } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const locales = {
  "en-US": {
    copy: enUS.synths,
    owner:
      "Nova's memory is switched off: it neither learns nor uses what it remembered. You can switch it on in its settings.",
    other:
      "Nova's memory is switched off: it neither learns nor uses what it remembered. Its owner can switch it on.",
    ownerless:
      "Nova's memory is switched off: it neither learns nor uses what it remembered. Its next owner can switch it on.",
    line: "Only the people in this conversation can read it. Nova's memory is switched off: while it is, Nova learns nothing here.",
    welcome:
      "It keeps files and a memory from one conversation to the next. It can read Company shared.",
    welcomeOff:
      "It keeps files from one conversation to the next. It can read Company shared.",
  },
  "zh-CN": {
    copy: zhCN.synths,
    owner:
      "Nova 的记忆已关闭：它既不会学习新内容，也不会使用已记住的内容。你可以在它的设置中开启。",
    other:
      "Nova 的记忆已关闭：它既不会学习新内容，也不会使用已记住的内容。它的所有者可以开启。",
    ownerless:
      "Nova 的记忆已关闭：它既不会学习新内容，也不会使用已记住的内容。它的下一位所有者可以开启。",
    line: "只有本对话中的人可以阅读此对话。Nova 的记忆已关闭，关闭期间 Nova 不会记住这里的内容。",
    welcome: "它会在对话之间保留文件和记忆，也可以读取公司共享。",
    welcomeOff: "它会在对话之间保留文件，也可以读取公司共享。",
  },
} as const;

// The Chinese words are loaded on their first use.
beforeAll(async () => {
  await act(async () => {
    renderSynth(<p />, "zh-CN");
  });
  cleanSynth();
});
afterEach(() => {
  gate.start = false;
  cleanSynth();
});

const readers: Record<"owner" | "other" | "ownerless", Partial<SynthDetail>> = {
  owner: {},
  other: { access: "shared", owner_id: "kim" },
  ownerless: { access: "shared", owner_id: null },
};
// With the value missing, the sentences for "on" stay.
const values = [true, false, undefined];

for (const [locale, words] of Object.entries(locales) as [
  keyof typeof locales,
  (typeof locales)[keyof typeof locales],
][]) {
  const usual = {
    owner: words.copy.memoryNoticeForOwner("Nova"),
    other: words.copy.memoryNotice("Nova", "Kim"),
    ownerless: words.copy.memoryNoticeOwnerless("Nova"),
  };

  test(`${locale}: under the name, each reader gets their sentence`, () => {
    for (const reader of ["owner", "other", "ownerless"] as const)
      for (const memory_enabled of values) {
        const view = renderSynth(
          <AgentHeader
            instance={synthDetail({ ...readers[reader], memory_enabled })}
            lifecyclePending={false}
          />,
          locale,
        );
        const off = memory_enabled === false;
        expect(
          screen.getByText(off ? words[reader] : usual[reader]),
        ).toBeDefined();
        expect(
          screen.queryByText(off ? usual[reader] : words[reader]),
        ).toBeNull();
        view.unmount();
      }
  });

  test(`${locale}: under the message box`, () => {
    for (const memory_enabled of values) {
      const view = renderSynth(
        <ConversationPrivacy
          synth={synthDetail({ memory_enabled })}
          kind="conversation"
        />,
        locale,
      );
      expect(document.body.textContent).toBe(
        memory_enabled === false
          ? words.line
          : words.copy.conversation.privacy("Nova"),
      );
      view.unmount();
    }
  });

  test(`${locale}: the welcome of a new synth`, () => {
    for (const memory_enabled of values) {
      const instance = synthDetail({ memory_enabled });
      const view = renderSynth(
        <AgentWelcome
          binding={{ ...instance, requester_id: "owner-1" }}
          detail={instance}
          threadId="thread"
        />,
        locale,
      );
      const off = memory_enabled === false;
      expect(
        screen.getByText(off ? words.welcomeOff : words.welcome),
      ).toBeDefined();
      expect(
        screen.queryByText(off ? words.welcome : words.welcomeOff),
      ).toBeNull();
      view.unmount();
    }
  });

  test(`${locale}: the share dialog`, () => {
    rs.mocked(synths.getSharing).mockResolvedValue({
      owner_id: "owner-1",
      people: [],
    });
    for (const start of [false, true])
      for (const memory_enabled of values) {
        gate.start = start;
        const view = renderSynth(
          <ShareDialog
            synths={[synthDetail({ memory_enabled })]}
            onClose={rs.fn()}
            changed={rs.fn()}
          />,
          locale,
        );
        const off = memory_enabled === false;
        const before = [
          words.copy.share.givesOne("Nova"),
          off ? words.owner : usual.owner,
        ];
        const now = [words.copy.share.peopleGetOne(!off)];
        for (const sentence of start ? now : before)
          expect(screen.getByText(sentence)).toBeDefined();
        for (const sentence of start ? before : now)
          expect(screen.queryByText(sentence)).toBeNull();
        view.unmount();
      }
  });

  test(`${locale}: a private synth`, () => {
    const synth = synthDetail({ sharing: "private", memory_enabled: false });
    renderSynth(
      <>
        <AgentHeader instance={synth} lifecyclePending={false} />
        <ConversationPrivacy synth={synth} kind="conversation" />
      </>,
      locale,
    );
    expect(screen.getAllByText(words.copy.privateNotice("Nova"))).toHaveLength(
      2,
    );
    expect(document.body.textContent).not.toContain(words.owner);
  });
}
