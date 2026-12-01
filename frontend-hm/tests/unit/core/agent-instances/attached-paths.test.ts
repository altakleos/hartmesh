import { expect, test } from "@rstest/core";

import { presentedArea } from "@/components/workspace/artifacts/synth-file-actions";
import {
  assignmentFile,
  conversationFile,
  isAttachedPath,
} from "@/core/agent-instances/attached-paths";

const HOME = "/mnt/spaces/home";

test.each([
  ["/mnt/user-data/uploads/a.txt", true],
  [`${HOME}/conversations/thread/uploads/a.txt`, true],
  [`${HOME}/conversations/thread/outputs/a.txt`, false],
  [`${HOME}/conversations/thread/uploads/nested/a.txt`, false],
  [`${HOME}/library/a.txt`, false],
  [null, false],
])("%s is an attached file: %s", (path, expected) => {
  expect(isAttachedPath(path)).toBe(expected);
});
test("a path names a file of its own conversation only", () => {
  const path = `${HOME}/conversations/thread/outputs/a.txt`;
  expect(conversationFile(path, "thread")).toBe("outputs/a.txt");
  expect(conversationFile(path, "other")).toBeNull();
  expect(conversationFile(`${HOME}/library/a.txt`, "thread")).toBeNull();
});
test("a presented file can be saved from a conversation or an assignment, and nowhere else", () => {
  expect(assignmentFile(`${HOME}/assignments/work/a/b.txt`)).toEqual({
    work: "work",
    path: "a/b.txt",
  });
  expect(
    presentedArea("synth", "thread", `${HOME}/conversations/thread/a.txt`),
  ).toEqual({
    area: { kind: "conversation", instance: "synth", thread: "thread" },
    path: "a.txt",
  });
  expect(
    presentedArea("synth", "thread", `${HOME}/assignments/work/a.txt`),
  ).toEqual({
    area: { kind: "assignment", instance: "synth", work: "work" },
    path: "a.txt",
  });
  for (const path of [
    `${HOME}/conversations/other/a.txt`,
    `${HOME}/library/a.txt`,
    `${HOME}/outputs/a.txt`,
    "/mnt/user-data/outputs/a.txt",
  ])
    expect(presentedArea("synth", "thread", path)).toBeNull();
});
