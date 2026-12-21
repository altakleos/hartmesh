import type { Message } from "@langchain/langgraph-sdk";
import { afterEach, describe, expect, it, rs } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { createElement } from "react";

import { MessageGroup } from "@/components/workspace/messages/message-group";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

rs.mock("@/components/workspace/artifacts", () => ({
  useArtifacts: () => ({
    artifacts: [],
    setArtifacts: () => undefined,
    selectedArtifact: null,
    autoSelect: false,
    select: () => undefined,
    deselect: () => undefined,
    open: false,
    autoOpen: false,
    setOpen: () => undefined,
  }),
}));

afterEach(() => {
  cleanup();
  rs.restoreAllMocks();
});

describe("MessageGroup web search reconciliation", () => {
  it("keeps duplicate URL summaries attached to their own rows after rerender", () => {
    const consoleError = rs
      .spyOn(console, "error")
      .mockImplementation(() => undefined);
    const initialResults = [
      {
        title: "First source",
        url: "https://example.com/shared",
        snippet: "FIRST_BEFORE",
      },
      {
        title: "Second source",
        url: "https://example.com/shared",
        snippet: "SECOND_BEFORE",
      },
    ];
    const view = render(searchGroup(initialResults));

    expect(
      within(screen.getByRole("list")).getAllByRole("listitem"),
    ).toHaveLength(2);
    view.rerender(
      searchGroup([
        { ...initialResults[0], snippet: "FIRST_AFTER" },
        { ...initialResults[1], snippet: "SECOND_AFTER" },
      ]),
    );

    const rows = within(screen.getByRole("list")).getAllByRole("listitem");
    expect(within(rows[0]!).getByText("First source")).toBeTruthy();
    expect(within(rows[0]!).getByText("FIRST_AFTER")).toBeTruthy();
    expect(within(rows[0]!).queryByText("SECOND_AFTER")).toBeNull();
    expect(within(rows[1]!).getByText("Second source")).toBeTruthy();
    expect(within(rows[1]!).getByText("SECOND_AFTER")).toBeTruthy();
    expect(within(rows[1]!).queryByText("FIRST_AFTER")).toBeNull();
    expect(screen.queryByText("FIRST_BEFORE")).toBeNull();
    expect(screen.queryByText("SECOND_BEFORE")).toBeNull();
    expect(
      consoleError.mock.calls.filter(
        ([message]) =>
          typeof message === "string" &&
          (message.includes("unique") || message.includes("same key")) &&
          message.includes("key"),
      ),
    ).toEqual([]);
  });

  it("uses the source URL as the link label for a blank title", () => {
    const url = "https://example.com/titleless";
    render(searchGroup([{ title: " \n ", url }]));

    const link = screen.getByRole("link", { name: url });
    expect(link.textContent).toBe(url);
    expect(link.getAttribute("href")).toBe(url);
  });
});
function searchGroup(results: unknown[]) {
  const messages: Message[] = [
    {
      id: "ai-search",
      type: "ai",
      content: "",
      tool_calls: [
        {
          id: "search-call",
          name: "web_search",
          args: { query: "renewable energy" },
        },
      ],
    } as Message,
    {
      id: "search-result",
      type: "tool",
      name: "web_search",
      tool_call_id: "search-call",
      content: JSON.stringify(results),
    } as Message,
  ];
  return createElement(
    I18nContext.Provider,
    {
      value: {
        locale: "en-US",
        setLocale: () => undefined,
        t: enUS,
      },
    },
    createElement(MessageGroup, { messages }),
  );
}

for (const [locale, t, prefix] of [
  ["en-US", enUS, "Did not finish: "],
  ["zh-CN", zhCN, "未完成："],
] as const) {
  it(`labels unsuccessful searches in ${locale}`, () => {
    const messages: Message[] = [
      {
        id: "find",
        type: "ai",
        content: "",
        tool_calls: [
          {
            id: "lookup",
            name: "web_search",
            args: { query: "shipping times", description: "Check delivery" },
          },
        ],
      },
      {
        id: "result",
        type: "tool",
        name: "web_search",
        tool_call_id: "lookup",
        content: "Search unavailable",
        status: "error",
        additional_kwargs: { deerflow_tool_meta: { status: "error" } },
      },
    ];
    render(
      createElement(
        I18nContext.Provider,
        { value: { locale, setLocale: () => undefined, t } },
        createElement(MessageGroup, { messages, replySteps: true }),
      ),
    );
    expect(
      screen.getByText(prefix + "Check delivery").closest("summary"),
    ).toBeTruthy();
  });
}

it("marks only steps whose tool reported an error", () => {
  const messages: Message[] = [
    {
      id: "steps",
      type: "ai",
      content: "",
      tool_calls: [
        {
          id: "validate",
          name: "bash",
          args: {
            command: "python3 validate.py",
            description: "Check the delivery schedule",
          },
        },
        {
          id: "summarize",
          name: "bash",
          args: {
            command: "python3 summarize.py",
            description: "Count the completed deliveries",
          },
        },
      ],
    },
    {
      id: "invalid",
      type: "tool",
      name: "bash",
      tool_call_id: "validate",
      content: "The dates could not be parsed",
      additional_kwargs: { deerflow_tool_meta: { status: "error" } },
    },
    {
      id: "ok",
      type: "tool",
      name: "bash",
      tool_call_id: "summarize",
      content: "Checked",
    },
  ];
  render(
    createElement(
      I18nContext.Provider,
      {
        value: { locale: "en-US", setLocale: () => undefined, t: enUS },
      },
      createElement(MessageGroup, { messages, replySteps: true }),
    ),
  );
  fireEvent.click(
    screen.getByRole("button", { name: "2 steps · Show the steps" }),
  );
  const failed = screen
    .getByText("Did not finish: Check the delivery schedule")
    .closest("summary");
  const completed = screen
    .getByText("Count the completed deliveries", { selector: "summary" })
    .closest("summary");
  expect(failed?.querySelector("svg")?.getAttribute("aria-hidden")).toBe(
    "true",
  );
  expect(completed?.querySelector("svg")).toBeNull();
  expect(completed?.textContent).not.toContain("Did not finish");
});
