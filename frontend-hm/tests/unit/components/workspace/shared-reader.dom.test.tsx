import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { SnapshotReader } from "@/components/workspace/shared-conversations/reader";
import { I18nContext } from "@/core/i18n/context";
import { createEnUS } from "@/core/i18n/locales/en-US";
import { SnapshotError } from "@/core/shared-conversations/api";

const state = rs.hoisted(() => ({
  role: "user",
  detail: {} as Record<string, unknown>,
  retry: rs.fn(),
}));
rs.mock("@/core/shared-conversations/hooks", () => ({
  useSharing: () => ({
    account: "alex",
    scope: "test",
    settled: true,
    can: () => true,
  }),
  useSnapshotDetail: () => ({ ...state.detail, refetch: state.retry }),
  useRefreshShared: () => rs.fn(),
  useOwnSnapshots: () => ({
    query: {
      data: {
        conversations: [{ publication_id: "copy", thread_id: "original" }],
      },
    },
  }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "alex", system_role: state.role } }),
}));
rs.mock("@/core/people/hooks", () => ({
  usePeople: () =>
    new Map([
      ["lee", { status: "success", person: { name: "Lee", active: true } }],
      ["former", { status: "success", person: null }],
    ]),
}));
rs.mock("@/components/ui/sidebar", () => ({ SidebarTrigger: () => null }));
rs.mock("@/components/workspace/messages/markdown-content", () => ({
  MarkdownContent: ({ content }: { content: string }) => <p>{content}</p>,
}));
rs.mock("@/components/workspace/file-browser/workspace-file-detail", () => ({
  WorkspaceFileDetail: () => null,
}));
rs.mock("@/components/workspace/file-browser/workspace-files-list", () => ({}));
rs.mock("@/core/file-areas/file-action-lifetime", () => ({
  useFileActionLifetime: () => ({}),
}));
rs.mock("@/core/spaces/lifetime", () => ({
  useSpaceActionSignal: () => rs.fn(),
}));
rs.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));
rs.mock("next/navigation", () => ({
  useRouter: () => ({}),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/",
}));
rs.mock("@/env", () => ({ env: { NEXT_PUBLIC_STATIC_WEBSITE_ONLY: "false" } }));
const copy = {
  publication_id: "copy",
  title: "Quarterly sums",
  published_at: "2026-09-15T12:00:00Z",
  publisher_id: "lee",
  messages: [
    { type: "human", content: "Totals?" },
    { type: "ai", content: "Four." },
  ],
  files: [],
  answerer: { kind: "assistant" },
  can_remove: true,
};
function view() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <I18nContext.Provider
        value={{
          t: createEnUS("HartMesh"),
          locale: "en-US",
          setLocale: rs.fn(),
        }}
      >
        <SnapshotReader id="copy" />
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
}
beforeEach(() => {
  state.role = "user";
  state.detail = { data: copy };
  state.retry.mockClear();
});
afterEach(cleanup);
test.each(["admin", "user"])(
  "shared failure has no settings action for %s",
  (role) => {
    state.role = role;
    state.detail = {
      data: {
        ...copy,
        messages: [
          { type: "ai", content: "hidden", failure: { kind: "unanswered" } },
        ],
      },
    };
    view();
    expect(screen.getByText(/Ask an administrator\./)).toBeTruthy();
    expect(screen.queryByText("Open AI models")).toBeNull();
  },
);
test("shared messages localize typed errors and name an alternate", () => {
  state.detail = {
    data: {
      ...copy,
      messages: [
        {
          type: "ai",
          content: "Four.",
          line: { kind: "other_model", asked: "Copper", answered: "Bronze" },
        },
        {
          type: "ai",
          content: "hidden failure",
          failure: { kind: "not_accepted", model: "Copper" },
        },
      ],
    },
  };
  view();
  expect(
    screen.getByText("Copper could not answer, so Bronze did."),
  ).toBeTruthy();
  expect(
    screen.getByText(
      "Copper did not accept this message. Change it, choose another model, or start a new chat.",
    ),
  ).toBeTruthy();
  expect(screen.queryByText("hidden failure")).toBeNull();
  expect(screen.queryByRole("button", { name: "Send again" })).toBeNull();
});

test("a published answer shows no service card even with extra metadata", () => {
  state.detail = {
    data: {
      ...copy,
      messages: [
        copy.messages[0],
        {
          type: "tool",
          content: "",
          artifact: {
            service_notice: {
              kind: "blocked",
              service_id: "sample-mail",
              vendor: "Example Post",
              lines: [],
              admin: null,
            },
          },
        },
        copy.messages[1],
      ],
    },
  };
  const { container } = view();
  expect(container.querySelector("[data-service-notice]")).toBeNull();
  expect(container.textContent).not.toContain("Example Post");
  expect(container.textContent).toContain("Totals?");
});

const more = { name: "More for this shared conversation" };
for (const [id, name, author] of [
  ["alex", "you", "You"],
  ["lee", "Lee", "Lee"],
  ["former", "a former colleague", "a former colleague"],
] as const) {
  test(
    "reader identifies " + name + " and shows actions only for the publisher",
    () => {
      state.detail = { data: { ...copy, publisher_id: id, can_remove: false } };
      view();
      expect(
        screen.getByText("Shared by " + name + " on September 15, 2026"),
      ).toBeTruthy();
      expect(screen.getByRole("heading", { name: author })).toBeTruthy();
      expect(screen.getByRole("heading", { name: "HartMesh" })).toBeTruthy();
      expect(screen.queryByText(/^(User|Transcript)$/)).toBeNull();
      expect(
        screen.getAllByRole("button", { name: "Continue with HartMesh" }),
      ).toHaveLength(1);
      if (id !== "alex") {
        expect(screen.queryByRole("button", more)).toBeNull();
        return;
      }
      fireEvent.click(screen.getByRole("button", more));
      expect(
        screen
          .getByRole("link", { name: /Open your conversation/ })
          .getAttribute("href"),
      ).toBe("/workspace/chats/original");
      expect(screen.queryByText("Remove from Company shared…")).toBeNull();
    },
  );
}
test("administrator can remove another person's copy but cannot open their chat", () => {
  state.role = "admin";
  view();
  fireEvent.click(screen.getByRole("button", more));
  expect(screen.queryByText("Open your conversation")).toBeNull();
  expect(screen.getByText("Remove from Company shared…")).toBeTruthy();
});
for (const [reason, text] of [
  ["no_access", "Continuing with Brook needs access to Brook."],
  ["paused", "Brook is paused."],
  ["unavailable", "Brook is unavailable."],
]) {
  test("reader explains " + reason + " for a synth", () => {
    state.detail = {
      data: {
        ...copy,
        with: { id: "team", name: "Brook" },
        answerer: { kind: "assistant", reason },
      },
    };
    view();
    expect(screen.getByRole("heading", { name: "Brook" })).toBeTruthy();
    expect(screen.getByText(text + " HartMesh can answer here.")).toBeTruthy();
  });
}
test("missing copy has no retry", () => {
  state.detail = {
    isError: true,
    error: new SnapshotError(404, { code: "snapshot-unavailable" }),
  };
  view();
  expect(
    screen.getByText("This shared conversation cannot be found."),
  ).toBeTruthy();
  expect(screen.queryByText("Try again")).toBeNull();
});
test("temporary failure can retry without exposing diagnostics", () => {
  state.detail = {
    isError: true,
    error: new SnapshotError(503, "unexpected server information"),
  };
  const result = view();
  expect(screen.queryByText("unexpected server information")).toBeNull();
  fireEvent.click(screen.getByText("Try again"));
  expect(state.retry).toHaveBeenCalledTimes(1);
  state.detail = { data: copy };
  result.rerender(
    <QueryClientProvider client={new QueryClient()}>
      <I18nContext.Provider
        value={{
          t: createEnUS("HartMesh"),
          locale: "en-US",
          setLocale: rs.fn(),
        }}
      >
        <SnapshotReader id="copy" />
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
  expect(document.activeElement).toBe(
    screen.getByRole("heading", { name: copy.title }),
  );
});

test("the removal question starts with a capitalized fallback without changing the byline", () => {
  state.role = "admin";
  state.detail = { data: { ...copy, publisher_id: "former" } };
  view();
  expect(
    screen.getByText("Shared by a former colleague on September 15, 2026"),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", more));
  fireEvent.click(screen.getByText("Remove from Company shared…"));
  expect(
    screen.getByText(/^A former colleague shared it on September 15, 2026\./),
  ).toBeTruthy();
});

for (const [publisher, subject] of [
  [null, "A former colleague"],
  ["lower case", "lower case"],
] as const) {
  test("retired copy keeps the sentence subject " + subject, () => {
    state.detail = {
      data: { removed: true, published_at: copy.published_at, publisher },
    };
    view();
    expect(
      screen.getByText(
        subject +
          " shared it on September 15, 2026. It has since been removed from Company shared.",
      ),
    ).toBeTruthy();
  });
}
