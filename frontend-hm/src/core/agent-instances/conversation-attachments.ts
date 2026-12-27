"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { usePromptInputController } from "@/components/ai-elements/prompt-input";
import type { FileInMessage } from "@/core/messages/utils";

import { isAttachedPath } from "./attached-paths";
import { useAgentFileTransfers } from "./file-transfers";

type SavedConversationFile = FileInMessage & {
  path: string;
  status: "uploaded";
};
function savedReference(
  path: string | undefined,
  size: number | undefined,
): SavedConversationFile | null {
  if (!isAttachedPath(path) || !Number.isSafeInteger(size) || size! < 0)
    return null;
  const filename = path.split("/").at(-1);
  return filename &&
    !/[\\/\p{Cc}]/u.test(filename) &&
    ![".", ".."].includes(filename) &&
    path.endsWith(`/uploads/${filename}`)
    ? { path, filename, size: size!, status: "uploaded" }
    : null;
}

/** Save ordinary attachments in the conversation. Queue owns its browser files. */
export function useConversationAttachments({
  instanceId,
  homeScope,
  threadId,
  enabled,
  deferUploads = false,
  changed,
}: {
  instanceId: string | null;
  homeScope?: string;
  threadId: string;
  enabled: boolean;
  deferUploads?: boolean;
  changed: () => void;
}) {
  const { attachments } = usePromptInputController();
  const resource = useRef({ instanceId, home: homeScope });
  if (resource.current.instanceId !== instanceId || homeScope !== undefined)
    resource.current = { instanceId, home: homeScope };
  const scope = `${instanceId}:${threadId}:${resource.current.home ?? ""}`;
  const transfers = useAgentFileTransfers({
    instanceId: instanceId ?? "",
    threadId,
    scope,
    folder: "uploads",
    enabled: enabled && !!instanceId,
    changed,
  });
  const mapping = useRef<{ scope: string; parts: Map<string, string | null> }>({
    scope,
    parts: new Map(),
  });
  const [restored, setRestored] = useState<{
    scope: string;
    files: SavedConversationFile[];
  }>({ scope, files: [] });
  const current = useRef({
    scope,
    attachments,
    transfers,
    enabled,
    instanceId,
  });
  current.current = { scope, attachments, transfers, enabled, instanceId };
  useEffect(() => {
    if (mapping.current.scope !== scope) {
      const retired = mapping.current.parts;
      mapping.current = { scope, parts: new Map() };
      for (const part of attachments.files) {
        if (retired.has(part.id)) {
          // A parent render can still carry the previous Home's file. Do not
          // stage it again while the composer is removing its old chip.
          mapping.current.parts.set(part.id, "");
          attachments.remove(part.id);
        }
      }
    }
    const owned = mapping.current.parts;
    const present = new Set(attachments.files.map((part) => part.id));
    for (const [part, operation] of owned) {
      if (!present.has(part)) {
        if (operation) transfers.remove(operation);
        owned.delete(part);
      }
    }
    if (!enabled || !instanceId) return;
    for (const part of attachments.files) {
      const operation = owned.get(part.id);
      if (typeof operation === "string" || !(part.file instanceof File))
        continue;
      if (deferUploads) {
        owned.set(part.id, null);
        continue;
      }
      const [id] = transfers.add([part.file]);
      if (id) owned.set(part.id, id);
    }
  }, [scope, enabled, deferUploads, instanceId, attachments, transfers]);
  const liveFiles = transfers.rows.flatMap((row) => {
    const reference =
      row.status === "saved"
        ? savedReference(row.result?.sandbox_path, row.result?.size)
        : null;
    return reference ? [reference] : [];
  });
  const saved = [
    ...new Map(
      [...liveFiles, ...(restored.scope === scope ? restored.files : [])].map(
        (file) => [file.path, file],
      ),
    ).values(),
  ];
  const restoreFiles = useCallback(
    (files: FileInMessage[]) => {
      if (current.current.scope !== scope || !current.current.instanceId)
        return;
      setRestored((previous) => ({
        scope,
        files: [
          ...new Map(
            [
              ...(previous.scope === scope ? previous.files : []),
              ...files,
            ].flatMap((file) => {
              const checked = savedReference(file.path, file.size);
              return checked ? [[checked.path, checked] as const] : [];
            }),
          ).values(),
        ],
      }));
    },
    [scope],
  );
  const remove = (operation: string) => {
    const path = transfers.rows.find((row) => row.id === operation)?.result
      ?.sandbox_path;
    if (path)
      setRestored((previous) =>
        previous.scope !== scope
          ? previous
          : {
              scope,
              files: previous.files.filter((file) => file.path !== path),
            },
      );
    for (const [part, id] of mapping.current.parts)
      if (id === operation) attachments.remove(part);
    transfers.remove(operation);
  };
  const pendingPartIds = attachments.files.flatMap((part) =>
    mapping.current.parts.get(part.id) == null ? [part.id] : [],
  );
  const stored = new Set(
    transfers.rows.flatMap((row) => (row.status === "saved" ? [row.id] : [])),
  );
  /** The browser files that are not in the conversation yet. */
  const unsavedPartIds = attachments.files.flatMap((part) =>
    stored.has(mapping.current.parts.get(part.id) ?? "") ? [] : [part.id],
  );
  /**
   * The browser files that wait for an answer to end before they go up. Told in
   * the render that holds them back, before the effect above has seen them.
   */
  const heldPartIds =
    deferUploads && enabled && instanceId
      ? attachments.files.flatMap((part) =>
          part.file instanceof File && !mapping.current.parts.get(part.id)
            ? [part.id]
            : [],
        )
      : [];
  const uploading =
    transfers.rows.some((row) => row.status === "uploading") ||
    (!!instanceId &&
      enabled &&
      !deferUploads &&
      attachments.files.some(
        (part) =>
          part.file instanceof File &&
          (mapping.current.scope !== scope || pendingPartIds.includes(part.id)),
      ));
  function capture() {
    const paths = new Set(
      restored.scope === scope ? restored.files.map((file) => file.path) : [],
    );
    return {
      files: saved,
      admitted: () => {
        if (current.current.scope !== scope) return;
        setRestored((previous) =>
          previous.scope !== scope
            ? previous
            : {
                scope,
                files: previous.files.filter((file) => !paths.has(file.path)),
              },
        );
      },
    };
  }
  return {
    rows: transfers.rows,
    saved,
    restored:
      restored.scope === scope
        ? restored.files.filter(
            (file) => !liveFiles.some((live) => live.path === file.path),
          )
        : [],
    uploading,
    pendingPartIds,
    unsavedPartIds,
    heldPartIds,
    capture,
    restoreFiles,
    remove,
    retry: transfers.retry,
    removeRestored: (path: string) =>
      setRestored((previous) =>
        previous.scope !== scope
          ? previous
          : {
              scope,
              files: previous.files.filter((file) => file.path !== path),
            },
      ),
  };
}
