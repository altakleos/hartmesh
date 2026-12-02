import { expect, test } from "@rstest/core";

import { branchRefusal } from "@/components/workspace/chats/branch-refusal";
import { filesFull, pausedRefusal } from "@/core/agent-instances/refusals";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import { ThreadBranchError } from "@/core/threads/api";

const owner = { name: "Nova", isOwner: true, owner: "Kim" };
const other = { name: "Nova", isOwner: false, owner: "Kim" };
const refused = (reason?: string, detail = "") =>
  new ThreadBranchError(detail, 409, reason);

test.each([
  ["en-US", enUS],
  ["zh-CN", zhCN],
] as const)("says why a conversation could not be branched in %s", (_, t) => {
  for (const reader of [owner, other]) {
    expect(branchRefusal(t, refused("synth-paused"), reader)).toBe(
      pausedRefusal(t, reader),
    );
    expect(branchRefusal(t, refused("files-full"), reader)).toBe(
      filesFull(t, reader),
    );
    expect(branchRefusal(t, refused("storage-busy"), reader)).toBe(
      t.agentInstances.filesBusy("Nova"),
    );
    expect(branchRefusal(t, refused("unavailable"), reader)).toBe(
      t.synths.conversation.unavailable,
    );
    expect(branchRefusal(t, refused("something-new"), reader)).toBe(
      t.conversation.branchFailed,
    );
    expect(
      branchRefusal(
        t,
        refused(undefined, "This turn can no longer be branched from."),
        reader,
      ),
    ).toBe(t.conversation.branchFailed);
    expect(branchRefusal(t, new TypeError("lost"), reader)).toBe(
      t.conversation.branchFailed,
    );
  }
  expect(branchRefusal(t, refused("synth-paused"), owner)).not.toBe(
    branchRefusal(t, refused("synth-paused"), other),
  );
});

// Each answer of the branch route as the Gateway sends it.
test.each([
  ["en-US", enUS],
  ["zh-CN", zhCN],
] as const)("reads every answer of the branch route in %s", (_, t) => {
  const answer = (status: number, detail: string, reason?: string) =>
    branchRefusal(t, new ThreadBranchError(detail, status, reason), other);

  expect(answer(404, "This synth is not available.", "unavailable")).toBe(
    t.synths.conversation.unavailable,
  );
  expect(answer(507, "Nova's storage is full.", "files-full")).toBe(
    filesFull(t, other),
  );
  // A copy whose source changed, or any other failure, shows no server text.
  expect(answer(500, "Failed to create branch")).toBe(
    t.conversation.branchFailed,
  );
  // The button is not shown in these two, so neither code has its own text.
  for (const reason of ["telegram-conversation", "assignment-conversation"])
    expect(answer(409, "Nobody can be added to it.", reason)).toBe(
      t.conversation.branchFailed,
    );
  // The server's own sentence says to branch after the work finishes.
  const working =
    "Thread has work in flight. Branch it after the work finishes.";
  expect(answer(409, working)).toBe(working);
});
