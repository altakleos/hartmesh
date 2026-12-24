import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "reader", system_role: "admin", permissions: ["*"] },
  }),
}));
rs.mock("@/core/features", () => ({
  useBranding: () => ({
    providerName: "Provider",
    supportURL: "https://support.example/help",
  }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Jordan",
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  getWork: rs.fn(),
  commandWork: rs.fn(),
  workHistory: rs.fn(),
}));
rs.mock("@/core/agent-instances/work-run", () => ({ readWorkRun: rs.fn() }));

import {
  WorkAttemptBox,
  type WorkAttemptBoxProps,
} from "@/components/workspace/instances/work-attempt-box";
import * as api from "@/core/agent-instances/api";
import { readWorkRun } from "@/core/agent-instances/work-run";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nProvider } from "@/core/i18n/context";
import { setLocaleInCookie } from "@/core/i18n/cookies";
import { enUS } from "@/core/i18n/locales/en-US";

import { workInstance, workRecord } from "../../../fixtures/agent-work";

const changed = rs.fn();
const clients: QueryClient[] = [];
function options(): WorkAttemptBoxProps {
  return {
    instance: workInstance(),
    reader: { name: "Researcher", isOwner: true, owner: "You" },
    record: workRecord(),
    manager: true,
    collaborate: true,
    canStop: true,
    canResume: true,
    disabled: false,
    queryKey: ["work-test"],
    changed,
  };
}
function show(props = options(), locale: "en-US" | "zh-CN" = "en-US") {
  setLocaleInCookie(locale);
  const client = new QueryClient();
  clients.push(client);
  const ui = (value: WorkAttemptBoxProps) => (
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale={locale}>
        <FileActionLifetimeProvider>
          <WorkAttemptBox {...value} />
        </FileActionLifetimeProvider>
      </I18nProvider>
    </QueryClientProvider>
  );
  return { ...render(ui(props)), ui, client };
}
beforeEach(() => {
  changed.mockReset();
  rs.mocked(api.workHistory).mockReset().mockResolvedValue({ events: [] });
  rs.mocked(api.getWork)
    .mockReset()
    .mockImplementation(async () => workRecord());
  rs.mocked(api.commandWork)
    .mockReset()
    .mockImplementation(async () => {
      const value = workRecord();
      return { ...value, attempt: { ...value.attempt!, status: "stopping" } };
    });
  rs.mocked(readWorkRun).mockReset().mockResolvedValue({ stop_reason: "busy" });
});
afterEach(() => {
  cleanup();
  rs.useRealTimers();
  clients.splice(0).forEach((client) => client.clear());
});
test("Stop asks explicitly, preserves the captured revision and uses the shared Work command", async () => {
  const props = options();
  const view = show(props);
  expect(screen.getByText("Researcher is working on this.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  expect(screen.getByRole("dialog").textContent).toContain(
    "Stop Researcher working on this?",
  );
  expect(screen.getByRole("dialog", { name: "Stop this work?" })).toBeTruthy();
  view.rerender(
    view.ui({ ...props, record: { ...props.record, revision: 99 } }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Stop now" }));
  await waitFor(() => expect(api.commandWork).toHaveBeenCalledTimes(1));
  expect(rs.mocked(api.commandWork).mock.calls[0]![2]).toMatchObject({
    action: "stop",
    expected_revision: 5,
    expected_assignment_revision: 2,
    attempt_id: props.record.attempt!.id,
  });
  await waitFor(() => expect(changed).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  expect(screen.getByRole("status").textContent).toBe(
    "Stopping Researcher. This can take up to a minute.",
  );
  view.rerender(
    view.ui({
      ...props,
      record: {
        ...props.record,
        attempt: { ...props.record.attempt!, status: "cancelled" },
      },
    }),
  );
  expect(
    screen.queryByText("Stopping Researcher. This can take up to a minute."),
  ).toBeNull();
});
test("a colleague who did not start the assignment has no Stop, while its starter does", () => {
  const props = options();
  props.manager = false;
  props.record.attempt!.requester_id = "colleague";
  const view = show(props);
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  props.record = {
    ...props.record,
    attempt: { ...props.record.attempt!, requester_id: "reader" },
  };
  view.rerender(view.ui(props));
  expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
});
test("a failed start reads the exact run and offers a named fixed refusal without diagnostics", async () => {
  const props = options();
  props.record.attempt!.status = "failed";
  show(props);
  expect(await screen.findByText(/Too much is running at once/)).toBeTruthy();
  expect(readWorkRun).toHaveBeenCalledWith(
    "work-chat",
    "run",
    expect.any(AbortSignal),
  );
  expect(
    screen.getByText(
      "Too much is running at once, so Researcher could not start. Press Resume again in a minute.",
    ),
  ).toBeTruthy();
});
test("a contained attempt without a report explains the interruption and links to files", () => {
  const props = options();
  props.record.attempt!.status = "failed";
  props.record.attempt!.contained = { reason: "outcome-uncertain", at: "now" };
  show(props);
  expect(
    screen.getByText(/its workspace was closed to keep the files safe/i),
  ).toBeTruthy();
  expect(screen.getByRole("link", { name: "Open its files" })).toBeTruthy();
  expect(screen.queryByText("outcome-uncertain")).toBeNull();
  expect(readWorkRun).not.toHaveBeenCalled();
});
test("an unsubmitted report explains how to recover without showing it as a result", () => {
  const props = options();
  props.record.attempt!.status = "failed";
  props.record.attempt!.contained = { reason: "outcome-uncertain", at: "now" };
  props.record.attempt!.candidate = {
    id: "outcome",
    statement: "Draft complete",
    evidence_revision: 1,
    sources: [],
  };
  show(props);
  expect(
    screen.getByText(
      "Researcher's workspace stopped unexpectedly while it was working on this. It had written a completion report before this happened; the report was not submitted. Press Resume so it can check the work and report again.",
    ),
  ).toBeTruthy();
  expect(screen.queryByText("Draft complete")).toBeNull();
  expect(screen.queryByRole("link", { name: "Open its files" })).toBeNull();
  expect(screen.queryByText("outcome-uncertain")).toBeNull();
  expect(readWorkRun).not.toHaveBeenCalled();
});
test("work ending without a result explains where to answer only on an open assignment without a request", () => {
  const props = options();
  props.record.attempt!.status = "succeeded";
  const view = show(props);
  expect(
    screen.getByText(/Researcher stopped without reporting a result/),
  ).toBeTruthy();
  view.rerender(
    view.ui({
      ...props,
      record: {
        ...props.record,
        status: "blocked",
        human_input_request_id: "request",
      },
    }),
  );
  expect(
    screen.queryByText(/Researcher stopped without reporting a result/),
  ).toBeNull();
});
test.each([
  ["en-US", /Press Resume to go on\.$/, /edit the task/],
  ["zh-CN", /点击“恢复执行”继续。$/, /编辑/],
] as const)(
  "somebody who may only resume is not told to edit, in %s",
  async (locale, ending, edit) => {
    const props = options();
    props.record.attempt!.status = "succeeded";
    props.reader = { name: "Researcher", isOwner: false, owner: "Casey Hall" };
    props.manager = false;
    await act(async () => {
      show(props, locale);
    });
    expect(screen.getByText(ending)).toBeTruthy();
    expect(screen.queryByText(edit)).toBeNull();
  },
);
test("unknown stop outcomes offer only a manual exact retry", async () => {
  rs.mocked(api.commandWork).mockRejectedValueOnce(new TypeError("PRIVATE"));
  show();
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  fireEvent.click(screen.getByRole("button", { name: "Stop now" }));
  await screen.findByText("The work could not be stopped. Try again.");
  expect(api.commandWork).toHaveBeenCalledTimes(1);
  const body = rs.mocked(api.commandWork).mock.calls[0]![2];
  fireEvent.click(screen.getByRole("button", { name: "Retry same request" }));
  await waitFor(() => expect(api.commandWork).toHaveBeenCalledTimes(2));
  expect(rs.mocked(api.commandWork).mock.calls[1]![2]).toEqual(body);
});
test.each(["cancelled", "failed", "succeeded"] as const)(
  "a stop that failed is told until the work has ended: %s",
  async (status) => {
    rs.mocked(api.commandWork).mockRejectedValueOnce(new TypeError("PRIVATE"));
    const props = options();
    const view = show(props);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    fireEvent.click(screen.getByRole("button", { name: "Stop now" }));
    const failed = "The work could not be stopped. Try again.";
    await screen.findByText(failed);
    const as = (status: "stopping" | "cancelled" | "failed" | "succeeded") =>
      view.rerender(
        view.ui({
          ...props,
          record: {
            ...props.record,
            attempt: { ...props.record.attempt!, status },
          },
        }),
      );
    // The server wrote it down, and may not have passed it on.
    as("stopping");
    expect(screen.getByText(failed)).toBeTruthy();
    as(status);
    expect(screen.queryByText(failed)).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Retry same request" }),
    ).toBeNull();
  },
);
const newer = (props: WorkAttemptBoxProps, id = "f".repeat(32)) => ({
  ...props,
  record: { ...props.record, attempt: { ...props.record.attempt!, id } },
});
test.each([
  ["got no answer", () => Promise.reject(new TypeError("PRIVATE"))],
  [
    "came too late",
    () =>
      Promise.reject(
        new api.InstanceApiError(409, "PRIVATE", "no-running-attempt"),
      ),
  ],
])("a stop that %s says so once newer work is there", async (_, answer) => {
  rs.mocked(api.commandWork).mockImplementationOnce(answer);
  const props = options();
  const view = show(props);
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  fireEvent.click(screen.getByRole("button", { name: "Stop now" }));
  await screen.findByText(/could not be stopped|nothing to stop/);
  view.rerender(view.ui(newer(props)));
  expect(screen.getByRole("status").textContent).toBe(
    "The work you wanted to stop has already ended. Researcher is working on this again.",
  );
  expect(screen.queryByRole("button", { name: /^Retry/ })).toBeNull();
  expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
});
test("newer work that comes while a stop is under way does not take its answer away", async () => {
  let fail!: (error: Error) => void;
  rs.mocked(api.commandWork).mockReturnValueOnce(
    new Promise((_, reject) => (fail = reject)),
  );
  const props = options();
  const view = show(props);
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  fireEvent.click(screen.getByRole("button", { name: "Stop now" }));
  view.rerender(view.ui(newer(props)));
  await act(async () => fail(new TypeError("PRIVATE")));
  expect(screen.getByRole("status").textContent).toMatch(
    /has already ended\. Researcher is working/,
  );
  expect(screen.queryByRole("dialog")).toBeNull();
});
test("newer work can be stopped although the stop of the last one arrived", async () => {
  const props = options();
  const view = show(props);
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  fireEvent.click(screen.getByRole("button", { name: "Stop now" }));
  await screen.findByText(/^Stopping Researcher/);
  view.rerender(view.ui(newer(props)));
  expect(screen.queryByRole("status")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  fireEvent.click(screen.getByRole("button", { name: "Stop now" }));
  await waitFor(() => expect(api.commandWork).toHaveBeenCalledTimes(2));
  expect(rs.mocked(api.commandWork).mock.calls[1]![2]).toMatchObject({
    attempt_id: "f".repeat(32),
  });
});
test("the owner stops what another person started", () => {
  const props = options();
  props.record.attempt!.requester_id = "colleague";
  show(props);
  expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
});
test("a person it is shared with has no Stop for another's attempt, whatever the caller passes", () => {
  const props = options();
  props.instance = workInstance({ access: "shared", owner_id: "casey" });
  props.record.attempt!.requester_id = "colleague";
  show(props);
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
});
test("the conversation of an attempt is a link only for who may read it", () => {
  const props = options();
  props.record.attempt!.status = "succeeded";
  const view = show(props);
  const link = () =>
    screen.queryByRole("link", { name: "Open the conversation" });
  expect(link()?.getAttribute("href")).toBe("/workspace/chats/work-chat");
  props.record = {
    ...props.record,
    attempt: { ...props.record.attempt!, conversation_readable: false },
  };
  view.rerender(view.ui(props));
  expect(link()).toBeNull();
  expect(screen.getByText(enUS.synths.work.privateAttempt)).toBeTruthy();
});
test("work that began at its time was started by nobody", () => {
  const props = options();
  props.record.attempt!.started_at = "2026-10-16T07:12:00Z";
  props.record.attempt!.by_schedule = true;
  const view = show(props);
  const said = (locale: string) =>
    new Intl.DateTimeFormat(locale, { timeStyle: "short" }).format(
      new Date(props.record.attempt!.started_at!),
    );
  expect(view.container.textContent).toContain(
    `Researcher is working on this. Started at ${said("en-US")} by itself, as scheduled.`,
  );
  expect(view.container.textContent).not.toContain("Jordan");
});
test("the start line stays on the admitted time as the assignment updates", () => {
  const props = options();
  props.record.updated_at = "2026-10-16T08:00:00Z";
  props.record.attempt!.workspace = "starting";
  props.record.attempt!.started_at = "2026-10-16T07:12:00Z";
  const view = show(props);
  const at = new Intl.DateTimeFormat("en-US", { timeStyle: "short" }).format(
    new Date(props.record.attempt!.started_at),
  );
  const starting = `Researcher is working on this. Started at ${at} by Jordan.`;
  expect(screen.getByText(starting)).toBeTruthy();
  view.rerender(
    view.ui({
      ...props,
      record: {
        ...props.record,
        updated_at: "2026-10-16T09:30:00Z",
        attempt: { ...props.record.attempt!, workspace: "ready" },
      },
    }),
  );
  expect(screen.getByText(starting)).toBeTruthy();
});
test("a cancelled assignment names the earliest stop in the current history bracket", async () => {
  const props = options();
  props.record.attempt!.status = "cancelled";
  function event(
    action: string,
    minute: number,
    report?: api.WorkEvent["report"],
  ): api.WorkEvent {
    return {
      id: action,
      actor_id: "person",
      actor_kind: "human",
      action,
      revision: minute,
      assignment_revision: 2,
      created_at: `2026-10-16T07:${minute}:00Z`,
      note: null,
      record: props.record,
      report,
    };
  }
  rs.mocked(api.workHistory).mockResolvedValue({
    events: [
      event("attempt_settled", 59, { attempt_id: props.record.attempt!.id }),
      event("cancel", 58),
      event("stop", 57),
      event("activate", 56),
    ],
  });
  show(props);
  const stopped = await screen.findByText(/Stopped by Jordan at/);
  const when = new Date("2026-10-16T07:57:00Z");
  if (when.toDateString() !== new Date().toDateString())
    expect(stopped.textContent).toContain(
      when.toLocaleDateString("en-US", { month: "short", day: "numeric" }),
    );
  expect(screen.queryByText(/withdrew the task/)).toBeNull();
});
test("a retired conflict read cannot issue a follow-up Stop or update its old view", async () => {
  let resolve!: (value: api.WorkRecord) => void;
  const reading = new Promise<api.WorkRecord>((done) => {
    resolve = done;
  });
  rs.mocked(api.commandWork).mockRejectedValueOnce(
    new api.InstanceApiError(409, "PRIVATE", "revision-conflict"),
  );
  rs.mocked(api.getWork).mockReturnValue(reading);
  const view = show();
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  fireEvent.click(screen.getByRole("button", { name: "Stop now" }));
  await waitFor(() => expect(api.getWork).toHaveBeenCalledTimes(1));
  const signal = rs.mocked(api.getWork).mock.calls[0]![2]!;
  view.unmount();
  expect(signal.aborted).toBe(true);
  await act(async () => {
    resolve({ ...workRecord(), revision: 6 });
  });
  expect(api.commandWork).toHaveBeenCalledTimes(1);
  expect(changed).not.toHaveBeenCalled();
});

test.each([
  [
    "en-US",
    "Researcher's workspace closed during this task. Check the files before continuing.",
  ],
  ["zh-CN", "这项任务期间，Researcher 的工作区已关闭。请先检查文件，再继续。"],
] as const)(
  "shows the observed workspace closure for an interrupted assignment in %s",
  async (locale, message) => {
    const props = options();
    props.record.attempt!.status = "failed";
    props.record.attempt!.contained = { reason: "storage-recovery", at: "now" };
    await act(async () => {
      show(props, locale);
    });
    expect(screen.getByText(message)).toBeDefined();
  },
);
const STEP_LIMIT = {
  "en-US": [
    "Researcher stopped before it finished: it used up the steps one piece of work may take. What it did so far is in its files. Press Resume to go on, or edit the task to ask for less.",
    "Researcher stopped before it finished: it used up the steps one piece of work may take. What it did so far is in its files. Press Resume to go on.",
  ],
  "zh-CN": [
    "Researcher 尚未完成就停止了：它已用完一项工作允许的步骤数。已完成的内容保留在它的文件中。点击“恢复执行”继续，或编辑任务以减少工作内容。",
    "Researcher 尚未完成就停止了：它已用完一项工作允许的步骤数。已完成的内容保留在它的文件中。点击“恢复执行”继续。",
  ],
} as const;
test.each(["en-US", "zh-CN"] as const)(
  "an attempt that used up its steps says so to the owner and to a colleague (%s)",
  (locale) => {
    // A colleague cannot read somebody else's run, so the assignment says it.
    rs.mocked(readWorkRun).mockRejectedValue(new Error("Run not found"));
    const props = options();
    props.record.attempt!.status = "failed";
    props.record.attempt!.stop_reason = "recursion_capped";
    const [owner, colleague] = STEP_LIMIT[locale];
    const view = show(props, locale);
    expect(screen.getByText(owner)).toBeTruthy();
    view.rerender(view.ui({ ...props, manager: false }));
    expect(screen.getByText(colleague)).toBeTruthy();
    expect(screen.queryByText(owner)).toBeNull();
    expect(screen.queryByRole("link", { name: "Provider" })).toBeNull();
  },
);
test("an attempt that failed for another reason keeps the general sentence", async () => {
  rs.mocked(readWorkRun).mockResolvedValue({ stop_reason: null });
  const props = options();
  props.record.attempt!.status = "failed";
  show(props);
  expect(
    await screen.findByText(
      /Researcher stopped working on this because of an error\./,
    ),
  ).toBeTruthy();
  expect(screen.queryByText(/used up the steps/)).toBeNull();
});
