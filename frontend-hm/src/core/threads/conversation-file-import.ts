import { instanceBaseURL, request, write } from "@/core/agent-instances/api";
import { isAttachedPath } from "@/core/agent-instances/attached-paths";
import { copyFromLibrary } from "@/core/agent-instances/synth-files";
import { getBackendBaseURL } from "@/core/config";
import { readAgentFolder } from "@/core/file-areas/browser-reads";
import type { FileInMessage } from "@/core/messages/utils";
import { shouldShowInPrimaryThreadLists } from "@/core/sidecar/thread";

export interface ImportDestination {
  threadId: string;
  instance?: { id: string; name: string };
  newThread?: boolean;
  /** Who is in the destination, where more than its owner can open the copy. */
  people?: readonly string[];
}
export interface ImportSource {
  thread_id: string;
  title: string | null;
  instanceId?: string;
  instanceName?: string;
  /** The folder of the synth's library, where it is not a conversation. */
  library?: string;
}
export interface PresentedFile {
  /** A folder opens instead of being copied. */
  folder?: boolean;
  filename: string;
  run_id: string;
  path: string;
  size: number | null;
  modified: number | null;
  available: boolean;
}
interface PresentedPage {
  files: PresentedFile[];
  has_more: boolean;
  next_before_created_at: string | null;
  next_before_run_id: string | null;
}
export interface PresentedCursor {
  before_created_at: string;
  before_run_id: string;
}
export function nextPresentedCursor(
  page: PresentedPage,
): PresentedCursor | null {
  if (!page.has_more) return null;
  if (!page.next_before_created_at || !page.next_before_run_id)
    throw new Error("Incomplete file cursor");
  return {
    before_created_at: page.next_before_created_at,
    before_run_id: page.next_before_run_id,
  };
}
export interface ImportReceipt {
  filename: string;
  virtual_path: string;
  size: number;
  sha256: string;
}
export type SavedAttachment = Required<FileInMessage>;
export function importedAttachment(receipt: ImportReceipt): SavedAttachment {
  const { filename, virtual_path, size, sha256 } = receipt;
  if (
    typeof filename !== "string" ||
    !filename ||
    /[\\/\p{Cc}]/u.test(filename) ||
    [".", ".."].includes(filename) ||
    !isAttachedPath(virtual_path) ||
    !virtual_path.endsWith(`/uploads/${filename}`) ||
    !Number.isSafeInteger(size) ||
    size < 0 ||
    typeof sha256 !== "string" ||
    !/^[a-f0-9]{64}$/.test(sha256)
  )
    throw new Error("Invalid saved attachment");
  return { filename, path: virtual_path, size, status: "uploaded" };
}
export async function recentImportSources(
  destination: ImportDestination,
  account: string,
  offset: number,
  signal: AbortSignal,
  agentSources: boolean,
) {
  const limit = 25;
  const rows = await write<
    {
      thread_id: string;
      owner_user_id?: string | null;
      values?: { title?: string };
      metadata?: Record<string, unknown>;
      agent_instance?: { id: string; name: string } | null;
    }[]
  >(
    `${getBackendBaseURL()}/api/threads/search`,
    "POST",
    { limit, offset, archived: false },
    signal,
  );
  return {
    items: rows
      .filter(
        (row) =>
          row.thread_id !== destination.threadId &&
          shouldShowInPrimaryThreadLists(row) &&
          (row.agent_instance
            ? destination.instance
              ? row.agent_instance.id === destination.instance.id
              : agentSources
            : row.owner_user_id === account),
      )
      .map((row) => ({
        thread_id: row.thread_id,
        title: row.values?.title ?? null,
        instanceId: row.agent_instance?.id,
        instanceName: row.agent_instance?.name,
      })),
    next: rows.length === limit ? offset + limit : null,
  };
}
export async function presentedImportFiles(
  source: ImportSource,
  cursor: PresentedCursor | null,
  signal: AbortSignal,
) {
  if (source.library !== undefined && source.instanceId) {
    const { files } = await readAgentFolder(
      source.instanceId,
      source.library,
      signal,
    );
    return {
      items: files
        .filter(
          (file) =>
            !file.name.startsWith(".") &&
            (file.kind === "file" || file.kind === "directory"),
        )
        .map(
          (file): PresentedFile => ({
            folder: file.kind === "directory",
            filename: file.name,
            run_id: "",
            path: file.path,
            size: file.kind === "file" ? file.size : null,
            modified: file.modified,
            available: file.accessible,
          }),
        ),
      next: null,
    };
  }
  const query = new URLSearchParams({ limit: "20" });
  if (cursor) {
    query.set("before_created_at", cursor.before_created_at);
    query.set("before_run_id", cursor.before_run_id);
  }
  const page = await request<PresentedPage>(
    `${getBackendBaseURL()}/api/threads/${encodeURIComponent(source.thread_id)}/presented-files?${query}`,
    { signal },
  );
  return { items: page.files, next: nextPresentedCursor(page) };
}
export async function importConversationFile(
  destination: ImportDestination,
  source: ImportSource | "personal",
  file: PresentedFile,
  operation: string,
  signal: AbortSignal,
) {
  const thread = encodeURIComponent(destination.threadId);
  const home = destination.instance;
  // A file does not go straight from one synth's conversation to another's.
  if (
    source !== "personal" &&
    home &&
    source.instanceName &&
    source.instanceId !== home.id
  )
    throw new Error("Unsupported file destination");
  if (source !== "personal" && home && source.library !== undefined)
    return importedAttachment(
      await copyFromLibrary(
        home.id,
        destination.threadId,
        file.path,
        operation,
        signal,
      ),
    );
  const base = getBackendBaseURL();
  const url = home
    ? `${instanceBaseURL(home.id)}/conversations/${thread}/files/from-conversation?operation_id=${operation}`
    : `${base}/api/threads/${thread}/uploads/from-conversation`;
  const receipt = await write<ImportReceipt>(
    url,
    "POST",
    {
      ...(source === "personal"
        ? { source: { kind: "my_file", path: file.path } }
        : {
            source_thread_id: source.thread_id,
            source_run_id: file.run_id,
            path: file.path,
          }),
      ...(home
        ? { acknowledge_disclosure: true }
        : destination.newThread
          ? { create_destination: true }
          : {}),
    },
    signal,
  );
  return importedAttachment(receipt);
}
