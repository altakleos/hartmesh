import type { Message } from "@langchain/langgraph-sdk";
import { expect, test } from "@rstest/core";

import { accumulateUsage } from "@/core/messages/usage";
import {
  getAssistantTurnUsageMessages,
  getMessageGroups,
} from "@/core/messages/utils";

test("accumulates each AI message usage only once by message id", () => {
  const aiMessage = {
    id: "ai-1",
    type: "ai",
    content: "Answer",
    usage_metadata: { input_tokens: 10, output_tokens: 5, total_tokens: 15 },
  } as Message;

  expect(accumulateUsage([aiMessage, aiMessage])).toEqual({
    inputTokens: 10,
    outputTokens: 5,
    totalTokens: 15,
  });
});

test("counts later usage-bearing snapshots for the same AI message id", () => {
  const earlySnapshot = {
    id: "ai-1",
    type: "ai",
    content: "Streaming...",
  } as Message;
  const completedSnapshot = {
    id: "ai-1",
    type: "ai",
    content: "Complete answer",
    usage_metadata: { input_tokens: 10, output_tokens: 5, total_tokens: 15 },
  } as Message;

  expect(accumulateUsage([earlySnapshot, completedSnapshot])).toEqual({
    inputTokens: 10,
    outputTokens: 5,
    totalTokens: 15,
  });
});

test("reads usage metadata from additional kwargs when the SDK nests it there", () => {
  const aiMessage = {
    id: "ai-1",
    type: "ai",
    content: "Answer",
    additional_kwargs: {
      usage_metadata: {
        input_tokens: 8,
        output_tokens: 3,
        total_tokens: 11,
      },
    },
  } as unknown as Message;

  expect(accumulateUsage([aiMessage])).toEqual({
    inputTokens: 8,
    outputTokens: 3,
    totalTokens: 11,
  });
});

test("counts a reasoning+answer message once in its turn", () => {
  // A single AI message carrying both reasoning (here via inline <think>) and
  // answer text now lands in exactly one assistant group (#3868), so its usage
  // is counted once. The by-id dedupe (see "accumulates each AI message usage
  // only once") remains the defence-in-depth guard if any future grouping
  // reintroduces a duplicate.
  const messages = [
    {
      id: "human-1",
      type: "human",
      content: "Explain this",
    },
    {
      id: "ai-1",
      type: "ai",
      content: "<think>checking context</think>Final answer",
      usage_metadata: { input_tokens: 20, output_tokens: 7, total_tokens: 27 },
    },
  ] as Message[];

  const groups = getMessageGroups(messages);
  const usageMessagesByGroupIndex = getAssistantTurnUsageMessages(groups);
  const turnUsageMessages = usageMessagesByGroupIndex.at(-1);

  expect(groups.map((group) => group.type)).toEqual(["human", "assistant"]);
  expect(turnUsageMessages?.map((message) => message.id)).toEqual(["ai-1"]);
  expect(accumulateUsage(messages)).toEqual(
    accumulateUsage(turnUsageMessages!),
  );
  expect(accumulateUsage(turnUsageMessages!)).toEqual({
    inputTokens: 20,
    outputTokens: 7,
    totalTokens: 27,
  });
});
