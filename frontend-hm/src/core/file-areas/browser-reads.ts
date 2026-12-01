import type { LibraryFile } from "@/core/agent-instances/synth-files";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";
import { StorageRequestError } from "@/core/spaces/api";

export function agentBrowserURL(
  instance: string,
  operation: "folder" | "text" | "content",
  path: string,
  download = false,
) {
  const params = new URLSearchParams({ path });
  if (download) params.set("download", "true");
  return (
    getBackendBaseURL() +
    "/api/file-browser/v1/agents/" +
    encodeURIComponent(instance) +
    "/" +
    operation +
    "?" +
    params.toString()
  );
}
async function read<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal, cache: "no-store" });
  if (!response.ok) {
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    const detail =
      typeof payload === "object" && payload && "detail" in payload
        ? payload.detail
        : undefined;
    const reason =
      typeof detail === "object" && detail && "code" in detail
        ? String(detail.code)
        : typeof payload === "object" &&
            payload &&
            "reason" in payload &&
            typeof payload.reason === "string"
          ? payload.reason
          : undefined;
    throw new StorageRequestError(
      response.status,
      typeof detail === "string" ? detail : "File read failed",
      reason,
    );
  }
  return response.json() as Promise<T>;
}
export const readAgentFolder = (
  instance: string,
  path: string,
  signal: AbortSignal,
) =>
  read<{ files: LibraryFile[]; truncated: boolean }>(
    agentBrowserURL(instance, "folder", path),
    signal,
  );
export const readBrowserText = (
  instance: string,
  path: string,
  signal: AbortSignal,
) =>
  read<{ text: string; sha256: string; concurrency: string }>(
    agentBrowserURL(instance, "text", path),
    signal,
  );
