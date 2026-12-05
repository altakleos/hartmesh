import type { Message } from "@langchain/langgraph-sdk";
import { describe, expect, test } from "@rstest/core";

import { getArtifactArchiveCandidatesByGroupIndex } from "@/core/messages/artifact-archive";
import { getMessageGroups } from "@/core/messages/utils";

function presentFiles(id: string, runId: string, filepaths: string[]): Message {
  return {
    id,
    type: "ai",
    content: "",
    run_id: runId,
    tool_calls: [
      {
        id: `call-${id}`,
        name: "present_files",
        args: { filepaths },
      },
    ],
  } as Message;
}

function presentedByToolResult(
  id: string,
  runId: string,
  filepaths: string[],
): Message {
  return {
    id,
    type: "tool",
    name: "bash",
    tool_call_id: `call-${id}`,
    content: "Built draft 1",
    run_id: runId,
    additional_kwargs: { presented_files: filepaths },
  } as Message;
}

describe("artifact archive display placement", () => {
  test("a tool result that presented its run's files anchors the archive action too", () => {
    const groups = getMessageGroups([
      {
        id: "ai-build",
        type: "ai",
        content: "",
        run_id: "run-1",
        tool_calls: [
          {
            id: "call-declared",
            name: "bash",
            args: { command: "python report.py build …" },
          },
        ],
      } as Message,
      presentedByToolResult("declared", "run-1", [
        "/mnt/user-data/outputs/r/r.report.json",
        "/mnt/user-data/outputs/r/r.pdf",
      ]),
    ]);

    expect(groups.map((group) => group.type)).toEqual([
      "assistant:processing",
      "assistant:present-files",
    ]);
    expect(getArtifactArchiveCandidatesByGroupIndex(groups)).toEqual([
      undefined,
      { runId: "run-1" },
    ]);
  });

  test("anchors one archive action after a run's final file presentation", () => {
    const groups = getMessageGroups([
      presentFiles("first", "run-1", ["/mnt/user-data/outputs/a.txt"]),
      presentFiles("second", "run-1", [
        "/mnt/user-data/outputs/a.txt",
        "/mnt/user-data/outputs/b.txt",
      ]),
    ]);

    expect(getArtifactArchiveCandidatesByGroupIndex(groups)).toEqual([
      undefined,
      { runId: "run-1" },
    ]);
  });

  test("anchors the archive beneath the final answer when it presents files", () => {
    const groups = getMessageGroups([
      presentFiles("tool-call", "run-1", ["/mnt/user-data/outputs/a.txt"]),
      {
        id: "answer",
        type: "ai",
        content: "The report is ready.",
        run_id: "run-1",
        additional_kwargs: {
          presented_by: "runtime",
          presented_files: ["/mnt/user-data/outputs/b.txt"],
        },
      } as Message,
    ]);

    expect(getArtifactArchiveCandidatesByGroupIndex(groups)).toEqual([
      undefined,
      { runId: "run-1" },
    ]);
    expect(groups.at(-1)?.type).toBe("assistant");
  });

  test("verifies even a single attempted path against the terminal receipt", () => {
    const groups = getMessageGroups([
      presentFiles("only", "run-1", ["/mnt/user-data/outputs/a.txt"]),
    ]);

    expect(getArtifactArchiveCandidatesByGroupIndex(groups)).toEqual([
      { runId: "run-1" },
    ]);
  });

  test("keeps archive actions independent across runs", () => {
    const groups = getMessageGroups([
      presentFiles("run-1-first", "run-1", ["/mnt/user-data/outputs/a.txt"]),
      presentFiles("run-2", "run-2", [
        "/mnt/user-data/outputs/c.txt",
        "/mnt/user-data/outputs/d.txt",
      ]),
      presentFiles("run-1-last", "run-1", ["/mnt/user-data/outputs/b.txt"]),
    ]);

    expect(getArtifactArchiveCandidatesByGroupIndex(groups)).toEqual([
      undefined,
      { runId: "run-2" },
      { runId: "run-1" },
    ]);
  });
});
