import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { screen } from "@testing-library/react";
import { useState } from "react";

const state = rs.hoisted(() => ({
  query: "welcome=1",
  input: "",
  setInput: rs.fn(),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "owner-1", permissions: ["agents:write", "threads:write"] },
  }),
}));
rs.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(state.query),
}));
rs.mock("@/components/ai-elements/prompt-input", () => ({
  usePromptInputController: () => ({
    textInput: { value: state.input, setInput: state.setInput },
  }),
}));
const gate = rs.hoisted(() => ({ start: false, asked: rs.fn() }));
rs.mock("@/core/features/synth-start", () => ({
  useSynthStart: () => gate.start,
}));
rs.mock("@/core/people/hooks", () => ({
  usePeople: (ids: string[]) => {
    ids.forEach((id) => gate.asked(id));
    return new Map(
      ids.map((id) => [
        id,
        {
          status: "ready",
          person: {
            id,
            name: "Ana",
            email: `${id}@example.com`,
            active: true,
          },
        },
      ]),
    );
  },
}));
rs.mock("@/components/workspace/telegram/instance-controls", () => ({
  TelegramInstanceTip: () => null,
}));

import {
  AgentWelcome,
  PrefilledMessageNotice,
} from "@/components/workspace/chats/agent-welcome";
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
function WelcomeAndComposer({
  overrides,
}: {
  overrides: Partial<SynthDetail>;
}) {
  const [prefilled, setPrefilled] = useState<string>();
  return (
    <>
      <div data-testid="welcome">
        <AgentWelcome
          binding={binding}
          detail={synthDetail(overrides)}
          threadId="thread"
          onPrefilled={setPrefilled}
        />
      </div>
      <div data-testid="composer">
        {prefilled && <PrefilledMessageNotice value={prefilled} />}
        <textarea aria-label="Message" />
      </div>
    </>
  );
}
const show = (overrides: Partial<SynthDetail> = {}) =>
  renderSynth(<WelcomeAndComposer overrides={overrides} />);
beforeEach(() => {
  state.query = "welcome=1";
  state.input = "";
  gate.start = false;
  gate.asked.mockReset();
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
  const notice = screen.getByText(copy.prefilled);
  expect(notice.getAttribute("role")).toBe("status");
  expect(screen.getByTestId("welcome").contains(notice)).toBe(false);
  expect(notice.nextElementSibling).toBe(
    screen.getByRole("textbox", { name: "Message" }),
  );
  expect(
    screen.getByRole("link", { name: copy.tipWork }).getAttribute("href"),
  ).toContain("tab=work");
});
test("the first conversation says who reads the files, and that a private synth is only its owner's", () => {
  state.query = "";
  for (const sharing of ["shared", "private"] as const) {
    const view = show({ sharing, ...opened(1) });
    expect(screen.getByText(copy.body)).toBeDefined();
    expect(screen.queryByText(enUS.synths.privateNotice("Nova")) !== null).toBe(
      sharing === "private",
    );
    expect(document.body.textContent).not.toMatch(/keeps .*secret/i);
    view.unmount();
  }
});
test("the welcome keeps its text when a shared synth already has colleagues, and only the invitation goes", () => {
  const texts = [0, 3].map((shared_count) => {
    state.input = "My own draft";
    const view = show({ shared_count });
    expect(
      screen.queryByRole("button", { name: enUS.synths.people.shareThis }) !==
        null,
    ).toBe(shared_count === 0);
    const text = screen.getByText(copy.body).textContent;
    view.unmount();
    return text;
  });
  expect(texts[0]).toBe(texts[1]);
});
test("a later conversation shows only who it is", () => {
  state.query = "";
  show(opened(4));
  expect(screen.getByRole("heading", { name: "Nova" })).toBeDefined();
  expect(screen.queryByText(copy.body)).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
});
test("an existing draft is preserved and welcome still consumes the parameter", async () => {
  state.input = "My own draft";
  show();
  await screen.findByText(copy.title("Nova"));
  expect(state.setInput).not.toHaveBeenCalled();
  expect(location.search).toBe("");
});

const colleague = { access: "shared", owner_id: "ana" } as const;
test("until the new beginning is open a colleague's new conversation says nothing of the owner", () => {
  state.query = "";
  for (const owner_id of ["ana", null]) {
    const view = show({ ...colleague, owner_id, ...opened(4) });
    expect(document.body.textContent).not.toMatch(/Ana|remember/);
    view.unmount();
  }
  expect(gate.asked).not.toHaveBeenCalled();
});
test("a colleague reads in every new conversation whose synth it is and who reads its memory", () => {
  state.query = "";
  gate.start = true;
  for (const count of [1, 4]) {
    const view = show({ ...colleague, ...opened(count) });
    expect(
      screen.getAllByText(
        "Ana shares it with you, and can read what it remembers.",
      ),
    ).toHaveLength(1);
    view.unmount();
  }
  const ownerless = show({ ...colleague, owner_id: null, ...opened(4) });
  expect(
    screen.getByText(enUS.synths.memoryNoticeOwnerless("Nova")),
  ).toBeDefined();
  expect(document.body.textContent).not.toContain("shares it with you");
  ownerless.unmount();
  show(opened(4));
  expect(document.body.textContent).not.toContain("shares it with you");
});
test("a colleague sees no sharing invitation at the start", () => {
  state.query = "";
  show({ sharing: "shared", access: "shared", shared_count: 0, ...opened(1) });
  expect(screen.getByText(copy.body)).toBeDefined();
  expect(
    screen.queryByRole("button", { name: enUS.synths.people.shareThis }),
  ).toBeNull();
});

test("the new welcome of a synth whose memory is off says that it keeps files only", async () => {
  gate.start = true;
  show({ sharing: "private", memory_enabled: false, ...opened(1) });
  expect(await screen.findByText(/memory is switched off/)).toBeDefined();
  const text = screen.getByTestId("welcome").textContent;
  expect(text).toContain("Nova is ready");
  expect(text).toContain(
    "It keeps files from one conversation to the next, but its memory is switched off. Only you can use it.",
  );
  expect(text).not.toContain("It remembers");
});
test("the new welcome of a synth from before the upgrade asks for its first work, with an empty box", async () => {
  gate.start = true;
  // Such a synth has no job: no first message and nothing it needs.
  show({ sharing: "private", job: null, ...opened(1) });
  await screen.findByText("Nova is ready");
  const text = screen.getByTestId("welcome").textContent;
  expect(text).toContain(
    "It remembers from one conversation to the next. Only you can use it.",
  );
  expect(text).toContain(
    "Give it its first piece of work. You can attach files.",
  );
  expect(state.setInput).not.toHaveBeenCalled();
  expect(location.search).toBe("");
});
