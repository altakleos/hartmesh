import { afterEach, expect, rs, test } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import { LoadMoreHistoryIndicator } from "@/components/workspace/messages/message-list";
import { I18nProvider } from "@/core/i18n/context";

afterEach(() => {
  cleanup();
  rs.unstubAllGlobals();
});

test("a failed read of earlier messages offers a retry above the messages already present", async () => {
  rs.stubGlobal(
    "IntersectionObserver",
    class {
      observe = rs.fn();
      disconnect = rs.fn();
    },
  );
  const loadMore = rs
    .fn<() => Promise<boolean>>()
    .mockResolvedValueOnce(false)
    .mockResolvedValueOnce(true);
  render(
    <I18nProvider initialLocale="en-US">
      <div>
        <LoadMoreHistoryIndicator hasMore loadMore={loadMore} />
        <p>The delivery arrived this morning.</p>
      </div>
    </I18nProvider>,
  );

  fireEvent.click(screen.getByRole("button", { name: "Load more" }));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe("Earlier messages could not be loaded.");
  expect(
    alert.compareDocumentPosition(
      screen.getByText("The delivery arrived this morning."),
    ),
  ).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(loadMore).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  expect(loadMore).toHaveBeenCalledTimes(2);
});
