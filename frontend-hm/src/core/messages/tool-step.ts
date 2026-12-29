import type { Message } from "@langchain/langgraph-sdk";

import type { Translations } from "@/core/i18n";
import { stringArg } from "@/core/tools/utils";

import { getToolCalls, isMemoryLookup } from "./tool-calls";

type Tool = {
  name: string;
  args: Record<string, unknown>;
  lookup?: boolean;
};

export function toolStepHeading(
  { name, args, lookup }: Tool,
  labels: Translations["toolCalls"],
) {
  if (lookup) return labels.lookedInMemory;
  const description = stringArg(args, "description")?.trim();
  const command = stringArg(args, "command");
  const path = stringArg(args, "path");
  if (
    description &&
    !(command && description.includes(command)) &&
    !(path && description.includes(path))
  ) {
    return description;
  }
  switch (name) {
    case "ls":
      return labels.listFolder;
    case "read_file":
      return labels.readFile;
    case "write_file":
    case "str_replace":
      return labels.writeFile;
    case "bash":
      return labels.executeCommand;
    default:
      return labels.useTool(name);
  }
}

export function runningToolStepHeading(
  messages: readonly Message[],
  labels: Translations["toolCalls"],
) {
  const finished = new Set<string>();
  for (let index = messages.length - 1; index >= 0; index--) {
    const message = messages[index]!;
    if (message.type === "human") break;
    if (message.type === "tool" && message.tool_call_id) {
      finished.add(message.tool_call_id);
    }
    if (message.type !== "ai" || message.additional_kwargs?.hide_from_ui) {
      continue;
    }
    const calls = getToolCalls(message);
    for (let index = calls.length - 1; index >= 0; index--) {
      const call = calls[index]!;
      if (!call.id || call.name === "task" || finished.has(call.id)) continue;
      if (isMemoryLookup(message, call.id)) return undefined;
      return stringArg(call.args, "description")?.trim()
        ? toolStepHeading(call, labels)
        : undefined;
    }
  }
}
