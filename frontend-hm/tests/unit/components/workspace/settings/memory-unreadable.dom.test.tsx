import { afterEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/threads/hooks", () => ({
  useThreadMetadata: () => ({ data: null }),
}));

import { MemorySettingsPage } from "@/components/workspace/settings/memory-settings-page";
import { fetch } from "@/core/api/fetcher";
import { I18nProvider } from "@/core/i18n/context";

afterEach(() => {
  cleanup();
  rs.mocked(fetch).mockReset();
});

/** The page under a client that keeps the retries and only skips their waits. */
function open(status: number) {
  rs.mocked(fetch).mockImplementation(async () =>
    Response.json({ detail: "private detail" }, { status }),
  );
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retryDelay: 0 } } })
      }
    >
      <I18nProvider initialLocale="en-US">
        <MemorySettingsPage />
      </I18nProvider>
    </QueryClientProvider>,
  );
}

it.each([
  [503, 1],
  [500, 4],
])(
  "says that the memory could not be loaded after a %i, having read %i time(s)",
  async (status, reads) => {
    open(status);

    await screen.findByText("Memory could not be loaded.");
    expect(screen.queryByText("private detail")).toBeNull();
    expect(screen.queryByRole("button", { name: "Add a fact" })).toBeNull();
    expect(rs.mocked(fetch)).toHaveBeenCalledTimes(reads);
  },
);
