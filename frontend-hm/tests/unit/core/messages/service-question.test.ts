import type { Message } from "@langchain/langgraph-sdk";
import { describe, expect, it } from "@rstest/core";

import {
  buildHumanInputResponseText,
  hasOpenHumanInputRequest,
} from "@/core/messages/human-input";
import {
  arrangeChoices,
  readServiceQuestionCard,
  serviceQuestionAnswer,
  type ServiceChoice,
} from "@/core/messages/service-question";
import { getMessageGroups } from "@/core/messages/utils";

const card = {
  source: "service_question",
  version: 1,
  kind: "human_input_request",
  request_id: "q1",
  tool_call_id: "call",
  service_id: "sample-mail",
  vendor: "Sample Suite",
  scope: "personal",
  requester_id: "ana",
  round: 1,
};
const asked = {
  type: "tool",
  id: "service-question:q1",
  name: "sample-mail_send_message",
  tool_call_id: "call",
  content: "For the model only.",
  artifact: { human_input: card },
} as unknown as Message;
const call = {
  type: "ai",
  id: "step",
  content: "",
  tool_calls: [{ id: "call", name: "sample-mail_send_message", args: {} }],
} as Message;
const later = { type: "human", id: "later", content: "Never mind." } as Message;

const choice = (value: string, kind: ServiceChoice["kind"]): ServiceChoice => ({
  value,
  label: `Label ${value}`,
  kind,
});

describe("reading a service question card", () => {
  it("reads the ids the tool message carries", () => {
    expect(readServiceQuestionCard(asked)).toEqual({
      request_id: "q1",
      vendor: "Sample Suite",
      service_id: "sample-mail",
      scope: "personal",
    });
  });

  it("reads nothing from another source or a malformed card", () => {
    const other = (patch: object) =>
      ({
        ...asked,
        artifact: { human_input: { ...card, ...patch } },
      }) as unknown as Message;
    expect(readServiceQuestionCard(other({ source: "sandbox_network" }))).toBe(
      null,
    );
    expect(readServiceQuestionCard(other({ request_id: "" }))).toBe(null);
    expect(readServiceQuestionCard(other({ vendor: 3 }))).toBe(null);
    expect(readServiceQuestionCard({ ...asked, type: "ai" } as Message)).toBe(
      null,
    );
  });

  it("is not an open clarification, so the composer stays usable", () => {
    expect(hasOpenHumanInputRequest([call, asked])).toBe(false);
  });
});

describe("grouping a service question", () => {
  it("keeps the step and opens its own card", () => {
    const groups = getMessageGroups([call, asked]);
    expect(groups.map((group) => group.type)).toEqual([
      "assistant:processing",
      "assistant:service-question",
    ]);
    expect(groups[0]?.messages).toContain(asked);
    expect(groups[1]?.messages).toEqual([asked]);
  });

  it("keeps the card when the person writes on", () => {
    const groups = getMessageGroups([call, asked, later]);
    expect(groups.map((group) => group.type)).toEqual([
      "assistant:processing",
      "assistant:service-question",
      "human",
    ]);
    expect(groups[1]?.messages).toEqual([asked]);
  });

  it("leaves out an answer that could not be sent", () => {
    const retry = {
      type: "ai",
      id: "retry-step",
      content: "",
      tool_calls: [{ id: "retry", name: "sample-mail_send_message", args: {} }],
    } as Message;
    const unsent = {
      type: "tool",
      id: "unsent",
      name: "sample-mail_send_message",
      tool_call_id: "retry",
      content: "The answer was not sent.",
      artifact: { service_question_attempt: { request_id: "q1" } },
    } as unknown as Message;
    const groups = getMessageGroups([call, asked, retry, unsent]);
    expect(groups.map((group) => group.type)).toEqual([
      "assistant:processing",
      "assistant:service-question",
    ]);
    expect(groups.flatMap((group) => group.messages)).not.toContain(unsent);
    expect(groups.flatMap((group) => group.messages)).not.toContain(retry);
  });

  it("does not take a later tool result into the card", () => {
    const next = {
      type: "tool",
      id: "next",
      tool_call_id: "other",
      content: "x",
    } as Message;
    const groups = getMessageGroups([call, asked, next]);
    expect(groups[1]?.messages).toEqual([asked]);
  });
});

describe("arranging the choices", () => {
  it("promotes one allow and one decline", () => {
    const once = choice("ALLOW_THIS_TIME", "once");
    const always = choice("ALWAYS_ALLOW_ACTION", "always");
    const deny = choice("DENY_REQUEST", "decline");
    const other = choice("LATER", "other");
    expect(arrangeChoices([deny, once, always, other])).toEqual({
      front: [once, deny],
      more: [always, other],
    });
  });

  it("counts an always choice as allowing when it comes first", () => {
    const always = choice("ALWAYS_ALLOW_ACTION", "always");
    const once = choice("ALLOW", "once");
    const deny = choice("DENY_REQUEST", "decline");
    expect(arrangeChoices([always, once, deny])).toEqual({
      front: [always, deny],
      more: [once],
    });
  });

  it("leaves unrelated choices in order and visible", () => {
    const a = choice("RED", "other");
    const b = choice("BLUE", "other");
    const c = choice("GREEN", "other");
    expect(arrangeChoices([a, b, c])).toEqual({ front: [a, b, c], more: [] });
  });

  it("keeps the front without a declining choice", () => {
    const once = choice("ALLOW", "once");
    const other = choice("LATER", "other");
    expect(arrangeChoices([other, once])).toEqual({
      front: [once],
      more: [other],
    });
  });
});

describe("answering", () => {
  it("sends the value the person pressed, the declining one included", () => {
    const parsed = readServiceQuestionCard(asked)!;
    const { request, response } = serviceQuestionAnswer(
      parsed,
      choice("DENY_REQUEST", "decline"),
    );
    expect(response).toEqual({
      source: "service_question",
      version: 1,
      kind: "human_input_response",
      request_id: "q1",
      response_kind: "option",
      option_id: "DENY_REQUEST",
      value: "DENY_REQUEST",
    });
    expect(request.source).toBe("service_question");
    expect(request.request_id).toBe("q1");
  });

  it("writes neither the value nor the label into the message text", () => {
    const parsed = readServiceQuestionCard(asked)!;
    const pressed = choice("ALLOW_SECRET_VALUE", "once");
    const { request, response } = serviceQuestionAnswer(parsed, pressed);
    const text = buildHumanInputResponseText(request, response);
    expect(text).not.toContain("ALLOW_SECRET_VALUE");
    expect(text).not.toContain(pressed.label);
    expect(text.length).toBeGreaterThan(0);
  });
});
