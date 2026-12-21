import { afterEach, expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";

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
  rs.clearAllMocks();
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
function show(ids: string[], locale: "en-US" | "zh-CN" = "en-US") {
  render(
    <I18nContext.Provider
      value={{
        t: locale === "zh-CN" ? zhCN : enUS,
        locale,
        setLocale: rs.fn(),
      }}
    >
      <QueryClientProvider client={new QueryClient()}>
        {ids.map((id) => (
          <ScheduledMessage key={id} origin={{ ...origin, task_run_id: id }} />
        ))}
      </QueryClientProvider>
    </I18nContext.Provider>,
  );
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
