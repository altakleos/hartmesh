"use client";

import { XIcon } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  type ReactNode,
  type RefCallback,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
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
const ScheduledTaskNoticeSlotContext = createContext<
  (() => () => void) | undefined
>(undefined);
const ScheduledTaskListHeadingContext = createContext<
  RefCallback<HTMLHeadingElement> | undefined
>(undefined);

export function useScheduledTaskNoticeVisible() {
  return useContext(ScheduledTaskNoticeContext);
}

export function useScheduledTaskListHeading() {
  return useContext(ScheduledTaskListHeadingContext);
}

export function ScheduledTaskNoticeSlot() {
  const register = useContext(ScheduledTaskNoticeSlotContext);
  // The child Toaster subscribes before this effect registers its slot.
  useEffect(() => register?.(), [register]);
  return <Toaster id={chatToasterId} inline />;
}

export function ScheduledTaskNotices({ children }: { children: ReactNode }) {
  const { t, locale } = useI18n();
  const { data: notices, dataUpdatedAt } = useScheduledTaskNotices();
  const { mutateAsync: acknowledge } = useAcknowledgeScheduledTaskNotice({
    showErrorToast: false,
  });
  const pathname = usePathname();
  const router = useRouter();
  const [slot, setSlot] = useState<symbol>();
  const inline = workspaceHasComposer(pathname);
  const inlineSlot = inline ? slot : undefined;
  const pending = useRef(false);
  const presented = useRef<ReturnType<typeof toast> | undefined>(undefined);
  const listHeading = useRef<HTMLHeadingElement | null>(null);
  const focusOnListArrival = useRef(false);
  const [failedDismissals, setFailedDismissals] = useState<string[]>([]);
  const copy = t.scheduledTasks.notice;
  const message = scheduledTaskNoticeText(notices ?? [], t, locale);
  const dismissFailed = notices?.some(({ id }) =>
    failedDismissals.includes(id),
  );

  const registerSlot = useCallback(() => {
    const mount = Symbol();
    setSlot(mount);
    return () =>
      setSlot((current) => (current === mount ? undefined : current));
  }, []);

  const registerListHeading = useCallback(
    (heading: HTMLHeadingElement | null) => {
      listHeading.current = heading;
      if (heading && focusOnListArrival.current) {
        focusOnListArrival.current = false;
        heading.focus();
      }
    },
    [],
  );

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
    // On entry to chat, leave an existing floating notice where it is
    // until the inline toaster is ready to receive the update.
    if (inline && !inlineSlot) return;

    const multiple = notices.length > 1;
    const dismiss = async (openList: boolean) => {
      if (pending.current) return;
      pending.current = true;
      try {
        const results = await Promise.allSettled(
          notices.map((notice) => acknowledge(notice)),
        );
        const failed = notices
          .filter((_, index) => results[index]?.status === "rejected")
          .map(({ id }) => id);
        setFailedDismissals(failed);
        if (failed.length > 0) return;
        if (openList) {
          focusOnListArrival.current = true;
          if (window.location.pathname === tasksPath) {
            registerListHeading(listHeading.current);
          }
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
    presented.current = toast(
      <>
        <span role="status">{message}</span>
        {dismissFailed && (
          <p className="mt-1 font-medium" role="alert">
            {copy.dismissFailed}
          </p>
        )}
      </>,
      {
        id: presented.current,
        toasterId: inlineSlot ? chatToasterId : undefined,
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
      },
    );
  }, [
    acknowledge,
    copy,
    dataUpdatedAt,
    dismissFailed,
    dismissToast,
    inline,
    inlineSlot,
    message,
    notices,
    pathname,
    registerListHeading,
    router,
  ]);

  return (
    <ScheduledTaskNoticeContext.Provider value={Boolean(message)}>
      <ScheduledTaskNoticeSlotContext.Provider value={registerSlot}>
        <ScheduledTaskListHeadingContext.Provider value={registerListHeading}>
          {children}
        </ScheduledTaskListHeadingContext.Provider>
      </ScheduledTaskNoticeSlotContext.Provider>
    </ScheduledTaskNoticeContext.Provider>
  );
}
