"use client";

import {
  createContext,
  useCallback,
  useContext,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";

import { useConversationScroll } from "@/components/ai-elements/conversation";
import {
  Reasoning,
  ReasoningTrigger,
} from "@/components/ai-elements/reasoning";
import { Shimmer } from "@/components/ai-elements/shimmer";
import { useI18n } from "@/core/i18n/hooks";
import { SafeReasoningContent } from "@/core/streamdown/components";

type ConversationScroll = NonNullable<ReturnType<typeof useConversationScroll>>;

const OpenReasoningContext = createContext<{
  open: ReadonlySet<string>;
  setOpen: (messageId: string, open: boolean) => void;
  /** The message whose control is being replaced while it has the focus. */
  focused: RefObject<string | null>;
  /** Lets the conversation follow its end again. */
  releasePlace: RefObject<(() => void) | undefined>;
  /** Stops fitting the room below the conversation. */
  releaseRoom: RefObject<(() => void) | undefined>;
} | null>(null);

/**
 * Remembers which reasoning the reader opened. A message is drawn by the steps
 * while it is written and by its own bubble afterwards, so neither can keep it.
 */
export function OpenReasoningProvider({ children }: { children: ReactNode }) {
  const [open, setOpenIds] = useState<ReadonlySet<string>>(new Set());
  const focused = useRef<string | null>(null);
  const releasePlace = useRef<(() => void) | undefined>(undefined);
  const releaseRoom = useRef<(() => void) | undefined>(undefined);
  const setOpen = useCallback((messageId: string, shown: boolean) => {
    setOpenIds((current) => {
      const next = new Set(current);
      if (shown) next.add(messageId);
      else next.delete(messageId);
      return next;
    });
  }, []);
  useLayoutEffect(
    () => () => {
      releasePlace.current?.();
      releaseRoom.current?.();
    },
    [],
  );
  const value = useMemo(
    () => ({ open, setOpen, focused, releasePlace, releaseRoom }),
    [open, setOpen],
  );
  return (
    <OpenReasoningContext.Provider value={value}>
      {children}
    </OpenReasoningContext.Provider>
  );
}

/**
 * Keeps the conversation where it is until the reader does something else.
 * Stopping once is not enough: near its end, the conversation starts to follow
 * again as soon as anything in it gets shorter.
 */
function keepPlace({ contentRef, stopScroll }: ConversationScroll) {
  stopScroll();
  const observer = new ResizeObserver(() => stopScroll());
  if (contentRef.current) observer.observe(contentRef.current);
  const events = ["wheel", "touchstart", "pointerdown", "keydown"] as const;
  const release = () => {
    observer.disconnect();
    for (const event of events)
      document.removeEventListener(event, release, true);
  };
  for (const event of events)
    document.addEventListener(event, release, { capture: true, passive: true });
  return release;
}

/**
 * Leaves the room of a closed text below the conversation, which would slip
 * down at its end otherwise. It goes as the reader scrolls up.
 */
function keepRoom({ scrollRef, contentRef }: ConversationScroll) {
  const viewport = scrollRef.current;
  const content = contentRef.current;
  if (!viewport || !content) return undefined;
  let room = Infinity;
  const fit = () => {
    const above =
      content.getBoundingClientRect().top -
      viewport.getBoundingClientRect().top;
    // Following the end stops one pixel inside the scroll range: with that
    // pixel, it stops where the reader is. At the top, nothing can slip.
    const spare = viewport.scrollTop > 0 ? 1 : 0;
    const needed = Math.ceil(viewport.clientHeight - above) + spare;
    if (needed >= room) return;
    room = needed;
    content.style.minHeight = `${room}px`;
  };
  fit();
  viewport.addEventListener("scroll", fit, { passive: true });
  return () => viewport.removeEventListener("scroll", fit);
}

/** The model's reasoning: closed until the reader opens it. */
export function ReasoningDisclosure({
  messageId,
  isStreaming,
  children,
}: {
  messageId?: string;
  isStreaming: boolean;
  children: string;
}) {
  const { t } = useI18n();
  const scroll = useConversationScroll();
  const remembered = useContext(OpenReasoningContext);
  const [openHere, setOpenHere] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const known = remembered && messageId ? remembered : null;
  const focused = known?.focused;

  useLayoutEffect(() => {
    const button = trigger.current;
    if (!focused || !messageId || !button) return;
    if (focused.current === messageId) button.focus({ preventScroll: true });
    return () => {
      if (document.activeElement !== button) return;
      focused.current = messageId;
      // Only a control that takes its place in the same update may have it.
      queueMicrotask(() => {
        focused.current = null;
      });
    };
  }, [focused, messageId]);

  return (
    <Reasoning
      className="mb-2 w-full"
      isStreaming={isStreaming}
      open={known ? known.open.has(messageId!) : openHere}
      onOpenChange={(open) => {
        if (!known) {
          setOpenHere(open);
          return;
        }
        known.releasePlace.current?.();
        if (scroll && open) {
          known.releasePlace.current = keepPlace(scroll);
        } else if (scroll) {
          known.releaseRoom.current?.();
          known.releaseRoom.current = keepRoom(scroll);
        }
        known.setOpen(messageId!, open);
      }}
    >
      <ReasoningTrigger
        ref={trigger}
        className="control-target"
        getThinkingMessage={(streaming) =>
          streaming ? (
            <Shimmer as="span" duration={1}>
              {t.runDuration.reasoning}
            </Shimmer>
          ) : (
            <span>{t.runDuration.reasoning}</span>
          )
        }
      />
      <SafeReasoningContent className="mt-1">{children}</SafeReasoningContent>
    </Reasoning>
  );
}
