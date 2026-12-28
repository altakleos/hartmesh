import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";

rs.mock("@/core/memory/api", () => ({
  loadMemory: rs.fn(),
  clearMemory: rs.fn(),
  createMemoryFact: rs.fn(),
  deleteMemoryFact: rs.fn(),
  updateMemoryFact: rs.fn(),
}));
rs.mock("@/core/threads/hooks", () => ({
  useThreadMetadata: () => ({ data: null }),
}));

import { MemorySettingsPage } from "@/components/workspace/settings/memory-settings-page";
import { I18nProvider } from "@/core/i18n/context";
import { loadMemory, updateMemoryFact } from "@/core/memory/api";
import type { UserMemory } from "@/core/memory/types";

const blank = { summary: "", updatedAt: "" };
const summary = (text: string) => ({ ...blank, summary: text });
const fixture = (count = 5): UserMemory => ({
  version: "1",
  lastUpdated: "2026-12-10",
  user: {
    workContext: summary("Reviews support handovers every week."),
    personalContext: blank,
    topOfMind: summary("Is preparing the next rota."),
  },
  history: {
    recentMonths: summary("Proposed a weekly checklist."),
    earlierContext: blank,
    longTermBackground: blank,
  },
  facts: Array.from({ length: count }, (_, index) => ({
    id: `fact-${index}`,
    content: `Handover note ${index}`,
    category: "context",
    confidence: 0.8,
    createdAt: "2026-12-03T16:00:00Z",
    source: index === 0 ? "manual" : "a1234567-0000-4000-8000-0123456789ab",
  })),
});

let query: QueryClient;
function mount() {
  query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={query}>
      <I18nProvider initialLocale="en-US">
        <MemorySettingsPage />
      </I18nProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  rs.mocked(loadMemory).mockReset();
  rs.mocked(updateMemoryFact).mockReset();
});

afterEach(() => {
  cleanup();
  query?.clear();
});

it("shows filled summaries in order and facts in plain rows", async () => {
  rs.mocked(loadMemory).mockResolvedValue(fixture());
  mount();
  const heading = await screen.findByRole("heading", { name: "In short" });
  expect(
    Array.from(
      heading.nextElementSibling!.querySelectorAll("p"),
      (node) => node.textContent,
    ),
  ).toEqual([
    "Reviews support handovers every week.",
    "Is preparing the next rota.",
    "Proposed a weekly checklist.",
  ]);
  const rows = within(screen.getByRole("list")).getAllByRole("button");
  expect(rows).toHaveLength(5);
  expect(rows[0]?.textContent).toContain("Added by you · ");
  expect(rows[1]?.textContent).toContain("From a conversation · ");
  expect(
    screen.queryByText(
      /Category|Confidence|Raw JSON|Export memory|Import memory|Summaries/,
    ),
  ).toBeNull();
  screen.getByRole("button", { name: "Add a fact" });
  screen.getByRole("button", { name: "Forget everything" });
});

it("offers only Add a fact when nothing is remembered", async () => {
  const empty = fixture(0);
  empty.user = { workContext: blank, personalContext: blank, topOfMind: blank };
  empty.history = {
    recentMonths: blank,
    earlierContext: blank,
    longTermBackground: blank,
  };
  rs.mocked(loadMemory).mockResolvedValue(empty);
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
  "only filters facts from ten facts, with %i",
  async (count) => {
    rs.mocked(loadMemory).mockResolvedValue(fixture(count));
    mount();
    await screen.findByText("Handover note 0");
    const search = screen.queryByRole("searchbox", {
      name: "Search what is remembered",
    });
    if (count === 9) {
      expect(search).toBeNull();
      return;
    }
    expect(search).not.toBeNull();
    fireEvent.change(search!, { target: { value: "note 5" } });
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    screen.getByText("Handover note 5");
    fireEvent.change(search!, { target: { value: "context" } });
    screen.getByText("Nothing matches.");
    screen.getByText("Reviews support handovers every week.");
  },
);

it("keeps the draft after the save fails and retries the same change once", async () => {
  const data = fixture();
  rs.mocked(loadMemory).mockResolvedValue(data);
  const edited = fixture();
  edited.facts[0]!.content = "Use the updated checklist.";
  rs.mocked(updateMemoryFact)
    .mockRejectedValueOnce(new Error("private diagnostic"))
    .mockResolvedValueOnce(edited);
  mount();
  fireEvent.click(
    await screen.findByRole("button", { name: /Handover note 0/ }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Change" }));
  const field = screen.getByRole<HTMLTextAreaElement>("textbox", {
    name: "What HartMesh should remember",
  });
  fireEvent.change(field, { target: { value: edited.facts[0]!.content } });
  fireEvent.submit(field.closest("form")!);
  await screen.findByText(/It is not confirmed that the change was saved/);
  expect(field.value).toBe(edited.facts[0]!.content);
  expect(screen.queryByText("private diagnostic")).toBeNull();
  screen.getByRole("button", { name: "Try again" });
  fireEvent.submit(field.closest("form")!);
  await screen.findByText("Saved.");
  expect(rs.mocked(updateMemoryFact).mock.calls).toEqual(
    Array.from({ length: 2 }, () => [
      "fact-0",
      {
        content: "Use the updated checklist.",
        category: "context",
        confidence: 0.8,
      },
    ]),
  );
});

it("offers another read without printing the server error", async () => {
  rs.mocked(loadMemory)
    .mockRejectedValueOnce(
      Object.assign(new Error("private detail"), { status: 503 }),
    )
    .mockResolvedValueOnce(fixture());
  mount();
  await screen.findByText("Memory could not be loaded.");
  expect(screen.queryByText("private detail")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await screen.findByText("Handover note 0");
  expect(loadMemory).toHaveBeenCalledTimes(2);
});
