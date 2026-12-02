import {
  filesFull,
  pausedRefusal,
  type RefusalReader,
} from "@/core/agent-instances/refusals";
import type { Translations } from "@/core/i18n/locales/types";
import { ThreadBranchError } from "@/core/threads/api";

/** What a person reads when a conversation with a synth could not be branched. */
export function branchRefusal(
  t: Translations,
  error: unknown,
  reader: RefusalReader,
): string {
  if (!(error instanceof ThreadBranchError)) return t.conversation.branchFailed;
  switch (error.reason) {
    case "synth-paused":
      return pausedRefusal(t, reader);
    case "files-full":
      return filesFull(t, reader);
    case "storage-busy":
      return t.agentInstances.filesBusy(reader.name);
    case "unavailable":
      return t.synths.conversation.unavailable;
    default:
      // Work in flight in the source is told in the server's own words.
      return error.status === 409 &&
        error.reason === undefined &&
        error.detail ===
          "Thread has work in flight. Branch it after the work finishes."
        ? error.detail
        : t.conversation.branchFailed;
  }
}
