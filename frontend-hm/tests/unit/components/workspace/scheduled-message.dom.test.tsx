import { afterEach, expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";

import { ScheduledMessage } from "@/components/workspace/messages/scheduled-message";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import { fetchScheduledTaskRuns } from "@/core/scheduled-tasks/api";

rs.mock("@/core/scheduled-tasks/api", () => ({
  fetchScheduledTaskRuns: rs.fn(),
}));
afterEach(() => {
  cleanup();
  rs.mocked(fetchScheduledTaskRuns).mockReset();
  rs.useRealTimers();
});
const origin = {
  task_id: "inventory",
  task_title: "Warehouse totals",
  scheduled_for: "2024-01-10T14:00:00Z",
  timezone: "America/Denver",
  instructions: "List the totals.\nInclude freight.",
  trigger: "manual",
  task_run_id: "first",
} as const;
type Runs = Awaited<ReturnType<typeof fetchScheduledTaskRuns>>;

function show(ids: string[], locale: "en-US" | "zh-CN" = "en-US") {
  const client = new QueryClient();
  const cards = (occurrences: string[]) => (
    <I18nContext.Provider
      value={{
        t: locale === "zh-CN" ? zhCN : enUS,
        locale,
        setLocale: rs.fn(),
      }}
    >
      <QueryClientProvider client={client}>
        {occurrences.map((id) => (
          <ScheduledMessage key={id} origin={{ ...origin, task_run_id: id }} />
        ))}
      </QueryClientProvider>
    </I18nContext.Provider>
  );
  const view = render(cards(ids));
  return (next: string[]) => view.rerender(cards(next));
}
for (const [locale, t] of [
  ["en-US", enUS],
  ["zh-CN", zhCN],
] as const) {
  test(`a task card identifies the service that needed approval in ${locale}`, async () => {
    const error =
      enUS.scheduledTasks.outcome.errors.service_asked_nobody!.replace(
        "{vendor}",
        "Valley",
      );
    const sentence =
      t.scheduledTasks.outcome.errors.service_asked_nobody!.replace(
        "{vendor}",
        "Valley",
      );
    const runs = [{ id: "first", status: "failed", error }];
    rs.mocked(fetchScheduledTaskRuns).mockResolvedValue(
      runs as Awaited<ReturnType<typeof fetchScheduledTaskRuns>>,
    );
    show(["first"], locale);
    await screen.findByText(sentence, { exact: false });
    if (locale === "zh-CN")
      expect(document.body.textContent).not.toContain(error);
  });

  test(`a task card explains model failures in ${locale}`, async () => {
    const runs = [
      { id: "first", status: "failed", error: "model unavailable during task" },
      {
        id: "second",
        status: "failed",
        error: "task message rejected by: Copper",
      },
    ];
    rs.mocked(fetchScheduledTaskRuns).mockResolvedValue(
      runs as Awaited<ReturnType<typeof fetchScheduledTaskRuns>>,
    );
    show(["first", "second"], locale);
    await screen.findByText(t.chatModels.scheduledFailure, { exact: false });
    await screen.findByText(t.chatModels.notAccepted("Copper"), {
      exact: false,
    });
    for (const run of runs)
      expect(document.body.textContent).not.toContain(run.error);
  });
}

test("manual times use the task clock and keep the instructions", async () => {
  rs.mocked(fetchScheduledTaskRuns).mockResolvedValue([]);
  show(["first"]);
  const group = screen.getByRole("group", {
    name: "Scheduled task: Warehouse totals",
  });
  expect(group.textContent).toMatch(
    /You started it Wednesday, Jan 10, 2024 at 7:00 AM/,
  );
  if (Intl.DateTimeFormat().resolvedOptions().timeZone !== "America/Denver")
    expect(group.textContent).toContain(", Denver time.");
  expect(group.textContent).toContain(origin.instructions);
  expect(
    screen.getByRole("link", { name: "Open the task" }).getAttribute("href"),
  ).toBe("/workspace/scheduled-tasks?task=inventory");
});
test("three occurrences share one history read and only recent failures show a reason", async () => {
  const runs = Array.from({ length: 21 }, (_, n) => ({
    id: String(n),
    status: n === 1 ? "running" : "failed",
    error: "private error details",
  }));
  rs.mocked(fetchScheduledTaskRuns).mockResolvedValue(
    runs as Awaited<ReturnType<typeof fetchScheduledTaskRuns>>,
  );
  show(["0", "1", "20"]);
  expect(screen.getAllByRole("group")).toHaveLength(3);
  await screen.findByText(
    "It did not finish. Something went wrong while it was working.",
  );
  expect(screen.queryByText(/private error details/)).toBeNull();
  expect(fetchScheduledTaskRuns).toHaveBeenCalledTimes(1);
  expect(fetchScheduledTaskRuns).toHaveBeenCalledWith("inventory", 20, 0);
});

test("explains why the scheduled goal was not reached inside its conversation", async () => {
  rs.mocked(fetchScheduledTaskRuns).mockResolvedValue([
    {
      id: "first",
      status: "unmet",
      error: "model_stream_interrupted",
    },
  ] as Awaited<ReturnType<typeof fetchScheduledTaskRuns>>);
  show(["first"]);
  expect(
    await screen.findByText(/The actions in that reply did not run/),
  ).toBeTruthy();
});

test("an open conversation picks up its interrupted occurrence and then stops polling", async () => {
  rs.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  const read = rs.mocked(fetchScheduledTaskRuns);
  read
    .mockResolvedValueOnce([{ id: "first", status: "running" }] as Runs)
    .mockResolvedValue([
      { id: "first", status: "unmet", error: "model_stream_interrupted" },
    ] as Runs);
  await act(async () => show(["first", "older"]));
  expect(read).toHaveBeenCalledTimes(1);
  await act(async () => {
    await rs.advanceTimersByTimeAsync(15_000);
  });
  expect(read).toHaveBeenCalledTimes(2);
  expect(
    await screen.findByText(/The actions in that reply did not run/),
  ).toBeTruthy();
  await act(async () => {
    await rs.advanceTimersByTimeAsync(45_000);
  });
  expect(read).toHaveBeenCalledTimes(2);
});

test("a new launch refreshes a finished task page in the same open chat, then tracks only the new run", async () => {
  rs.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  const read = rs.mocked(fetchScheduledTaskRuns);
  const first = { id: "first", status: "success" };
  read
    .mockResolvedValueOnce([first] as Runs)
    .mockResolvedValueOnce([{ id: "second", status: "running" }, first] as Runs)
    .mockResolvedValue([
      { id: "second", status: "unmet", error: "model_stream_interrupted" },
      first,
    ] as Runs);
  const update = show(["first"]);
  await act(async () => {
    await rs.advanceTimersByTimeAsync(30_000);
  });
  expect(read).toHaveBeenCalledTimes(1);
  await act(async () => update(["first", "second"]));
  expect(read).toHaveBeenCalledTimes(2);
  expect(read).toHaveBeenLastCalledWith("inventory", 20, 0);
  await act(async () => {
    await rs.advanceTimersByTimeAsync(15_000);
  });
  const notice = await screen.findByText(
    /The actions in that reply did not run/,
  );
  const cards = screen.getAllByRole("group");
  expect(cards[0]?.contains(notice)).toBe(false);
  expect(cards[1]?.contains(notice)).toBe(true);
  await act(async () => {
    await rs.advanceTimersByTimeAsync(60_000);
  });
  expect(read).toHaveBeenCalledTimes(3);
});

test("new cards share one bounded lookup, including an older launch outside the first page", async () => {
  rs.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  const read = rs.mocked(fetchScheduledTaskRuns);
  const first = { id: "first", status: "success" };
  read
    .mockResolvedValueOnce([first] as Runs)
    .mockResolvedValue([
      { id: "second", status: "unmet", error: "model_stream_interrupted" },
      first,
    ] as Runs);
  const update = show(["first"]);
  await act(async () => {
    await rs.advanceTimersByTimeAsync(1);
  });
  const ids = ["older", "first", "second"];
  await act(async () => update(ids));
  expect(read).toHaveBeenCalledTimes(2);
  expect(
    await screen.findByText(/The actions in that reply did not run/),
  ).toBeTruthy();
  update(ids);
  await act(async () => {
    await rs.advanceTimersByTimeAsync(90_000);
  });
  expect(read).toHaveBeenCalledTimes(2);
});

test("a denied history refresh stops polling even when the cached row was running", async () => {
  rs.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  const read = rs.mocked(fetchScheduledTaskRuns);
  read
    .mockResolvedValueOnce([{ id: "first", status: "running" }] as Runs)
    .mockRejectedValue(new Error("private error details"));
  const update = show(["first"]);
  await act(async () => {
    await rs.advanceTimersByTimeAsync(1);
    await rs.advanceTimersByTimeAsync(15_000);
  });
  expect(read).toHaveBeenCalledTimes(2);
  update(["first"]);
  await act(async () => {
    await rs.advanceTimersByTimeAsync(90_000);
  });
  expect(read).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("group").textContent).toContain(origin.instructions);
  expect(screen.queryByText(/private error details/)).toBeNull();
});

test("an already cached occurrence needs no extra read when its card appears", async () => {
  const read = rs.mocked(fetchScheduledTaskRuns);
  read.mockResolvedValue([
    { id: "second", status: "unmet", error: "model_stream_interrupted" },
    { id: "first", status: "success" },
  ] as Runs);
  const update = show(["second"]);
  await screen.findByText(/The actions in that reply did not run/);
  await act(async () => update(["first", "second"]));
  expect(read).toHaveBeenCalledTimes(1);
});
