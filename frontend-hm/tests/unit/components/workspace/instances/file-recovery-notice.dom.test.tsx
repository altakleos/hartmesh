import { afterEach, expect, rs, test } from "@rstest/core";
import { act, cleanup, render, screen } from "@testing-library/react";

import { WaitingForChange } from "@/components/workspace/instances/file-recovery-notice";
import { I18nProvider } from "@/core/i18n/context";

afterEach(() => {
  cleanup();
  rs.useRealTimers();
});

function waitAMinute(isOwner: boolean, owner: string | null) {
  rs.useFakeTimers();
  render(
    <I18nProvider initialLocale="en-US">
      <WaitingForChange reader={{ name: "Nova", isOwner, owner }} />
    </I18nProvider>,
  );
  act(() => {
    rs.advanceTimersByTime(60_000);
  });
  return screen.getByRole("status").textContent;
}

test("the owner is not told to ask themself", () => {
  expect(waitAMinute(true, "you")).toBe(
    "Nova's files are waiting for a change to be settled.",
  );
});

test("another reader is told whom to ask", () => {
  expect(waitAMinute(false, "Ana")).toContain("ask Ana");
});
