"use client";

import {
  useQueryClient,
  type InfiniteData,
  type QueryClient,
} from "@tanstack/react-query";
import { PencilIcon, Trash2Icon } from "lucide-react";
import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type RefObject,
} from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import type { ChatListEntry } from "@/components/workspace/conversation-link";
import type { TitlePage } from "@/components/workspace/conversation-title-results";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import { useChatDestinations } from "@/core/scheduled-tasks/chat-destinations";
import { useDeleteThread, useRenameThread } from "@/core/threads/hooks";

type OptionsStep = "more" | "rename" | "delete";

function renameCachedChatSearch(
  client: QueryClient,
  id: string,
  title: string,
) {
  client.setQueriesData<InfiniteData<TitlePage>>(
    { queryKey: ["workspace-search", "titles"] },
    (data) =>
      data && {
        ...data,
        pages: data.pages.map((page) => ({
          ...page,
          items: page.items.map((item) =>
            item.thread_id === id ? { ...item, title } : item,
          ),
        })),
      },
  );
}

export function ChatListOptions({
  entry,
  opener,
  close,
  focusAfterDelete,
}: {
  entry: ChatListEntry;
  opener: RefObject<HTMLButtonElement | null>;
  close: () => void;
  focusAfterDelete: () => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const lifetime = useFileActionLifetime();
  const rename = useRenameThread();
  const remove = useDeleteThread();
  const [step, setStep] = useState<OptionsStep>("more");
  const {
    counts,
    checking: checkingTasks,
    failed: taskCheckFailed,
  } = useChatDestinations(step === "delete");
  const taskCount = counts.get(entry.id) ?? 0;
  const [name, setName] = useState(entry.title);
  const [error, setError] = useState("");
  const field = useRef<HTMLInputElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const didDelete = useRef(false);
  const pending = rename.isPending || remove.isPending;
  const description = useId();
  const heading = useRef<HTMLHeadingElement>(null);

  useLayoutEffect(() => {
    if (pending) {
      heading.current?.focus({ preventScroll: true });
      return;
    }
    if (step === "rename") field.current?.focus({ preventScroll: true });
    if (step === "delete") cancel.current?.focus({ preventScroll: true });
  }, [step, pending]);

  async function saveName(event: FormEvent) {
    event.preventDefault();
    const value = name.trim();
    if (pending) return;
    if (!value) {
      setError(t.chats.missingChatName);
      field.current?.focus({ preventScroll: true });
      return;
    }
    try {
      await rename.mutateAsync({ threadId: entry.id, title: value });
      if (!lifetime.active) return;
      renameCachedChatSearch(client, entry.id, value);
      close();
    } catch {
      if (lifetime.active) setError(t.chats.renameChatFailed);
    }
  }

  async function deleteChat() {
    if (pending || checkingTasks) return;
    try {
      await remove.mutateAsync({ threadId: entry.id });
      if (!lifetime.active) return;
      didDelete.current = true;
      toast.success(t.chats.deletedChat(entry.title));
      close();
    } catch {
      if (lifetime.active) setError(t.chats.deleteFailed);
    }
  }

  return (
    <Dialog
      open
      lockBack={pending}
      onOpenChange={(open) => {
        if (!open && !pending) close();
      }}
    >
      <DialogContent
        showCloseButton={!pending}
        onEscapeKeyDown={(event) => {
          if (pending) event.preventDefault();
        }}
        onInteractOutside={(event) => {
          if (pending) event.preventDefault();
        }}
        aria-describedby={step === "delete" ? description : undefined}
        returnFocus={opener}
        onCloseAutoFocus={(event) => {
          if (!didDelete.current) return;
          event.preventDefault();
          focusAfterDelete();
        }}
        className="grid-cols-1 md:max-w-[520px]"
      >
        <DialogHeader className="border-b pb-3">
          <DialogTitle
            ref={heading}
            tabIndex={-1}
            className="font-bold wrap-anywhere"
          >
            {step === "more"
              ? entry.title
              : step === "rename"
                ? t.chats.renameChatTitle
                : t.chats.deleteChatTitle}
          </DialogTitle>
        </DialogHeader>
        {step === "more" ? (
          <div className="grid">
            <Button
              variant="ghost"
              className="justify-start"
              onClick={() => setStep("rename")}
            >
              <PencilIcon aria-hidden />
              {t.common.rename}
            </Button>
            <div className="mt-1 border-t pt-1">
              <Button
                variant="ghost"
                className="text-bad w-full justify-start"
                onClick={() => setStep("delete")}
              >
                <Trash2Icon aria-hidden />
                {t.chats.deleteChatAction}
              </Button>
            </div>
          </div>
        ) : step === "rename" ? (
          <form
            className="grid gap-3"
            onSubmit={(event) => void saveName(event)}
          >
            <label className="grid gap-1.5 text-sm font-medium">
              {t.chats.chatName}
              <Input
                ref={field}
                value={name}
                readOnly={pending}
                aria-invalid={Boolean(error)}
                maxLength={256}
                onChange={(event) => {
                  setName(event.target.value);
                  setError("");
                }}
              />
            </label>
            {error && (
              <p role="alert" className="text-bad text-sm">
                {error}
              </p>
            )}
            <DialogFooter className="grid grid-cols-2 border-t pt-3 md:flex">
              <Button
                type="button"
                variant="outline"
                disabled={pending}
                onClick={close}
              >
                {t.common.cancel}
              </Button>
              <Button type="submit" disabled={pending}>
                {pending ? t.chats.savingName : t.common.save}
              </Button>
            </DialogFooter>
          </form>
        ) : (
          <>
            <DialogDescription asChild id={description}>
              <div className="space-y-2">
                <p className="text-foreground font-semibold wrap-anywhere">
                  {entry.title}
                </p>
                <p>{t.chats.deleteChatHint}</p>
                {taskCheckFailed && (
                  <p role="alert">{t.chats.taskCheckFailed}</p>
                )}
                {taskCount > 0 && <p>{t.chats.taskWarning(taskCount)}</p>}
                {entry.hasSharedCopy && <p>{t.chats.sharedCopyStays}</p>}
              </div>
            </DialogDescription>
            {error && (
              <p role="alert" className="text-bad text-sm">
                {error}
              </p>
            )}
            <DialogFooter className="grid grid-cols-2 border-t pt-3 md:flex">
              <Button
                ref={cancel}
                variant="outline"
                disabled={pending}
                onClick={close}
              >
                {t.common.cancel}
              </Button>
              <Button
                variant="destructive"
                disabled={pending || checkingTasks}
                onClick={() => void deleteChat()}
              >
                {pending ? t.chats.deleting : t.common.delete}
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
