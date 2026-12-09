import { fetch } from "@/core/api/fetcher";
import { getFileName } from "@/core/utils/files";

import { urlOfArtifact, urlOfArtifactArchive } from "./utils";

export interface ArtifactUpdateResponse {
  path: string;
  sha256: string;
  size: number;
}

export interface ArtifactArchiveDownload {
  blob: Blob;
  filename: string;
}

export interface ArtifactArchiveManifest {
  fileCount: number;
}

export const MAX_ARTIFACT_ARCHIVE_FILES = 50;

export class ArtifactRequestError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ArtifactRequestError";
    this.status = status;
  }
}

async function readErrorDetail(response: Response): Promise<string> {
  const data = (await response.json().catch(() => ({}))) as {
    detail?: string;
  };
  return data.detail ?? `HTTP ${response.status}: ${response.statusText}`;
}

export async function updateArtifactContent({
  threadId,
  filepath,
  content,
  expectedSha256,
}: {
  threadId: string;
  filepath: string;
  content: string;
  expectedSha256: string;
}): Promise<ArtifactUpdateResponse> {
  const response = await fetch(urlOfArtifact({ filepath, threadId }), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      content,
      expected_sha256: expectedSha256,
    }),
  });
  if (!response.ok) {
    throw new ArtifactRequestError(
      response.status,
      await readErrorDetail(response),
    );
  }
  return response.json() as Promise<ArtifactUpdateResponse>;
}

export async function downloadArtifactArchive({
  threadId,
  runId,
}: {
  threadId: string;
  runId: string;
}): Promise<ArtifactArchiveDownload> {
  const response = await fetch(urlOfArtifactArchive({ threadId, runId }), {
    method: "POST",
  });
  if (!response.ok) {
    throw new ArtifactRequestError(
      response.status,
      await readErrorDetail(response),
    );
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const filename = /filename="([^"]+)"/.exec(disposition)?.[1];
  return {
    blob: await response.blob(),
    filename: filename ?? `artifacts-${runId}.zip`,
  };
}

export async function getArtifactArchiveManifest({
  threadId,
  runId,
}: {
  threadId: string;
  runId: string;
}): Promise<ArtifactArchiveManifest> {
  const response = await fetch(urlOfArtifactArchive({ threadId, runId }));
  if (!response.ok) {
    throw new ArtifactRequestError(
      response.status,
      await readErrorDetail(response),
    );
  }
  const data = (await response.json()) as { file_count: number };
  return { fileCount: data.file_count };
}

export async function archivePresentedFiles(
  threadId: string,
  files: readonly string[],
  signal?: AbortSignal,
): Promise<ArtifactArchiveDownload> {
  const { Zip, ZipPassThrough } = await import("fflate");
  const names = new Set<string>();
  const parts: BlobPart[] = [];
  const zip = new Zip((error, data) => {
    if (error) throw error;
    parts.push(new Uint8Array(data));
  });

  try {
    for (const path of files) {
      signal?.throwIfAborted();
      const response = await fetch(
        urlOfArtifact({ threadId, filepath: path, download: true }),
        { signal },
      );
      if (!response.ok) {
        throw new ArtifactRequestError(
          response.status,
          await readErrorDetail(response),
        );
      }

      // The selection may include different folders with identical filenames.
      const basename = getFileName(path).replaceAll("\\", "_");
      let name = basename;
      for (let n = 2; names.has(name); n += 1) name = `${n}-${basename}`;
      names.add(name);
      const entry = new ZipPassThrough(name);
      zip.add(entry);

      const reader = response.body?.getReader();
      if (reader) {
        try {
          for (;;) {
            const { done, value } = await reader.read();
            if (done) break;
            entry.push(value);
          }
        } finally {
          reader.releaseLock();
        }
      }
      entry.push(new Uint8Array(), true);
    }

    zip.end();
    return {
      blob: new Blob(parts, { type: "application/zip" }),
      filename: "returned-files.zip",
    };
  } catch (error) {
    zip.terminate();
    throw error;
  }
}
