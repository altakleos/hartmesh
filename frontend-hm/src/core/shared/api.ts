/**
 * The company's Shared area: what anyone published, readable by everyone.
 *
 * `GET /api/shared` is what the Files page's *Shared* tab lists;
 * `POST /api/shared/publish` puts one of the person's files, or one of a
 * conversation's uploads or outputs, there (the card's and the panel's
 * *Share with everyone*); `DELETE` takes one back, for its publisher or an
 * admin, which the listing says per file (`can_remove`).
 */

import { fetch } from "../api/fetcher";
import { getBackendBaseURL } from "../config";
import {
  encodeRelativePath,
  FileAreaRequestError,
  readFileAreaFailure,
} from "../file-areas";
import type { StorageRefusal } from "../file-areas/storage-state";

/** Where every sandbox sees the Shared area. */
export const SHARED_VIRTUAL_PREFIX = "/mnt/user-data/shared";

export interface SharedFileInfo {
  snapshot_publication_id?: string | null;
  /** Relative to the Shared root, e.g. `Documents/summary.pdf`. */
  path: string;
  name: string;
  size: number;
  /** Seconds since the epoch. */
  modified: number;
  virtual_path: string;
  url: string;
  /** Who published it; a file an operator placed by hand has nobody. */
  published_by: string | null;
  published_by_id?: string | null;
  /** ISO-8601, when there is a record. */
  published_at: string | null;
  from_thread_id: string | null;
  /** Whether the caller may take this one back: its publisher, or an admin. */
  can_remove: boolean;
  /** Omitted only by older Gateways; null denotes an operator-placed file. */
  publication_id?: string | null;
  replaced_publication_id?: string;
  /** Revision returned for the physical copy created by this publish. */
  revision?: string;
}

export interface SharedFilesListResponse {
  files: SharedFileInfo[];
  count: number;
  /** The listing stopped at its ceiling; what it holds is a prefix. */
  truncated: boolean;
}

export interface PublishToSharedRequest {
  /**
   * The file, as the sandbox names it: one of the person's own files, or a
   * conversation's upload or output (then `thread_id` names the conversation).
   */
  path: string;
  thread_id?: string;
  /** A folder in Shared; the root when omitted. */
  folder?: string;
}

/** What publishing did: the entry in Shared, and whether it was already there. */
export interface PublishOutcome {
  file: SharedFileInfo;
  /**
   * The same bytes were already in that folder of Shared, so nothing was
   * copied and the entry is the one that was there (the server answers
   * `200` instead of `201`). A second click, a second tab, a colleague's
   * identical file: all land once.
   */
  alreadyShared: boolean;
}

export class SharedRequestError extends FileAreaRequestError {
  constructor(
    status: number,
    message: string,
    refusal: StorageRefusal | null = null,
    public readonly routeMissing = false,
  ) {
    super(status, message, "SharedRequestError", refusal);
  }
}

/** Where the browser fetches one shared file. */
export function urlOfSharedFile(path: string, { download = false } = {}) {
  return `${getBackendBaseURL()}/api/shared/${encodeRelativePath(path)}${download ? "?download=true" : ""}`;
}

export async function listSharedFiles(
  signal?: AbortSignal,
): Promise<SharedFilesListResponse> {
  const response = await fetch(`${getBackendBaseURL()}/api/shared`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    const failure = await readFileAreaFailure(
      response,
      "Failed to list shared files",
    );
    throw new SharedRequestError(
      response.status,
      failure.message,
      failure.refusal,
    );
  }
  return response.json() as Promise<SharedFilesListResponse>;
}

export async function removeSharedFile(
  path: string,
  publicationId?: string | null,
  signal?: AbortSignal,
): Promise<void> {
  const precondition =
    publicationId === undefined
      ? ""
      : `?expected_publication_id=${encodeURIComponent(publicationId ?? "")}`;
  const response = await fetch(`${urlOfSharedFile(path)}${precondition}`, {
    method: "DELETE",
    signal,
  });
  if (!response.ok) {
    const failure = await readFileAreaFailure(
      response,
      "Failed to remove shared file",
    );
    throw new SharedRequestError(
      response.status,
      failure.message,
      failure.refusal,
    );
  }
}

export async function publishToShared(
  request: PublishToSharedRequest,
): Promise<PublishOutcome> {
  const response = await fetch(`${getBackendBaseURL()}/api/shared/publish`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!response.ok) {
    const failure = await readFileAreaFailure(
      response,
      "Failed to publish file",
    );
    throw new SharedRequestError(
      response.status,
      failure.message,
      failure.refusal,
    );
  }
  if (response.status !== 200 && response.status !== 201) {
    throw new SharedRequestError(
      response.status,
      "No completed publication receipt",
    );
  }
  return {
    file: (await response.json()) as SharedFileInfo,
    alreadyShared: response.status === 200,
  };
}

/**
 * Whether a file can be published from where it is: the person's own files,
 * and what a conversation was given or made. The workspace is scratch, and
 * Shared is already everyone's.
 */
export function canPublishToShared(filepath: string) {
  return (
    filepath.startsWith("/mnt/user-data/outputs/") ||
    filepath.startsWith("/mnt/user-data/uploads/") ||
    filepath.startsWith("/mnt/user-data/files/")
  );
}

export interface PublicationSelection {
  path: string;
  name: string;
  revision: string;
  publication_id: string | null;
  published_by_id?: string | null;
  published_at?: string | null;
  can_remove: boolean;
}

async function guardedFailure(response: Response, fallback: string) {
  const { message, refusal, detail } = await readFileAreaFailure(
    response,
    fallback,
  );
  return new SharedRequestError(
    response.status,
    message,
    refusal,
    response.status === 404 && detail === "Not Found",
  );
}

export async function selectSharedFile(
  path: string,
  signal: AbortSignal,
): Promise<PublicationSelection> {
  const response = await fetch(
    getBackendBaseURL() +
      "/api/file-browser/v1/shared/selection?" +
      new URLSearchParams({ path }).toString(),
    { signal, cache: "no-store" },
  );
  if (!response.ok)
    throw await guardedFailure(
      response,
      "Could not select the current publication",
    );
  return response.json() as Promise<PublicationSelection>;
}

export async function removeSelectedSharedFile(
  selection: PublicationSelection,
  operationId: string,
  signal?: AbortSignal,
) {
  if (
    !selection.can_remove ||
    !selection.revision ||
    (selection.publication_id !== null && !selection.publication_id)
  )
    throw new Error("Missing selected publication identity");
  const response = await fetch(
    getBackendBaseURL() + "/api/file-browser/v1/shared/remove",
    {
      method: "POST",
      signal,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        path: selection.path,
        expected_revision: selection.revision,
        expected_publication_id: selection.publication_id,
        operation_id: operationId,
      }),
    },
  );
  if (response.status !== 204)
    throw await guardedFailure(
      response,
      "Could not remove the selected publication",
    );
}
