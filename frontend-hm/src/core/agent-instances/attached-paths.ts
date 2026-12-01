/** A save that the host refused names no place in the library. */
export const LIBRARY_ROOT = "/mnt/spaces/home/library/";
const ORDINARY_UPLOADS = "/mnt/user-data/uploads/";
const SYNTH_UPLOADS =
  /^\/mnt\/spaces\/home\/conversations\/[^/]+\/uploads\/[^/]+$/;
const SYNTH_CONVERSATION =
  /^\/mnt\/spaces\/home\/conversations\/([^/]+)\/(.+)$/;
const SYNTH_ASSIGNMENT = /^\/mnt\/spaces\/home\/assignments\/([^/]+)\/(.+)$/;

/** Where an attached file lies: a chat's uploads, or a synth conversation's. */
export function isAttachedPath(path: unknown): path is string {
  return (
    typeof path === "string" &&
    (path.startsWith(ORDINARY_UPLOADS) || SYNTH_UPLOADS.test(path))
  );
}

/** The file a path of one conversation's own folder names, or null elsewhere. */
export function conversationFile(
  path: string,
  threadId: string,
): string | null {
  const match = SYNTH_CONVERSATION.exec(path);
  return match?.[1] === threadId ? match[2]! : null;
}

export function assignmentFile(
  path: string,
): { work: string; path: string } | null {
  const match = SYNTH_ASSIGNMENT.exec(path);
  return match ? { work: match[1]!, path: match[2]! } : null;
}
