import type { SpaceFile } from "@/core/spaces/api";

import {
  instanceBaseURL,
  InstanceApiError,
  operationID,
  request,
  write,
} from "./api";

/** A place of a synth's files that is reached through its own routes. */
export type FileArea =
  | { kind: "conversation"; instance: string; thread: string }
  | { kind: "assignment"; instance: string; work: string }
  | { kind: "before-upgrade"; instance: string };

export interface LibraryFile extends SpaceFile {
  saved_by?: string | null;
  saved_at?: string | null;
  source_kind?: string | null;
}

export interface AreaListing {
  files: SpaceFile[];
  truncated: boolean;
}

function areaURL(area: FileArea) {
  const base = instanceBaseURL(area.instance);
  switch (area.kind) {
    case "conversation":
      return `${base}/conversations/${encodeURIComponent(area.thread)}/files`;
    case "assignment":
      return `${base}/work/${encodeURIComponent(area.work)}/files`;
    case "before-upgrade":
      return `${base}/before-upgrade/files`;
  }
}

export function listArea(area: FileArea, path: string, signal?: AbortSignal) {
  const query = path ? `?${new URLSearchParams({ path })}` : "";
  return request<AreaListing>(`${areaURL(area)}${query}`, { signal });
}

export function areaContentURL(area: FileArea, path: string, download = false) {
  const query = new URLSearchParams({ path });
  if (download) query.set("download", "true");
  return `${areaURL(area)}/content?${query}`;
}

export interface SavedToLibrary {
  library_path: string;
  saved_by: string;
  saved_at: string;
}

/** The library keeps its own copy under a name of its own. */
export function saveToLibrary(
  area: FileArea,
  path: string,
  operation: string,
  signal?: AbortSignal,
) {
  return write<SavedToLibrary>(
    `${areaURL(area)}/save-to-library`,
    "POST",
    { operation_id: operation, path },
    signal,
  );
}

/** Files of an assignment stay; the two other places can be emptied. */
export function removeFromArea(
  area: Exclude<FileArea, { kind: "assignment" }>,
  path: string,
  operation: string,
  signal?: AbortSignal,
) {
  return write<{ complete: true; path: string }>(
    `${areaURL(area)}/remove`,
    "POST",
    { operation_id: operation, path },
    signal,
  );
}

/** Only a file that the caller saved to the library themselves. */
export function removeMineFromLibrary(
  instance: string,
  path: string,
  operation: string,
  signal?: AbortSignal,
) {
  return write<{ complete: true; path: string }>(
    `${instanceBaseURL(instance)}/library/remove-mine`,
    "POST",
    { operation_id: operation, path },
    signal,
  );
}

export interface CopiedFile {
  filename: string;
  size: number;
  sha256: string;
  virtual_path: string;
}

export function copyFromLibrary(
  instance: string,
  thread: string,
  path: string,
  operation: string,
  signal?: AbortSignal,
) {
  return write<CopiedFile>(
    `${instanceBaseURL(instance)}/conversations/${encodeURIComponent(thread)}/files/from-library`,
    "POST",
    { operation_id: operation, path },
    signal,
  );
}

export type RecoveryPlace =
  | "library"
  | "assignment"
  | "conversation"
  | "before-upgrade"
  | "other-conversation"
  | "other-task";

/** A file change that did not finish and that the caller may accept. */
export interface PendingFileOperation {
  operation_id: string;
  generation: number;
  action: string;
  /** Relative to the synth's files; null where the caller may not see it. */
  path: string | null;
  place: RecoveryPlace;
  created_at: string;
}

export function getFileRecovery(instance: string, signal?: AbortSignal) {
  return request<{ operations: PendingFileOperation[] }>(
    `${instanceBaseURL(instance)}/files/recovery`,
    { signal },
  );
}

export function acceptFileChange(
  instance: string,
  operation: Pick<PendingFileOperation, "operation_id" | "generation">,
  signal?: AbortSignal,
) {
  return write<{ complete: boolean; resolution: string }>(
    `${instanceBaseURL(instance)}/files/recovery`,
    "POST",
    {
      operation_id: operation.operation_id,
      generation: operation.generation,
      acknowledge_uncertain_outcome: true,
    },
    signal,
  );
}

/** Which unfinished changes belong on a screen that shows one place. */
export function changesOf(
  operations: readonly PendingFileOperation[],
  screen:
    | { place: "library"; owner: boolean; moving: boolean }
    | { place: "before-upgrade" }
    | { place: "assignment"; work: string }
    | { place: "conversation"; thread: string },
): PendingFileOperation[] {
  return operations.filter((operation) => {
    switch (screen.place) {
      case "library":
        return (
          operation.place === "library" ||
          (screen.owner &&
            ["other-conversation", "other-task"].includes(operation.place)) ||
          // While the earlier files are being moved there is no such folder yet.
          (screen.owner &&
            screen.moving &&
            operation.place === "before-upgrade")
        );
      case "before-upgrade":
        return operation.place === "before-upgrade";
      case "assignment":
        return (
          operation.place === "assignment" &&
          operation.path?.startsWith(`assignments/${screen.work}/`) === true
        );
      case "conversation":
        return (
          operation.place === "conversation" &&
          operation.path?.startsWith(`conversations/${screen.thread}/`) === true
        );
    }
  });
}

/** The same request is sent again until its outcome is known. */
export class RepeatableOperation {
  private held: { key: string; id: string } | null = null;
  id(key: string): string {
    if (this.held?.key !== key) this.held = { key, id: operationID() };
    return this.held.id;
  }
  settle(error?: unknown) {
    if (error === undefined || error instanceof InstanceApiError)
      this.held = null;
  }
}
