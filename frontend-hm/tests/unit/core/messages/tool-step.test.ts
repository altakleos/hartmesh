import type { Message } from "@langchain/langgraph-sdk";
import { describe, expect, it } from "@rstest/core";

import { enUS } from "@/core/i18n/locales/en-US";
import {
  runningToolStepHeading,
  toolStepHeading,
} from "@/core/messages/tool-step";

const labels = enUS.toolCalls;
const description = "Checking the delivery dates from shipments.csv";
const tool = {
  id: "check-dates",
  name: "bash",
  args: { command: "python3 dates.py", description },
};
const call: Message = {
  id: "call",
  type: "ai",
  content: "",
  tool_calls: [tool],
};

describe("tool step labels", () => {
  it("uses the same authored heading as the steps list until the result arrives", () => {
    const result: Message = {
      id: "result",
      name: "bash",
      type: "tool",
      tool_call_id: tool.id,
      content: "",
    };
    expect(runningToolStepHeading([call], labels)).toBe(
      toolStepHeading(tool, labels),
    );
    expect(runningToolStepHeading([call], labels)).toBe(description);
    expect(runningToolStepHeading([call, result], labels)).toBeUndefined();
    expect(
      runningToolStepHeading(
        [call, { id: "next", type: "human", content: "Thanks" }],
        labels,
      ),
    ).toBeUndefined();
  });

  it("uses the tool's name when a description carries the command or the path", () => {
    expect(
      runningToolStepHeading(
        [
          {
            ...call,
            tool_calls: [
              {
                ...tool,
                args: { ...tool.args, description: "Run python3 dates.py" },
              },
            ],
          },
        ],
        labels,
      ),
    ).toBe(labels.executeCommand);
    expect(
      toolStepHeading(
        {
          name: "read_file",
          args: {
            path: "/tmp/records.csv",
            description: "See /tmp/records.csv",
          },
        },
        labels,
      ),
    ).toBe(labels.readFile);
  });

  it("leaves the waiting line generic while an unnamed step is running", () => {
    expect(
      runningToolStepHeading(
        [
          {
            ...call,
            tool_calls: [{ ...tool, args: { command: tool.args.command } }],
          },
        ],
        labels,
      ),
    ).toBeUndefined();
  });

  it("never takes the running heading of a memory lookup from its arguments", () => {
    const lookup = { id: "l1", name: "memory_search", args: { description } };
    const message: Message = {
      ...call,
      tool_calls: [tool, lookup],
      additional_kwargs: { deerflow_lookups: ["l1"] },
    };
    expect(runningToolStepHeading([message], labels)).toBeUndefined();
  });
});
