import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { screen } from "@testing-library/react";

const state = rs.hoisted(() => ({
  query: "welcome=1",
  input: "",
  setInput: rs.fn(),
}));
rs.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(state.query),
}));
rs.mock("@/components/ai-elements/prompt-input", () => ({
  usePromptInputController: () => ({
    textInput: { value: state.input, setInput: state.setInput },
  }),
}));
rs.mock("@/components/workspace/telegram/instance-controls", () => ({
  TelegramInstanceTip: () => null,
}));

import { AgentWelcome } from "@/components/workspace/chats/agent-welcome";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthDetail, SYNTH_ID } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.agentInstances.welcome;
const binding = {
  id: SYNTH_ID,
  name: "Nova",
  status: "active" as const,
  requester_id: "owner-1",
};
const opened = (open_conversations: number) => ({
  activity: { assignments: [], last_active_at: null, open_conversations },
});
const show = (overrides: Partial<SynthDetail> = {}) =>
  renderSynth(
    <AgentWelcome
      binding={binding}
      detail={synthDetail(overrides)}
      threadId="thread"
    />,
  );
beforeEach(() => {
  state.query = "welcome=1";
  state.input = "";
  state.setInput.mockReset().mockImplementation((value: string) => {
    state.input = value;
  });
  history.replaceState(null, "", "/workspace/chats/thread?welcome=1");
});
afterEach(cleanSynth);

test("welcome prefills one unsent first message and removes its one-time URL parameter", async () => {
  show();
  await screen.findByText(copy.title("Nova"));
  expect(state.setInput).toHaveBeenCalledWith(copy.firstMessage("Nova"));
  expect(location.search).toBe("");
  expect(screen.getByText(copy.prefilled)).toBeDefined();
  expect(
    screen
      .getByRole("link", { name: copy.tipWork("Nova") })
      .getAttribute("href"),
  ).toContain("tab=work");
});
test("the first conversation says who reads the files, and that a private synth is only its owner's", () => {
  state.query = "";
  for (const sharing of ["shared", "private"] as const) {
    const view = show({ sharing, ...opened(1) });
    expect(screen.getByText(copy.body("Nova"))).toBeDefined();
    expect(screen.getByText(copy.sharedReadable("Nova"))).toBeDefined();
    expect(screen.queryByText(enUS.synths.privateNotice("Nova")) !== null).toBe(
      sharing === "private",
    );
    expect(document.body.textContent).not.toMatch(/keeps .*secret/i);
    view.unmount();
  }
});
test("the form of the welcome depends on the sharing chosen at creation, not on how many people it has", () => {
  const texts = [0, 3].map((shared_count) => {
    state.input = "My own draft";
    const view = show({ shared_count });
    const text = document.body.textContent;
    view.unmount();
    return text;
  });
  expect(texts[0]).toBe(texts[1]);
});
test("a later conversation shows only who it is", () => {
  state.query = "";
  show(opened(4));
  expect(screen.getByRole("heading", { name: "Nova" })).toBeDefined();
  expect(screen.queryByText(copy.body("Nova"))).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
});
test("an existing draft is preserved and welcome still consumes the parameter", async () => {
  state.input = "My own draft";
  show();
  await screen.findByText(copy.title("Nova"));
  expect(state.setInput).not.toHaveBeenCalled();
  expect(location.search).toBe("");
});
