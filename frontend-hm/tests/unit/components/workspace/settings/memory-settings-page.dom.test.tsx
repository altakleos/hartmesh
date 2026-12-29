import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import {
  focusManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/threads/hooks", () => ({
  useThreadMetadata: () => ({ data: null }),
}));

import { MemorySettingsPage } from "@/components/workspace/settings/memory-settings-page";
import { fetch } from "@/core/api/fetcher";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import type { MemoryItem } from "@/core/memory/types";

import {
  inventedItems,
  memoryStandIn,
} from "../../../../fixtures/memory-stand-in";

const SUMMARY = [
  "Reviews support handovers every week.",
  "Is preparing the next rota.",
  "Proposed a weekly checklist.",
];

let server: ReturnType<typeof memoryStandIn>;
/** `METHOD path?query` of every request. */
let requests: string[];
let refuse: number[];

function serve(
  items: MemoryItem[],
  options: Parameters<typeof memoryStandIn>[1] = {},
) {
  server = memoryStandIn(items, options);
  rs.mocked(fetch).mockImplementation(async (input, init) => {
    const url = new URL(input as string, "http://page.test");
    const method = init?.method ?? "GET";
    const path = url.pathname.replace(/^\/api\/memory\/?/, "");
    requests.push(`${method} ${path}${url.search}`);
    const status = refuse.shift();
    if (status) return Response.json({ detail: "private detail" }, { status });
    const answer = server.handle(
      method,
      path,
      url.searchParams,
      init?.body ? (JSON.parse(init.body as string) as never) : null,
    );
    return Response.json(answer.json, { status: answer.status });
  });
}

const fixture = (count = 5) =>
  inventedItems(count).map((item, index) =>
    index === 0
      ? item
      : {
          ...item,
          source: "a1234567-0000-4000-8000-0123456789ab",
          origin: { kind: "person" as const, at: item.createdAt! },
        },
  );

let query: QueryClient;
function mount(chinese = false) {
  query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const value = {
    locale: chinese ? "zh-CN" : "en-US",
    setLocale: rs.fn(),
    t: chinese ? zhCN : enUS,
  } as never;
  return render(
    <QueryClientProvider client={query}>
      <I18nContext.Provider value={value}>
        <MemorySettingsPage />
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
}
const rows = () => within(screen.getByRole("list")).getAllByRole("button");
const type = (value: string) =>
  fireEvent.change(
    screen.getByRole("searchbox", { name: "Search what is remembered" }),
    { target: { value } },
  );

beforeEach(() => {
  requests = [];
  refuse = [];
});

afterEach(() => {
  cleanup();
  query?.clear();
  rs.mocked(fetch).mockReset();
});

it("shows filled summaries in order and facts in plain rows", async () => {
  serve(fixture(), { summary: SUMMARY });
  mount();
  const heading = await screen.findByRole("heading", { name: "In short" });
  expect(
    Array.from(
      heading.nextElementSibling!.querySelectorAll("p"),
      (node) => node.textContent,
    ),
  ).toEqual(SUMMARY);
  expect(rows()).toHaveLength(5);
  expect(rows()[0]?.textContent).toContain("Added by you · ");
  expect(rows()[1]?.textContent).toContain("From a conversation · ");
  expect(
    screen.queryByText(
      /Category|Confidence|Raw JSON|Export memory|Import memory|Summaries/,
    ),
  ).toBeNull();
  screen.getByRole("button", { name: "Add a fact" });
  screen.getByRole("button", { name: "Forget everything" });
  screen.getByText(
    "Removes the summary and every fact. This cannot be undone.",
  );
  expect(requests).toEqual(["GET items?limit=100"]);
});

it("without a summary shows none and names none when forgetting", async () => {
  serve(fixture(2));
  mount();
  await screen.findByText("Handover note 0");
  expect(screen.queryByRole("heading", { name: "In short" })).toBeNull();
  screen.getByText("Removes every fact. This cannot be undone.");
  fireEvent.click(screen.getByRole("button", { name: "Forget everything" }));
  within(screen.getByRole("alertdialog")).getByText(/^This removes 2 facts\./);
});

it("offers only Add a fact when nothing is remembered", async () => {
  serve([]);
  mount();
  await screen.findByText(
    "Nothing yet. HartMesh adds to this as you use it. You can also add something yourself.",
  );
  expect(
    screen.getAllByRole("button").map((button) => button.textContent),
  ).toEqual(["Add a fact"]);
  expect(screen.queryByRole("heading")).toBeNull();
});

it.each([9, 10])(
  "only searches facts from ten facts, with %i",
  async (count) => {
    serve(fixture(count), { summary: SUMMARY });
    mount();
    await screen.findByText("Handover note 0");
    const search = screen.queryByRole("searchbox", {
      name: "Search what is remembered",
    });
    if (count === 9) {
      expect(search).toBeNull();
      return;
    }
    type("note 5");
    await waitFor(() => expect(rows()).toHaveLength(1));
    screen.getByText("Handover note 5");
    type("context");
    await screen.findAllByText("Nothing matches.");
    screen.getByText("Reviews support handovers every week.");
  },
);

it("asks once when typing stops, and tells the number that matches", async () => {
  serve(fixture(20));
  mount();
  await screen.findByText("Handover note 0");
  for (const value of ["n", "no", "note 1"]) type(value);
  expect(rows()).toHaveLength(20);
  await waitFor(() => expect(rows()).toHaveLength(11));
  expect(requests).toEqual([
    "GET items?limit=100",
    "GET items?limit=100&search=note+1",
  ]);
  expect(
    screen.getAllByRole("status").map((node) => node.textContent),
  ).toContain("11 matches");
});

it("shows 100 and then the next, with the number of all of them", async () => {
  serve(fixture(230));
  mount();
  await screen.findByText("Handover note 0");
  expect(rows()).toHaveLength(100);
  const more = screen.getByRole("button", { name: "Show more" });
  fireEvent.click(more);
  fireEvent.click(more);
  await waitFor(() => expect(rows()).toHaveLength(200));
  expect(requests).toEqual([
    "GET items?limit=100",
    "GET items?limit=100&before=null%2Ffact-99",
  ]);
  screen.getByText("Showing 200 of 230");
  more.focus();
  fireEvent.click(more);
  await waitFor(() => expect(rows()).toHaveLength(230));
  expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  expect(document.activeElement).toBe(rows()[200]);
  fireEvent.click(screen.getByRole("button", { name: "Forget everything" }));
  within(screen.getByRole("alertdialog")).getByText(/This removes 230 facts/);
});

it("keeps the draft after the save fails and retries the same change once", async () => {
  serve(fixture());
  mount();
  fireEvent.click(
    await screen.findByRole("button", { name: /Handover note 0/ }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Change" }));
  const field = screen.getByRole<HTMLTextAreaElement>("textbox", {
    name: "What HartMesh should remember",
  });
  fireEvent.change(field, {
    target: { value: "Use the updated checklist." },
  });
  refuse = [500];
  fireEvent.submit(field.closest("form")!);
  await screen.findByText(/It is not confirmed that the change was saved/);
  expect(field.value).toBe("Use the updated checklist.");
  expect(screen.queryByText("private detail")).toBeNull();
  screen.getByRole("button", { name: "Try again" });
  fireEvent.submit(field.closest("form")!);
  await screen.findByText("Saved.");
  expect(requests.filter((request) => request.startsWith("PATCH"))).toEqual(
    Array.from({ length: 2 }, () => "PATCH facts/fact-0?answer=item"),
  );
  screen.getByText("Use the updated checklist.");
});

it("says that a full memory takes nothing more, and keeps the text", async () => {
  serve(fixture(2), { limit: 2, byHandOnly: true });
  mount();
  const sentence =
    "This memory is full, and nothing new is remembered. Remove facts you no longer need.";
  await screen.findByText(sentence);
  fireEvent.click(screen.getByRole("button", { name: "Add a fact" }));
  const field = screen.getByRole<HTMLTextAreaElement>("textbox", {
    name: "What HartMesh should remember",
  });
  fireEvent.change(field, { target: { value: "One more" } });
  fireEvent.submit(field.closest("form")!);
  expect((await screen.findByRole("alert")).textContent).toBe(sentence);
  expect(field.value).toBe("One more");
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
});

it("names the agent of a full memory, and of each entry that has one", async () => {
  const [own, theirs] = fixture(2);
  serve([own!, { ...theirs!, agent_name: "offers" }], { limit: 1 });
  mount();
  await screen.findByText("offers");
  expect(
    screen.getAllByText(/^This memory is full\. To make room/),
  ).toHaveLength(2);
  expect(rows()[1]!.textContent).toMatch(/From a conversation · .* · offers$/);
  fireEvent.click(rows()[1]!);
  expect(screen.getByRole("dialog").textContent).toContain("· offers.");
});

it("shows the old texts after the origin, the latest change first", async () => {
  const [item] = fixture(1);
  serve([
    {
      ...item!,
      content: "Pays after 30 days",
      origin: { kind: "import", at: "2026-05-12T10:00:00Z" },
      earlier: [
        { content: "Pays after 60 days", until: "2026-03-02T10:00:00Z" },
        { content: "Pays after 45 days", until: "2026-05-12T10:00:00Z" },
      ],
    },
  ]);
  mount();
  await screen.findByText("Pays after 30 days");
  expect(rows()[0]!.textContent).toContain("Imported by you · May 12");
  fireEvent.click(rows()[0]!);
  const sheet = screen.getByRole("dialog");
  const origin = within(sheet).getByText("Imported by you · May 12");
  const olds = within(sheet).getAllByRole("listitem");
  expect(olds.map((node) => node.textContent)).toEqual([
    "Before May 12: Pays after 45 days",
    "Before Mar 2: Pays after 60 days",
  ]);
  expect(
    origin.compareDocumentPosition(olds[0]!) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

it("says the sentences in Chinese", async () => {
  serve(fixture(101), { limit: 100 });
  mount(true);
  await screen.findByText(
    "此记忆已满。为了记住新的内容，最久未使用的内容会被移除。删除不再需要的内容，可以保留其他内容。",
  );
  screen.getByRole("button", { name: "显示更多" });
});

it.each([
  [
    false,
    "Delete",
    "It is removed at once and cannot be brought back. Your conversations keep what was said in them.",
  ],
  [true, "删除", "它会立即删除，无法恢复。你的对话中说过的内容会保留。"],
] as const)(
  "deleting one fact names what chats still hold (chinese: %s)",
  async (chinese, button, sentence) => {
    serve(fixture(3));
    mount(chinese);
    fireEvent.click(await screen.findByRole("button", { name: /note 1/ }));
    fireEvent.click(screen.getByRole("button", { name: button }));
    within(screen.getByRole("alertdialog")).getByText(sentence);
  },
);

it("moves focus to the next entry after a removal and keeps the number", async () => {
  serve(fixture(3));
  mount();
  fireEvent.click(await screen.findByRole("button", { name: /note 1/ }));
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  fireEvent.click(screen.getByRole("button", { name: "Delete fact" }));
  await screen.findByText("Deleted.");
  await waitFor(() => expect(document.activeElement).toBe(rows()[1]));
  expect(rows()[1]!.textContent).toContain("Handover note 2");
  await waitFor(() =>
    expect(requests.slice(1)).toEqual([
      "DELETE facts/fact-1?answer=item",
      "GET items?limit=1",
    ]),
  );
});

it("puts an added entry on top and stores it as a preference", async () => {
  serve(fixture(12));
  mount();
  await screen.findByText("Handover note 0");
  type("note 7");
  await waitFor(() => expect(rows()).toHaveLength(1));
  fireEvent.click(screen.getByRole("button", { name: "Add a fact" }));
  const field = screen.getByRole("textbox", {
    name: "What HartMesh should remember",
  });
  fireEvent.change(field, { target: { value: "Prefers mornings." } });
  fireEvent.submit(field.closest("form")!);
  await waitFor(() => expect(rows()).toHaveLength(13));
  expect(rows()[0]!.textContent).toContain("Prefers mornings.");
  expect(server.items()[0]!.category).toBe("preference");
});

it("offers another read without printing the server error", async () => {
  serve(fixture());
  refuse = [503];
  mount();
  await screen.findByText("Memory could not be loaded.");
  expect(screen.queryByText("private detail")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await screen.findByText("Handover note 0");
  expect(requests).toHaveLength(2);
});

const removedElsewhere = async (action: "Change" | "Delete") => {
  serve(fixture(3));
  mount();
  fireEvent.click(await screen.findByRole("button", { name: /note 1/ }));
  fireEvent.click(screen.getByRole("button", { name: action }));
  server.handle("DELETE", "facts/fact-1", new URLSearchParams(), null);
};

it("says that a fact is gone when a removal finds it gone, and reads the list again", async () => {
  await removedElsewhere("Delete");
  fireEvent.click(screen.getByRole("button", { name: "Delete fact" }));
  await screen.findByText("This fact is no longer there.");
  await waitFor(() => expect(rows()).toHaveLength(2));
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByRole("alertdialog")).toBeNull();
});

it("keeps the typed text when a change finds the fact gone, and says so", async () => {
  await removedElsewhere("Change");
  const field = screen.getByRole<HTMLTextAreaElement>("textbox", {
    name: "What HartMesh should remember",
  });
  fireEvent.change(field, { target: { value: "Typed with some care." } });
  fireEvent.submit(field.closest("form")!);
  const sheet = screen.getByRole("dialog");
  await within(sheet).findByText("This fact is no longer there.");
  expect(field.value).toBe("Typed with some care.");
  await waitFor(() =>
    expect(
      requests.filter((request) => request === "GET items?limit=100"),
    ).toHaveLength(2),
  );
});

it("reads the first page again when the window gets the focus back", async () => {
  serve(fixture(3));
  mount();
  await screen.findByText("Handover note 1");
  server.handle("DELETE", "facts/fact-1", new URLSearchParams(), null);
  act(() => {
    focusManager.setFocused(false);
    focusManager.setFocused(true);
  });
  await waitFor(() => expect(rows()).toHaveLength(2));
  focusManager.setFocused(undefined);
});

it("offers no further page under a search that failed", async () => {
  serve(fixture(101));
  mount();
  await screen.findByRole("button", { name: "Show more" });
  refuse = [503];
  type("note 7");
  await screen.findByRole("button", { name: "Try again" });
  expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
});

it("tells the same number of matches again after another search", async () => {
  serve(fixture(20));
  mount();
  await screen.findByText("Handover note 1");
  type("note 7");
  const first = await screen.findByText("1 match");
  type("note 8");
  await waitFor(() => expect(screen.getByText("1 match")).not.toBe(first));
});
