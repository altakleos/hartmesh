import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

import {
  ScheduledTaskNotices,
  ScheduledTaskNoticeSlot,
} from "@/components/workspace/scheduled-task-notices";
import { I18nProvider } from "@/core/i18n/context";
import type { ScheduledTaskNotice } from "@/core/scheduled-tasks/types";

const state = rs.hoisted(() => ({
  notices: [] as ScheduledTaskNotice[],
  pathname: "/workspace/chats/new",
  updatedAt: 0,
  toast: Object.assign(rs.fn(), { dismiss: rs.fn() }),
  router: { push: rs.fn() },
  acknowledge: rs.fn(),
}));

rs.mock("sonner", () => ({ toast: state.toast, Toaster: () => null }));
rs.mock("next/navigation", () => ({
  usePathname: () => state.pathname,
  useRouter: () => state.router,
}));
rs.mock("@/core/scheduled-tasks/hooks", () => ({
  useAcknowledgeScheduledTaskNotice: () => ({ mutateAsync: state.acknowledge }),
  useScheduledTaskNotices: () => ({
    data: state.notices,
    dataUpdatedAt: state.updatedAt,
  }),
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

function noticeRegion(withInlineSlot = true) {
  return (
    <I18nProvider initialLocale="en-US">
      <ScheduledTaskNotices>
        {withInlineSlot && <ScheduledTaskNoticeSlot />}
      </ScheduledTaskNotices>
    </I18nProvider>
  );
}

function showNotice(notices: ScheduledTaskNotice[]) {
  state.notices = notices;
  render(noticeRegion());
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

beforeEach(() => {
  state.pathname = "/workspace/chats/new";
  state.updatedAt = 0;
  state.toast.mockReset();
  state.toast.dismiss.mockClear();
});
afterEach(cleanup);

test("leaves a floating notice in place until the chat can receive it", () => {
  state.notices = [failure];
  state.pathname = "/workspace/files";
  state.toast.mockReturnValue(41);
  const { rerender } = render(noticeRegion(false));
  expect(state.toast).toHaveBeenCalledTimes(1);
  expect(state.toast.mock.calls[0]?.[1]?.toasterId).toBeUndefined();

  state.pathname = "/workspace/chats/new";
  rerender(noticeRegion(false));
  expect(state.toast).toHaveBeenCalledTimes(1);
  expect(state.toast.dismiss).not.toHaveBeenCalled();

  rerender(noticeRegion());
  expect(state.toast).toHaveBeenCalledTimes(2);
  expect(state.toast.mock.calls[1]?.[1]?.id).toBe(41);
  expect(state.toast.mock.calls[1]?.[1]?.toasterId).toBeDefined();
});

test("opening a chat directly publishes the notice once in its inline slot", () => {
  state.notices = [failure];
  const { rerender } = render(noticeRegion(false));
  expect(state.toast).not.toHaveBeenCalled();

  rerender(noticeRegion());
  expect(state.toast).toHaveBeenCalledTimes(1);
  expect(state.toast.mock.calls[0]?.[1]?.toasterId).toBeDefined();
});

test("does not queue a dismissal before any notice has been shown", () => {
  state.notices = [];
  const { unmount } = render(noticeRegion());
  unmount();
  expect(state.toast).not.toHaveBeenCalled();
  expect(state.toast.dismiss).not.toHaveBeenCalled();
});

test("presents a fresh toast after a dismissal and an unchanged notice refresh", () => {
  state.notices = [failure];
  state.toast.mockReturnValueOnce(41).mockReturnValueOnce(42);
  const { rerender, unmount } = render(noticeRegion());
  const options = state.toast.mock.calls[0]?.[1] as {
    onDismiss?: (toast: { id: number }) => void;
  };
  options.onDismiss?.({ id: 41 });
  expect(state.toast).toHaveBeenCalledTimes(1);

  state.updatedAt = 15_000;
  rerender(noticeRegion());
  expect(state.toast).toHaveBeenCalledTimes(2);
  expect(state.toast.mock.calls[1]?.[1]?.id).toBeUndefined();
  expect(state.acknowledge).not.toHaveBeenCalled();
  unmount();
  expect(state.toast.dismiss).toHaveBeenCalledExactlyOnceWith(42);
});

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
