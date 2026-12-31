import { afterEach, expect, test, rs } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { useState } from "react";

rs.mock("@/components/workspace/messages/markdown-content", () => ({
  MarkdownContent: ({ content }: { content: string }) => <div>{content}</div>,
}));
import {
  ConversationFilesContext,
  type ConversationFilesState,
} from "@/components/workspace/chats/conversation-files";
import { HumanInputCard } from "@/components/workspace/messages/human-input-card";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import type {
  HumanInputRequest,
  HumanInputResponse,
} from "@/core/messages/human-input";

afterEach(cleanup);
const binding = {
  id: "a".repeat(32),
  name: "Researcher",
  status: "active" as const,
  custody: "personal" as const,
  requester_id: "reader",
};
const request: HumanInputRequest = {
  version: 1,
  kind: "human_input_request",
  source: "sandbox_network",
  request_id: "request",
  title: "Server network title",
  question: "Server question",
  context: "Server context",
  input_mode: "single_choice",
  details: { host: "example.test", port: 443, ttl_seconds: 300 },
  options: [
    { id: "deny", value: "Deny network access", label: "Server deny" },
    {
      id: "allow_temporary",
      value: "Allow network access for 5 minutes",
      label: "Server temporary",
    },
  ],
};
function show({
  agent = binding as ConversationFilesState["agent"],
  body = request,
  answered = null as HumanInputResponse | null,
  refused = "",
  locale = "en-US" as "en-US" | "zh-CN",
  outcome = undefined as "expired" | "unapplied" | undefined,
} = {}) {
  const submit = rs.fn(() => true);
  render(
    <I18nContext.Provider
      value={{
        locale,
        t: locale === "en-US" ? enUS : zhCN,
        setLocale: () => undefined,
      }}
    >
      <ConversationFilesContext.Provider
        value={{
          locked: false,
          sentence: null,
          agent,
          providerLabel: "Example provider",
          refusedNetworkRequests: new Set(refused ? [refused] : []),
          networkOutcomes: new Map(outcome ? [["request", outcome]] : []),
        }}
      >
        <HumanInputCard
          request={body}
          answeredResponse={answered}
          onSubmit={submit}
        />
      </ConversationFilesContext.Provider>
    </I18nContext.Provider>,
  );
  return submit;
}
test("agent network cards name the agent and preserve exact option values", () => {
  const submit = show();
  expect(screen.getByText("Website access request")).toBeDefined();
  expect(
    screen.getByText(/Researcher tried to reach example.test/).textContent,
  ).toContain("Example provider");
  expect(screen.queryByText("Server context")).toBeNull();
  expect(
    screen.getByRole("button", { name: "Deny this request" }),
  ).toBeDefined();
  expect(screen.getByText(/other permissions/)).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Allow for 5 minutes" }));
  expect(submit).toHaveBeenCalledWith(
    expect.objectContaining({
      option_id: "allow_temporary",
      value: "Allow network access for 5 minutes",
      request_id: "request",
    }),
  );
});
test.each(["en-US", "zh-CN"] as const)(
  "website choices and receipts use the request's seconds and keep exact answers in %s",
  (locale) => {
    const zh = locale === "zh-CN";
    for (const agent of [null, binding]) {
      const body: HumanInputRequest = {
        ...request,
        details: { host: "api.example.test", port: 8443, ttl_seconds: 90 },
        options: [
          request.options![0]!,
          {
            id: "allow_temporary",
            label: "Allow for 90 seconds",
            value: "Allow network access for 90 seconds",
          },
          ...(!agent
            ? [
                {
                  id: "allow_sandbox",
                  label: "Allow for this sandbox",
                  value: "Allow network access for this sandbox",
                },
              ]
            : []),
        ],
      };
      const labels = [
        zh ? "拒绝此请求" : "Deny this request",
        zh ? "允许 90 秒" : "Allow for 90 seconds",
        zh ? "允许访问，直到此沙箱关闭" : "Allow until this sandbox closes",
      ];
      for (const [index, option] of body.options!.entries()) {
        const submit = show({ agent, body, locale });
        const card = screen.getByRole("region").textContent;
        expect(card).toContain("api.example.test:8443");
        expect(card).toContain(
          agent
            ? zh
              ? "所有对话和任务"
              : "conversations and tasks"
            : zh
              ? "此对话在沙箱中运行代码"
              : "This chat runs code in a sandbox.",
        );
        expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(
          labels.slice(0, body.options!.length),
        );
        fireEvent.click(screen.getByRole("button", { name: labels[index]! }));
        const answered: HumanInputResponse = {
          version: 1,
          kind: "human_input_response",
          source: "sandbox_network",
          request_id: "request",
          response_kind: "option",
          option_id: option.id,
          value: option.value,
        };
        expect(submit).toHaveBeenCalledWith(answered);
        cleanup();
        show({ agent, body, locale, answered });
        expect(screen.queryByRole("button")).toBeNull();
        expect(screen.getByRole("region").textContent).toContain(
          labels[index]!,
        );
        expect(screen.getByRole("region").textContent).toContain(
          "api.example.test:8443",
        );
        cleanup();
      }
    }
  },
);
test("unrelated choices retain the author's text", () => {
  show({
    agent: null,
    body: {
      ...request,
      source: "ask_clarification",
      options: [
        ...request.options!,
        {
          id: "allow_sandbox",
          value: "allow_sandbox",
          label: "Allow for this sandbox",
        },
      ],
    },
  });
  expect(screen.getByText("Server network title")).toBeDefined();
  expect(screen.getByText("Server context")).toBeDefined();
  expect(screen.getByText("Server question")).toBeDefined();
  expect(screen.getAllByRole("button")).toHaveLength(3);
  expect(
    screen.getByRole("button", { name: "Allow for this sandbox" }),
  ).toBeDefined();
});
test("a busy choice gets focus back and an expired choice leaves focus on the card", async () => {
  function Attempt() {
    const [pending, setPending] = useState(false);
    const [expired, setExpired] = useState(false);
    return (
      <I18nContext.Provider
        value={{ locale: "en-US", t: enUS, setLocale: () => undefined }}
      >
        <ConversationFilesContext.Provider
          value={{
            locked: false,
            sentence: null,
            agent: binding,
            networkOutcomes: new Map(expired ? [["request", "expired"]] : []),
          }}
        >
          <HumanInputCard
            request={request}
            showSubmitFailure
            pending={pending}
            onSubmit={async (response) => {
              setPending(true);
              await Promise.resolve();
              setExpired(
                response.response_kind === "option" &&
                  response.option_id === "deny",
              );
              setPending(false);
              return false;
            }}
          />
        </ConversationFilesContext.Provider>
      </I18nContext.Provider>
    );
  }
  render(<Attempt />);
  const allow = screen.getByRole("button", { name: "Allow for 5 minutes" });
  fireEvent.click(allow);
  await waitFor(() => expect(document.activeElement).toBe(allow));
  fireEvent.click(screen.getByRole("button", { name: "Deny this request" }));
  await waitFor(() => expect(screen.queryByRole("button")).toBeNull());
  expect(document.activeElement).toBe(screen.getByRole("region"));
});
test("an older card without host details also closes on proved expiry", () => {
  show({ body: { ...request, details: undefined }, outcome: "expired" });
  expect(screen.getByRole("alert").textContent).toContain(
    "website request expired",
  );
  expect(screen.queryByRole("button")).toBeNull();
});
test.each(["en-US", "zh-CN"] as const)(
  "a synth card without host details keeps its question and scopes denial in %s",
  (locale) => {
    const body = { ...request, details: undefined };
    const deny = locale === "en-US" ? "Deny this request" : "拒绝此请求";
    const permissions = locale === "en-US" ? /other permissions/i : /其他权限/;
    const submit = show({ body, locale });
    expect(screen.getByText("Server question")).toBeDefined();
    expect(screen.getByText(permissions)).toBeDefined();
    expect(
      screen.getByRole("button", { name: "Server temporary" }),
    ).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: deny }));
    expect(submit).toHaveBeenCalledWith(
      expect.objectContaining({
        option_id: "deny",
        value: "Deny network access",
      }),
    );
    cleanup();
    for (const option of body.options!) {
      show({
        body,
        locale,
        answered: {
          version: 1,
          kind: "human_input_response",
          source: "sandbox_network",
          request_id: body.request_id,
          response_kind: "option",
          option_id: option.id,
          value: option.value,
        },
      });
      expect(screen.getByText("Server question")).toBeDefined();
      expect(screen.queryByRole("button")).toBeNull();
      expect(screen.getByRole("region").textContent).not.toContain(
        option.value,
      );
      if (option.id === "deny")
        expect(screen.getByText(permissions).textContent).toContain(deny);
      else
        expect(screen.getByRole("region").textContent).toContain(
          locale === "en-US" ? "Allow" : "允许",
        );
      cleanup();
    }
    show({ body, locale, agent: null });
    expect(screen.getByRole("button", { name: "Server deny" })).toBeDefined();
    expect(screen.queryByText(permissions)).toBeNull();
  },
);
test.each(["allow_temporary", "deny"])(
  "answered agent network card describes %s without printing its wire value",
  (value) => {
    show({
      answered: {
        version: 1,
        kind: "human_input_response",
        source: "sandbox_network",
        request_id: "request",
        response_kind: "option",
        option_id: value,
        value: request.options!.find((option) => option.id === value)!.value,
      },
    });
    expect(
      screen.getByText(
        value === "deny"
          ? /Deny this request.*example.test/
          : /Allow for 5 minutes.*example.test/,
      ),
    ).toBeDefined();
    expect(screen.queryByText(`You answered: ${value}`)).toBeNull();
  },
);
test("an owner-only refusal is associated with its network card even after its answer was recorded", () => {
  show({
    refused: "request",
    answered: {
      version: 1,
      kind: "human_input_response",
      source: "sandbox_network",
      request_id: "request",
      response_kind: "option",
      option_id: "allow_temporary",
      value: "allow_temporary",
    },
  });
  expect(
    screen.getByText("Only Researcher's owner can allow a site."),
  ).toBeDefined();
  expect(screen.queryByText(/example.test is allowed/)).toBeNull();
});
test("a matching network refusal is visible before the answered message returns", () => {
  show({ refused: "request" });
  expect(screen.getByRole("alert").textContent).toBe(
    "Only Researcher's owner can allow a site.",
  );
});
test.each(["en-US", "zh-CN"] as const)(
  "closed website choices in %s",
  (locale) => {
    const submit = show({ locale });
    fireEvent.click(
      screen.getByRole("button", {
        name: locale === "en-US" ? "Deny this request" : "拒绝此请求",
      }),
    );
    expect(submit).toHaveBeenCalledWith(
      expect.objectContaining({
        option_id: "deny",
        value: "Deny network access",
      }),
    );
    cleanup();
    show({ locale, outcome: "expired" });
    expect(screen.getByRole("alert").textContent).toContain(
      locale === "en-US" ? "website request expired" : "网站请求已过期",
    );
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByText(/Answered|已回答/)).toBeNull();
    cleanup();
    show({
      locale,
      outcome: "unapplied",
      answered: {
        version: 1,
        kind: "human_input_response",
        source: "sandbox_network",
        request_id: "request",
        response_kind: "option",
        option_id: "allow_temporary",
        value: "allow_temporary",
      },
    });
    expect(screen.getByRole("alert").textContent).toContain(
      locale === "en-US" ? "new request" : "新请求",
    );
    expect(screen.queryByRole("button")).toBeNull();
  },
);
