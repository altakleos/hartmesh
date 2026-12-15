import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ComponentProps } from "react";

const listing = rs.hoisted(() => ({
  isPending: false,
  isError: false,
  hasNextPage: false,
  isFetchingNextPage: false,
  refetch: rs.fn(),
  fetchNextPage: rs.fn(),
  data: undefined as
    | { conversations: SnapshotSummary[]; truncated: boolean }
    | undefined,
}));
const retained = rs.hoisted(() => ({
  data: undefined as RetainedSharedFile[] | undefined,
}));
rs.mock("@/core/shared-conversations/hooks", () => ({
  useSharing: () => ({
    scope: "default",
    settled: true,
    can: () => true,
    failed: false,
  }),
  useSnapshotList: () => listing,
  useRetainedSharedFiles: () => retained.data,
}));
rs.mock("@/core/features", () => ({ useDocumentTitle: () => undefined }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "default", system_role: "user" } }),
}));
rs.mock("@/core/people/hooks", () => ({
  usePeople: (ids: string[]) =>
    new Map(
      ids.map((id) => [
        id,
        {
          status: "ready",
          person: {
            id,
            name: "Drew Kent",
            email: "drew@example.test",
            active: true,
          },
        },
      ]),
    ),
}));
rs.mock("next/link", () => ({
  default: ({
    href,
    scroll: _scroll,
    ...props
  }: ComponentProps<"a"> & { scroll?: boolean }) => (
    <a href={href} {...props} />
  ),
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn() }),
  usePathname: () => "/workspace/files/conversations",
}));

import SharedConversationsPage from "@/app/workspace/files/conversations/page";
import { SidebarProvider } from "@/components/ui/sidebar";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import type {
  RetainedSharedFile,
  SnapshotSummary,
} from "@/core/shared-conversations/protocol";

const entry: SnapshotSummary = {
  publication_id: "one",
  title: "A conversation about winter inspections at the warehouse",
  publisher: "drew@example.test",
  publisher_id: "drew",
  published_at: "2026-12-01T12:00:00Z",
};

function show() {
  render(
    <I18nContext.Provider
      value={{ t: enUS, locale: "en-US", setLocale: () => undefined }}
    >
      <QueryClientProvider client={new QueryClient()}>
        <SidebarProvider>
          <SharedConversationsPage />
        </SidebarProvider>
      </QueryClientProvider>
    </I18nContext.Provider>,
  );
}

beforeEach(() => {
  Object.assign(listing, {
    isPending: false,
    isError: false,
    hasNextPage: false,
    data: { conversations: [], truncated: false },
  });
  listing.refetch.mockClear();
  listing.fetchNextPage.mockClear();
  retained.data = undefined;
});
afterEach(cleanup);

it("draws six placeholders while the company list loads", () => {
  listing.isPending = true;
  show();
  const status = screen.getByRole("status", { name: /loading/i });
  expect(status.querySelectorAll('[aria-hidden="true"]')).toHaveLength(6);
  expect(screen.queryByText("No conversation is shared yet.")).toBeNull();
});

it("gives empty shared conversations its own heading and how to share one", () => {
  show();
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
    "Shared conversations",
  );
  expect(screen.getByText("No conversation is shared yet.")).toBeTruthy();
  expect(
    screen.getByText(
      "To share one, open the conversation's menu and choose “Share conversation with everyone…”.",
    ),
  ).toBeTruthy();
});

it("uses localized failure words and retries the list", () => {
  listing.isError = true;
  show();
  expect(screen.getByRole("alert").textContent).toContain(
    "Shared conversations could not be loaded.",
  );
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(listing.refetch).toHaveBeenCalledTimes(1);
});

it("shows titles in full with resolved attribution and keeps the cursor action", () => {
  listing.data = { conversations: [entry], truncated: true };
  listing.hasNextPage = true;
  show();
  const link = screen.getByRole("link", {
    name: /A conversation about winter inspections at the warehouse/,
  });
  expect(link.textContent).toContain("Shared by Drew Kent · Dec 1");
  expect(link.getAttribute("href")).toBe("/workspace/files/conversations/one");
  expect(
    screen.getByText("Only part of the shared conversation list is shown."),
  ).toBeTruthy();
  fireEvent.click(
    screen.getByRole("button", { name: "Load more conversations" }),
  );
  expect(listing.fetchNextPage).toHaveBeenCalledTimes(1);
});

it("displays retained files with resolved names instead of raw publication addresses", () => {
  retained.data = [{ path: "retained.txt", publisher_id: "drew" }];
  show();
  expect(screen.getByRole("status").textContent).toMatch(
    /Files kept.*retained.txt.*Drew Kent/,
  );
  expect(screen.queryByText(/drew@example.test/)).toBeNull();
});
