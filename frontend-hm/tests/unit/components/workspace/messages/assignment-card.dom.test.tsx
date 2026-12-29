import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader", permissions: ["*"] } }),
}));
rs.mock("@/core/file-areas/workspace-folder", () => ({
  readWorkspaceFolder: rs.fn(async () => ({
    files: [],
    count: 0,
    truncated: false,
  })),
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  delegateWork: rs.fn(),
}));

import { AssignmentCard } from "@/components/workspace/messages/assignment-card";
import * as api from "@/core/agent-instances/api";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import type { AgentTarget } from "@/core/telegram-bots/web-pages";

import { synthDetail } from "../../../../fixtures/synth";

const draft = {
  objective: "Review <the> guide",
  success_criteria: "Report verified gaps",
  due_text: null,
  due_at: null,
  files: [] as string[],
};
const target: AgentTarget = {
  kind: "agent",
  id: "a".repeat(32),
  name: "Analyst",
  access: "shared",
};
const FILE = "/mnt/spaces/home/conversations/thread/outputs/a.txt";
function draw(
  changes = {},
  {
    selected = target,
    locale = "en-US",
    ...rest
  }: {
    selected?: AgentTarget;
    locale?: "en-US" | "zh-CN";
  } & Partial<Parameters<typeof AssignmentCard>[0]> = {},
) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <I18nContext.Provider
        value={{
          locale,
          setLocale: () => undefined,
          t: locale === "en-US" ? enUS : zhCN,
        }}
      >
        <FileActionLifetimeProvider>
          <AssignmentCard
            draft={{ ...draft, ...changes }}
            target={selected}
            threadId="thread"
            {...rest}
          />
        </FileActionLifetimeProvider>
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
}
beforeEach(() => {
  rs.mocked(api.delegateWork).mockReset();
});
afterEach(cleanup);

describe("a proposal made in Telegram", () => {
  it("shows complete plain-text details and a link without mutation controls", () => {
    draw();
    expect(screen.getByTestId("assignment-card").textContent).toContain(
      "Task proposed by Analyst",
    );
    expect(screen.getByText(draft.objective)).toBeTruthy();
    expect(screen.getByText(draft.success_criteria)).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: enUS.telegramBots.webPage.work })
        .getAttribute("href"),
    ).toBe(`/workspace/instances?instance=${"a".repeat(32)}&tab=work`);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(screen.queryByText("Deadline mentioned")).toBeNull();
    expect(document.querySelector("the")).toBeNull();
    expect(screen.getByText(/on the Tasks tab/)).toBeTruthy();
  });
  it("uses mentioned words ahead of the optional date and omits missing deadlines", () => {
    draw({ due_text: "Friday afternoon", due_at: "2026-12-04T18:00:00-05:00" });
    expect(screen.getByText("Deadline mentioned")).toBeTruthy();
    expect(screen.getByText("Friday afternoon")).toBeTruthy();
  });
  it("formats an explicit date when words are absent", () => {
    const due = "2026-12-04T18:00:00-05:00";
    draw({ due_at: due });
    expect(
      screen.getByText(new Date(due).toLocaleString("en-US")),
    ).toBeTruthy();
  });
  it("renders the translated proposal without model text as markup", () => {
    draw({}, { locale: "zh-CN" });
    expect(screen.getByTestId("assignment-card").textContent).toContain(
      "Analyst",
    );
    expect(screen.getByText(draft.objective)).toBeTruthy();
  });
  it("draws no card outside a synth's conversation", () => {
    draw({}, { selected: { kind: "chat" } });
    expect(screen.queryByTestId("assignment-card")).toBeNull();
    cleanup();
    draw({}, { selected: { kind: "custom_agent", name: "custom" } });
    expect(screen.queryByTestId("assignment-card")).toBeNull();
  });
});

describe("a proposal given from a conversation", () => {
  const give = () => screen.getByRole("button", { name: "Add task" });
  it("warns before confirming that everyone a shared synth is shared with sees it", () => {
    draw({}, { synth: synthDetail({ shared_count: 0 }), confirm: true });
    expect(
      screen.getByText(enUS.assignmentCard.audience("Analyst")),
    ).toBeTruthy();
    expect(screen.queryByText(enUS.assignmentCard.audiencePrivate)).toBeNull();
    expect(give()).toBeTruthy();
  });
  it("says on a private synth only which files are copied", () => {
    draw({}, { synth: synthDetail({ sharing: "private" }), confirm: true });
    expect(screen.getByText(enUS.assignmentCard.audiencePrivate)).toBeTruthy();
    expect(document.body.textContent).not.toContain("is shared with");
  });
  it("gives the assignment with the named files of this conversation, and no others", async () => {
    rs.mocked(api.delegateWork).mockResolvedValue({} as api.WorkRecord);
    draw(
      {
        files: [FILE, "/mnt/spaces/home/conversations/another/outputs/b.txt"],
      },
      {
        synth: synthDetail({ access: "shared", owner_id: "owner" }),
        confirm: true,
      },
    );
    expect(screen.getByText("outputs/a.txt")).toBeTruthy();
    expect(document.body.textContent).not.toContain("b.txt");
    fireEvent.click(give());
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("is shared with");
    fireEvent.submit(dialog.querySelector("form")!);
    await waitFor(() => expect(api.delegateWork).toHaveBeenCalledOnce());
    expect(rs.mocked(api.delegateWork).mock.calls[0]![1]).toMatchObject({
      objective: draft.objective,
      success_criteria: draft.success_criteria,
      conversation_files: { thread_id: "thread", paths: ["outputs/a.txt"] },
      words_from: { thread_id: "thread", unaltered: ["words", "done"] },
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.queryByRole("button", { name: "Add task" })).toBeNull();
  });
  it("says that an edited text is no longer the proposal's", async () => {
    rs.mocked(api.delegateWork).mockResolvedValue({} as api.WorkRecord);
    draw({}, { synth: synthDetail({ access: "shared" }), confirm: true });
    fireEvent.click(give());
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText(enUS.agentWork.objective), {
      target: { value: "Review it twice" },
    });
    fireEvent.submit(dialog.querySelector("form")!);
    await waitFor(() => expect(api.delegateWork).toHaveBeenCalledOnce());
    expect(rs.mocked(api.delegateWork).mock.calls[0]![1]).toMatchObject({
      words_from: { thread_id: "thread", unaltered: ["done"] },
    });
  });
  it("repeats an unanswered request as it was sent and explains a refusal", async () => {
    rs.mocked(api.delegateWork).mockRejectedValueOnce(new TypeError("lost"));
    draw({}, { synth: synthDetail({ access: "shared" }), confirm: true });
    fireEvent.click(give());
    const dialog = await screen.findByRole("dialog");
    fireEvent.submit(dialog.querySelector("form")!);
    const retry = await screen.findByRole("button", {
      name: enUS.agentWork.retry,
    });
    rs.mocked(api.delegateWork).mockRejectedValueOnce(
      new api.InstanceApiError(409, "busy", "storage-busy"),
    );
    fireEvent.click(retry);
    await screen.findByText(enUS.agentInstances.filesBusy("Nova"));
    const [first, second] = rs.mocked(api.delegateWork).mock.calls;
    expect(second![1]).toEqual(first![1]);
  });
  it("offers nothing to give while the synth is paused", () => {
    draw({}, { synth: synthDetail({ status: "suspended" }), confirm: true });
    expect(screen.queryByRole("button", { name: "Add task" })).toBeNull();
  });
});
