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
    expect(branchRefusal(t, refused(undefined, "Work runs"), reader)).toBe(
      "Work runs",
    );
    expect(branchRefusal(t, new TypeError("lost"), reader)).toBe(
      t.conversation.branchFailed,
    );
  }
  expect(branchRefusal(t, refused("synth-paused"), owner)).not.toBe(
    branchRefusal(t, refused("synth-paused"), other),
  );
});
