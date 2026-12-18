"use client";

import {
  useRef,
  useLayoutEffect,
  useState,
  type ComponentType,
  type RefObject,
} from "react";

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { ChatListEntry } from "@/components/workspace/conversation-link";
import { useI18n } from "@/core/i18n/hooks";

export interface OptionsProps {
  entry: ChatListEntry;
  opener: RefObject<HTMLButtonElement | null>;
  close: () => void;
  focusAfterDelete: () => void;
}

export type ContentProps = OptionsProps & { lock: (value: boolean) => void };

// Keep one history entry from the press until dismissal, including a slow load.
export function ChatOptionsDialog({
  Content,
  ...props
}: OptionsProps & { Content: ComponentType<ContentProps> | null }) {
  const { t } = useI18n();
  const [locked, lock] = useState(false);
  const ready = useRef(false);
  useLayoutEffect(() => {
    ready.current = !!Content;
  }, [Content]);
  return (
    <Dialog
      open
      lockBack={locked}
      onOpenChange={(open) => {
        if (!open && !locked) props.close();
      }}
    >
      {Content ? (
        <Content {...props} lock={lock} />
      ) : (
        <DialogContent
          aria-describedby={undefined}
          returnFocus={props.opener}
          className="grid-cols-1 md:max-w-[520px]"
          onCloseAutoFocus={(event) => {
            // The real controls take focus when they replace the progress indicator.
            if (ready.current) event.preventDefault();
          }}
        >
          <DialogHeader>
            <DialogTitle className="font-bold wrap-anywhere">
              {props.entry.title}
            </DialogTitle>
          </DialogHeader>
          <p role="status">{t.common.loading}</p>
        </DialogContent>
      )}
    </Dialog>
  );
}
