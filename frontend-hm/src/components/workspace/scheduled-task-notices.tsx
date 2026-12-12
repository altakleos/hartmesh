"use client";

import { XIcon } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useRef,
} from "react";
import { toast } from "sonner";

import { Toaster } from "@/components/ui/sonner";
import {
  focusWorkspaceSkipDestination,
  workspaceHasComposer,
} from "@/components/workspace/workspace-skip-link";
import { useI18n } from "@/core/i18n/hooks";
import {
  useAcknowledgeScheduledTaskNotice,
  useScheduledTaskNotices,
} from "@/core/scheduled-tasks/hooks";
import {
  scheduledTaskNoticeHref,
  scheduledTaskNoticeText,
} from "@/core/scheduled-tasks/presentation";

const chatToasterId = "chat-scheduled-task-notice";
const tasksPath = "/workspace/scheduled-tasks";

const ScheduledTaskNoticeContext = createContext(false);

export function useScheduledTaskNoticeVisible() {
  return useContext(ScheduledTaskNoticeContext);
}

export function ScheduledTaskNoticeSlot() {
  return <Toaster id={chatToasterId} inline />;
}

export function ScheduledTaskNotices({ children }: { children: ReactNode }) {
  const { t, locale } = useI18n();
  const { data: notices, dataUpdatedAt } = useScheduledTaskNotices();
  const { mutateAsync: acknowledge } = useAcknowledgeScheduledTaskNotice();
  const pathname = usePathname();
  const router = useRouter();
  const inline = workspaceHasComposer(pathname);
  const pending = useRef(false);
  const presented = useRef<ReturnType<typeof toast> | undefined>(undefined);
  const copy = t.scheduledTasks.notice;
  const message = scheduledTaskNoticeText(notices ?? [], t, locale);

  const dismissToast = useCallback(() => {
    const id = presented.current;
    presented.current = undefined;
    if (id !== undefined) toast.dismiss(id);
  }, []);

  useEffect(() => dismissToast, [dismissToast]);

  // A successful poll can keep the same data and still need to restore the toast.
  useEffect(() => {
    const first = notices?.[0];
    if (!message || !first) {
      dismissToast();
      return;
    }
    const multiple = notices.length > 1;
    const dismiss = async (openList: boolean) => {
      if (pending.current) return;
      pending.current = true;
      try {
        const results = await Promise.allSettled(
          notices.map((notice) => acknowledge(notice)),
        );
        if (results.some((result) => result.status === "rejected")) return;
        if (openList) {
          router.push(tasksPath);
        } else if (window.location.pathname === pathname) {
          focusWorkspaceSkipDestination(pathname);
        }
      } finally {
        pending.current = false;
      }
    };

    // Sonner schedules dismissal. Start with a fresh ID after a removal so
    // a queued dismissal cannot remove a replacement.
    presented.current = toast(<span role="status">{message}</span>, {
      id: presented.current,
      toasterId: inline ? chatToasterId : undefined,
      testId: "scheduled-task-notices",
      className: "scheduled-task-toast",
      duration: Infinity,
      dismissible: false,
      closeButton: false,
      onDismiss: ({ id }) => {
        if (presented.current === id) presented.current = undefined;
      },
      action: (
        <div className="scheduled-task-toast-actions">
          <button
            type="button"
            data-button
            data-action
            onClick={() => {
              if (multiple) {
                void dismiss(true);
              } else {
                router.push(scheduledTaskNoticeHref(first.task_id, first.id));
              }
            }}
          >
            {multiple ? copy.openList : copy.open}
          </button>
          <button
            type="button"
            className="scheduled-task-toast-dismiss"
            aria-label={copy.dismiss}
            onClick={() => void dismiss(false)}
          >
            <XIcon aria-hidden className="size-4" />
          </button>
        </div>
      ),
    });
  }, [
    acknowledge,
    copy,
    dataUpdatedAt,
    dismissToast,
    inline,
    message,
    notices,
    pathname,
    router,
  ]);

  return (
    <ScheduledTaskNoticeContext.Provider value={Boolean(message)}>
      {children}
    </ScheduledTaskNoticeContext.Provider>
  );
}
