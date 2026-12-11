import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

import { ScheduledTaskNotices } from "@/components/workspace/scheduled-task-notices";
import { I18nProvider } from "@/core/i18n/context";
import type { ScheduledTaskNotice } from "@/core/scheduled-tasks/types";

const state = rs.hoisted(() => ({
  notices: [] as ScheduledTaskNotice[],
  toast: Object.assign(rs.fn(), { dismiss: rs.fn() }),
  router: { push: rs.fn() },
  acknowledge: rs.fn(),
}));

rs.mock("sonner", () => ({ toast: state.toast, Toaster: () => null }));
rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace/chats/new",
  useRouter: () => state.router,
}));
rs.mock("@/core/scheduled-tasks/hooks", () => ({
  useAcknowledgeScheduledTaskNotice: () => ({ mutateAsync: state.acknowledge }),
  useScheduledTaskNotices: () => ({ data: state.notices }),
}));

const failure: ScheduledTaskNotice = {
  id: "notice-a",
  task_id: "task-a",
  title: "Warehouse summary",
  timezone: "UTC",
  failures: 1,
  last_failure_at: "2026-11-20T16:00:00Z",
};
const pause: ScheduledTaskNotice = {
  ...failure,
  id: "notice-b",
  task_id: "task-b",
  title: "Stock report",
  failures: 0,
  last_failure_at: null,
  pause: { reason: "schedule_invalid", at: "2026-11-20T15:00:00Z" },
};

function showNotice(notices: ScheduledTaskNotice[]) {
  state.notices = notices;
  render(
    <I18nProvider initialLocale="en-US">
      <ScheduledTaskNotices>{null}</ScheduledTaskNotices>
    </I18nProvider>,
  );
  expect(state.toast).toHaveBeenCalledTimes(1);
  const [message, options] = state.toast.mock.calls[0] as [
    ReactNode,
    { action: ReactNode; duration: number },
  ];
  expect(options.duration).toBe(Infinity);
  render(
    <>
      {message}
      {options.action}
    </>,
  );
  return screen.getByRole("status");
}

beforeEach(() => state.toast.mockClear());
afterEach(cleanup);

test("shows three failures of one task in a persistent notice", () => {
  const notice = showNotice([{ ...failure, failures: 3 }]);
  expect(notice.textContent).toMatch(
    /^“Warehouse summary” did not finish 3 times\. The last was /,
  );
  expect(screen.getByRole("button", { name: "Open the task" })).toBeDefined();
  expect(screen.getByRole("button", { name: "Dismiss" })).toBeDefined();
});

test("names the product and the paused task in the single notice", () => {
  const notice = showNotice([pause]);
  expect(notice.textContent).toMatch(/^HartMesh paused “Stock report” /);
  expect(screen.getByRole("button", { name: "Open the task" })).toBeDefined();
});

test.each([
  [
    [failure, { ...failure, id: "notice-c", task_id: "task-c" }],
    "2 scheduled tasks did not finish.",
  ],
  [
    [failure, { ...failure, id: "notice-c", task_id: "task-c" }, pause],
    "3 scheduled tasks need a look: 2 did not finish, 1 was paused.",
  ],
  [
    [pause, { ...pause, id: "notice-c", task_id: "task-c" }],
    "2 scheduled tasks were paused.",
  ],
] satisfies Array<[ScheduledTaskNotice[], string]>)(
  "summarizes multiple scheduled tasks in one notice",
  (notices, text) => {
    expect(showNotice(notices).textContent).toBe(text);
    expect(
      screen.getByRole("button", { name: "Open Scheduled tasks" }),
    ).toBeDefined();
  },
);
