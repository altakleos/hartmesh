"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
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
import { displayFileSize, sharedCopyDate } from "@/core/file-areas/display";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import {
  publishSnapshot,
  removeSnapshot,
  sharedConversationsHref,
  snapshotDraft,
  snapshotHref,
  undoSnapshot,
} from "@/core/shared-conversations/api";
import {
  useOwnSnapshots,
  useSharing,
  useRefreshShared,
} from "@/core/shared-conversations/hooks";
import type { OwnSnapshots } from "@/core/shared-conversations/protocol";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { useSnapshotCopy } from "./copy";

export function useConversationSharing(
  thread: string,
  enabled: boolean,
  inspect: boolean,
  writing: boolean,
) {
  const access = useSharing();
  const client = useQueryClient();
  const allowed = enabled && access.can("publish");
  const canRead = enabled && access.can("read");
  const mine = useOwnSnapshots(canRead, access.scope, thread);
  const { refetch } = mine.query;
  const key = JSON.stringify(mine.queryKey);
  const previous = useRef<{ key: string; writing: boolean } | null>(null);
  useEffect(() => {
    const prior = previous.current;
    previous.current = { key, writing };
    if (canRead && prior?.key === key && prior.writing && !writing) {
      void refetch();
    }
  }, [canRead, key, refetch, writing]);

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
  const [action, setAction] = useState<{
    scope: string;
    publication: string | null;
  } | null>(null);
  const entry = canRead ? mine.query.data?.conversations[0] : undefined;
  const recentAction = canRead && action?.scope === key ? action : null;

  function recordPublication(publication: string | null) {
    setAction({ scope: key, publication });
    client.setQueryData<OwnSnapshots>(mine.queryKey, (prior) => ({
      conversations: publication
        ? [
            {
              thread_id: thread,
              publication_id: publication,
              published_at:
                prior?.conversations[0]?.publication_id === publication
                  ? prior.conversations[0].published_at
                  : "",
              current: true,
              can_remove: access.canUndo,
            },
          ]
        : [],
    }));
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

  return {
    allowed,
    canUndo: access.canUndo,
    draft,
    entry,
    recentAction,
    recordPublication,
    queryKey,
  };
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
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const inFlight = useRef(false);
  const { canUndo, draft, entry, recordPublication } = sharing;
  const publication = entry?.publication_id ?? draft.data?.publication_id;
  async function stopSharing() {
    if (!publication || inFlight.current) return;
    const signal = capture();
    inFlight.current = true;
    setPending(true);
    try {
      await removeSnapshot(publication, signal);
      if (signal.aborted) return;
      toast.dismiss("shared-copy-" + publication);
      lifetime.toasts.delete("shared-copy-" + publication);
      if (lifetime.sharedCopyByThread.get(thread) === publication)
        lifetime.sharedCopyByThread.delete(thread);
      recordPublication(null);
      close();
    } catch (error) {
      if (!signal.aborted) setFailure(w.shareError(error));
    } finally {
      inFlight.current = false;
      if (!signal.aborted) {
        setPending(false);
        void refresh();
      }
    }
  }
  const data = draft.data;
  const replaces = data?.replaces;
  async function publish() {
    if (!data || inFlight.current || draft.isFetching || draft.isError) return;
    const signal = capture();
    inFlight.current = true;
    setPending(true);
    setFailure(null);
    try {
      const result = await publishSnapshot(thread, data.snapshot, signal);
      if (signal.aborted) return;
      // Keep one current receipt for this conversation. A partial replacement
      // reports the retained copy itself. A later success retires that warning
      // even if the server names only one of several superseded copies.
      const previous = lifetime.sharedCopyByThread.get(thread);
      if (previous && previous !== result.publication_id) {
        const old = "shared-copy-" + previous;
        toast.dismiss(old);
        lifetime.toasts.delete(old);
      }
      lifetime.sharedCopyByThread.set(thread, result.publication_id);
      recordPublication(result.publication_id);
      close();
      void refresh();
      const receipt = result.undo_receipt;
      const undo = async () => {
        if (
          !receipt ||
          !lifetime.active ||
          !lifetime.toasts.has("shared-copy-" + result.publication_id)
        )
          return;
        try {
          await undoSnapshot(
            result.publication_id,
            result.created_publication_ids,
            receipt,
            lifetime.signal,
          );
          if (lifetime.active) recordPublication(null);
        } catch (e) {
          if (lifetime.active)
            lifetime.toasts.add(toast.error(w.shareError(e)));
        } finally {
          if (lifetime.active) void refresh();
        }
      };
      if (result.earlier_copy_kept) {
        lifetime.toasts.add(
          toast.success(w.earlierCopyKept, {
            id: "shared-copy-" + result.publication_id,
            duration: Infinity,
            action: {
              label: w.openSharedConversations,
              onClick: () => {
                if (lifetime.active) router.push(sharedConversationsHref);
              },
            },
          }),
        );
      } else {
        lifetime.toasts.add(
          toast.success(
            result.already_shared ? w.already : t.chatHeader.shared,
            {
              id: "shared-copy-" + result.publication_id,
              duration: Infinity,
              action:
                !replaces &&
                canUndo &&
                !!receipt &&
                result.created_publication_ids.length
                  ? { label: w.undo, onClick: () => void undo() }
                  : {
                      label: w.open,
                      onClick: () => {
                        if (lifetime.active)
                          router.push(snapshotHref(result.publication_id));
                      },
                    },
            },
          ),
        );
      }
    } catch (e) {
      if (!signal.aborted) {
        setFailure(w.shareError(e));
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
            <DialogDescription>{data?.title ?? w.untitled}</DialogDescription>
          </DialogHeader>
          {failure && <p role="alert">{failure}</p>}
          <DialogFooter className="grid grid-cols-1 md:flex">
            <Button variant="outline" disabled={pending} onClick={close}>
              {w.cancel}
            </Button>
            <Button
              variant="destructive"
              disabled={pending || !publication}
              onClick={() => {
                setFailure(null);
                void stopSharing();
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
        <p>{w.freeze}</p>
        {replaces && (
          <p>
            {w.replaces(
              sharedCopyDate(replaces.published_at, w.locale, t.chats).asOf,
            )}
          </p>
        )}
        {draft.isFetching ? (
          <p role="status">{w.loading}</p>
        ) : draft.isError ? (
          <p role="alert">
            {w.shareError(draft.error)}{" "}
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
              <p className="font-semibold">{w.whatIsShared}</p>
              <p>{w.count(data.message_count)}</p>
              <ul>
                {data.files.map((f) => (
                  <li key={f.path}>
                    {f.path.split("/").at(-1)} ·{" "}
                    {displayFileSize(f.size, w.locale, t.files.smallSize)}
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
        {canExport && (
          <p className="text-muted-foreground">{t.chatHeader.outside}</p>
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
