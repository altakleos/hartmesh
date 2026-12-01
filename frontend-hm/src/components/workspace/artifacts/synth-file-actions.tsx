"use client";

import { useRefusalReader } from "@/components/workspace/instances/refusal-reader";
import { SaveToLibraryButton } from "@/components/workspace/instances/save-to-library";
import {
  assignmentFile,
  conversationFile,
} from "@/core/agent-instances/attached-paths";
import { hasCeiling } from "@/core/agent-instances/presentation";
import type { FileArea } from "@/core/agent-instances/synth-files";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { getFileName } from "@/core/utils/files";

/** Which of the synth's own places a presented file lies in, and where. */
export function presentedArea(
  instance: string,
  threadId: string,
  file: string,
): { area: FileArea; path: string } | null {
  const path = conversationFile(file, threadId);
  if (path !== null)
    return { area: { kind: "conversation", instance, thread: threadId }, path };
  const assigned = assignmentFile(file);
  return assigned
    ? {
        area: { kind: "assignment", instance, work: assigned.work },
        path: assigned.path,
      }
    : null;
}

/** What can be done with a file the synth presented in a message. */
export function SynthFileActions({
  synth,
  threadId,
  file,
}: {
  synth: SynthDetail;
  threadId: string;
  file: string;
}) {
  const { user } = useAuth();
  const reader = useRefusalReader(synth);
  const place = presentedArea(synth.id, threadId, file);
  if (!place) return null;
  return (
    <SaveToLibraryButton
      area={place.area}
      path={place.path}
      file={getFileName(file)}
      sharing={synth.sharing}
      reader={reader}
      disabled={
        synth.status !== "active" ||
        !hasCeiling(user?.permissions, "agents:write")
      }
    />
  );
}
