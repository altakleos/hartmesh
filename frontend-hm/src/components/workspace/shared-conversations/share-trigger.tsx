"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import {
  publishSnapshot,
  removeSnapshot,
  snapshotDraft,
  snapshotHref,
  undoSnapshot,
} from "@/core/shared-conversations/api";
import {
  useSharing,
  useRefreshShared,
} from "@/core/shared-conversations/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { useSnapshotCopy } from "./copy";

/** The published copy and the draft use the same thread- and account-scoped query. */
export function useConversationSharing(
  thread: string,
  enabled: boolean,
  inspect: boolean,
) {
  const access = useSharing();
  const allowed = enabled && access.can("publish");
  const queryKey = [
    "shared-conversations",
    access.scope,
    "draft",
    thread,
  ] as const;
  const draft = useQuery({
    queryKey,
    queryFn: ({ signal }) => snapshotDraft(thread, signal),
    enabled: allowed && inspect,
    retry: false,
    gcTime: 0,
  });
  return { allowed, canUndo: access.canUndo, draft, queryKey };
}

export function ConversationShareDialog({
  thread,
  canExport,
  open,
  removing,
  close,
  sharing,
  returnFocus,
}: {
  thread: string;
  canExport: boolean;
  open: boolean;
  removing: boolean;
  close: () => void;
  sharing: ReturnType<typeof useConversationSharing>;
  returnFocus: React.RefObject<HTMLElement | null>;
}) {
  const w = useSnapshotCopy(),
    router = useRouter(),
    lifetime = useFileActionLifetime(),
    capture = useSpaceActionSignal(thread),
    refresh = useRefreshShared();
  const { t } = useI18n();
  const client = useQueryClient();
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const inFlight = useRef(false);
  const { canUndo, draft, queryKey } = sharing;
  function recordPublication(publication: string | null) {
    client.setQueryData(
      queryKey,
      (current: typeof draft.data) =>
        current && {
          ...current,
          already_shared: publication !== null,
          publication_id: publication,
        },
    );
  }
  async function stopSharing() {
    if (!data?.publication_id || inFlight.current) return;
    const signal = capture();
    inFlight.current = true;
    setPending(true);
    try {
      await removeSnapshot(data.publication_id, signal);
      if (signal.aborted) return;
      recordPublication(null);
      lifetime.toasts.add(toast.success(t.chatHeader.unshared));
    } catch (error) {
      if (!signal.aborted) lifetime.toasts.add(toast.error(w.error(error)));
    } finally {
      inFlight.current = false;
      if (!signal.aborted) {
        setPending(false);
        void refresh();
      }
    }
  }
  const data = draft.data;
  async function publish() {
    if (!data || inFlight.current || draft.isFetching || draft.isError) return;
    const signal = capture();
    inFlight.current = true;
    setPending(true);
    setFailure(null);
    try {
      const result = await publishSnapshot(thread, data.snapshot, signal);
      if (signal.aborted) return;
      recordPublication(result.publication_id);
      close();
      void refresh();
      const receipt = result.undo_receipt;
      const undo = async () => {
        if (!receipt || !lifetime.active) return;
        try {
          await undoSnapshot(
            result.publication_id,
            result.created_publication_ids,
            receipt,
            lifetime.signal,
          );
          if (lifetime.active) {
            recordPublication(null);
            lifetime.toasts.add(toast.success(t.chatHeader.unshared));
          }
        } catch (e) {
          if (lifetime.active) lifetime.toasts.add(toast.error(w.error(e)));
        } finally {
          if (lifetime.active) void refresh();
        }
      };
      lifetime.toasts.add(
        toast.success(result.already_shared ? w.already : t.chatHeader.shared, {
          duration: Infinity,
          action:
            canUndo && !!receipt && result.created_publication_ids.length
              ? { label: w.undo, onClick: () => void undo() }
              : {
                  label: w.open,
                  onClick: () => {
                    if (lifetime.active)
                      router.push(snapshotHref(result.publication_id));
                  },
                },
        }),
      );
    } catch (e) {
      if (!signal.aborted) {
        setFailure(w.error(e));
        void draft.refetch();
        void refresh();
      }
    } finally {
      inFlight.current = false;
      if (!signal.aborted) setPending(false);
    }
  }
  if (removing && canUndo) {
    return (
      <Dialog
        open={open}
        onOpenChange={(next) => {
          if (!next && !pending) close();
        }}
      >
        <DialogContent
          role="alertdialog"
          returnFocus={returnFocus}
          showCloseButton={!pending}
        >
          <DialogHeader>
            <DialogTitle className="text-base">
              {t.chatHeader.stopShare}
            </DialogTitle>
            <DialogDescription>{data?.title || w.untitled}</DialogDescription>
          </DialogHeader>
          <DialogFooter className="grid grid-cols-2 md:flex">
            <Button variant="outline" disabled={pending} onClick={close}>
              {w.cancel}
            </Button>
            <Button
              variant="destructive"
              disabled={pending || !data?.publication_id}
              onClick={() => {
                void stopSharing().then(close);
              }}
            >
              {t.chatHeader.stopShare}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    );
  }
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && !pending) {
          setFailure(null);
          close();
        }
      }}
    >
      <DialogContent returnFocus={returnFocus} className="gap-3 text-sm">
        <DialogHeader>
          <DialogTitle className="text-base">{w.shareConversation}</DialogTitle>
          <DialogDescription>{w.audience}</DialogDescription>
        </DialogHeader>
        {data && (
          <p className="font-semibold [overflow-wrap:anywhere]">
            {data.title || w.untitled}
          </p>
        )}
        <p>{w.after}</p>
        <p>{w.freeze}</p>
        {canExport && <p>{t.chatHeader.outside}</p>}
        {draft.isFetching ? (
          <p role="status">{w.loading}</p>
        ) : draft.isError ? (
          <p role="alert">
            {w.error(draft.error)}{" "}
            <Button variant="outline" onClick={() => void draft.refetch()}>
              {w.retry}
            </Button>
          </p>
        ) : (
          data && (
            <div
              tabIndex={0}
              role="region"
              aria-label={t.common.dialogContents}
              className="max-h-60 overflow-auto [overflow-wrap:anywhere]"
            >
              <p>{w.count(data.message_count)}</p>
              <ul>
                {data.files.map((f) => (
                  <li key={f.path}>
                    {f.path} ·{" "}
                    {new Intl.NumberFormat(w.locale, {
                      style: "unit",
                      unit: "byte",
                    }).format(f.size)}
                    {f.also_named?.length ? (
                      <span className="block text-sm">
                        {w.alias(f.also_named)}
                      </span>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          )
        )}
        {failure && <p role="alert">{failure}</p>}
        <DialogFooter className="grid grid-cols-2 md:flex">
          <Button disabled={pending} variant="outline" onClick={close}>
            {w.cancel}
          </Button>
          {data?.already_shared &&
          data.publication_id &&
          !draft.isFetching &&
          !draft.isError ? (
            <Button
              onClick={() => router.push(snapshotHref(data.publication_id!))}
            >
              {w.already} {w.open}
            </Button>
          ) : (
            <Button
              disabled={pending || draft.isFetching || draft.isError || !data}
              onClick={() => void publish()}
            >
              {w.confirm}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
