"use client";

import * as React from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { XIcon } from "lucide-react";

import { I18nContext } from "@/core/i18n/context";
import { cn } from "@/lib/utils";

import { useDialogOpen } from "./dialog-history";
import { isNoticeButton } from "./notice-button";

function Dialog({
  historyEntry,
  lockBack,
  standaloneHistory,
  open,
  defaultOpen,
  onOpenChange,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Root> & {
  historyEntry?: boolean;
  lockBack?: boolean;
  standaloneHistory?: boolean;
}) {
  const visibility = useDialogOpen({
    open,
    defaultOpen,
    onOpenChange,
    historyEntry,
    lockBack,
    standaloneHistory,
  });
  return <DialogPrimitive.Root data-slot="dialog" {...props} {...visibility} />;
}

function DialogTrigger({
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Trigger>) {
  return <DialogPrimitive.Trigger data-slot="dialog-trigger" {...props} />;
}

function DialogPortal({
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Portal>) {
  return <DialogPrimitive.Portal data-slot="dialog-portal" {...props} />;
}

function DialogClose({
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Close>) {
  return <DialogPrimitive.Close data-slot="dialog-close" {...props} />;
}

function DialogOverlay({
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Overlay>) {
  return (
    <DialogPrimitive.Overlay
      data-slot="dialog-overlay"
      className={cn(
        "data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 fixed inset-0 z-50 bg-black/50",
        className,
      )}
      {...props}
    />
  );
}

/**
 * An answer pressed in a dialog may be the first of two presses. The second then lands
 * on the fading backdrop or on the page, and would take the focus from what the answer
 * led to. The browser counts it as a repeat; the next press of its own ends the watch.
 * A dialog closed otherwise is not watched: a press beside it may be meant for a field.
 */
function keepFocusFromRepeatedPress(event: MouseEvent) {
  if (event.detail > 1) event.preventDefault();
  else
    document.removeEventListener("mousedown", keepFocusFromRepeatedPress, true);
}

function DialogContent({
  className,
  children,
  showCloseButton = true,
  onInteractOutside,
  onOpenAutoFocus,
  onCloseAutoFocus,
  onMouseDownCapture,
  onKeyDownCapture,
  onPointerDownOutside,
  onEscapeKeyDown,
  returnFocus,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Content> & {
  showCloseButton?: boolean;
  returnFocus?: React.RefObject<HTMLElement | null>;
}) {
  const closeLabel = React.useContext(I18nContext)?.t.common.close ?? "Close";
  const previousFocus = React.useRef<HTMLElement>(null);
  const pressedInside = React.useRef(false);
  return (
    <DialogPortal data-slot="dialog-portal">
      <DialogOverlay />
      <DialogPrimitive.Content
        data-slot="dialog-content"
        data-theme-part="sheet"
        onOpenAutoFocus={(event) => {
          previousFocus.current =
            document.activeElement instanceof HTMLElement
              ? document.activeElement
              : null;
          onOpenAutoFocus?.(event);
        }}
        onMouseDownCapture={(event) => {
          pressedInside.current = true;
          onMouseDownCapture?.(event);
        }}
        onKeyDownCapture={(event) => {
          pressedInside.current = false;
          onKeyDownCapture?.(event);
        }}
        onPointerDownOutside={(event) => {
          pressedInside.current = false;
          onPointerDownOutside?.(event);
        }}
        onEscapeKeyDown={(event) => {
          pressedInside.current = false;
          onEscapeKeyDown?.(event);
        }}
        onCloseAutoFocus={(event) => {
          if (pressedInside.current)
            document.addEventListener(
              "mousedown",
              keepFocusFromRepeatedPress,
              true,
            );
          pressedInside.current = false;
          onCloseAutoFocus?.(event);
          if (event.defaultPrevented) return;
          // A registered Radix trigger has priority over the active element:
          // Safari may never have focused the button that opened this dialog.
          const opener = returnFocus?.current;
          if (opener?.isConnected) {
            event.preventDefault();
            opener.focus({ preventScroll: true });
            return;
          }
          const previous = previousFocus.current;
          requestAnimationFrame(() => {
            if (
              document.activeElement === document.body &&
              previous?.isConnected &&
              previous !== document.body
            ) {
              previous.focus({ preventScroll: true });
            }
          });
        }}
        onInteractOutside={(event) => {
          if (isNoticeButton(event.target)) {
            event.preventDefault();
            return;
          }
          onInteractOutside?.(event);
        }}
        className={cn(
          "bg-surface fixed z-50 grid w-full gap-4 border p-4 shadow-lg md:max-w-lg md:p-6",
          className,
        )}
        {...props}
      >
        {children}
        {showCloseButton && (
          <DialogPrimitive.Close
            data-slot="dialog-close"
            className="control-target bg-surface hover:bg-muted sticky top-0 z-10 col-start-1 row-start-1 -mt-2 -mr-2 ml-auto grid place-items-center self-start rounded-lg disabled:pointer-events-none [&_svg]:pointer-events-none [&_svg]:size-4"
          >
            <XIcon />
            <span className="sr-only">{closeLabel}</span>
          </DialogPrimitive.Close>
        )}
      </DialogPrimitive.Content>
    </DialogPortal>
  );
}

function DialogHeader({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="dialog-header"
      className={cn("flex flex-col gap-2 text-left", className)}
      {...props}
    />
  );
}

function DialogFooter({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="dialog-footer"
      className={cn("flex flex-wrap justify-end gap-2", className)}
      {...props}
    />
  );
}

function DialogTitle({
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Title>) {
  return (
    <DialogPrimitive.Title
      data-slot="dialog-title"
      className={cn("text-lg leading-snug font-semibold", className)}
      {...props}
    />
  );
}

function DialogDescription({
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Description>) {
  return (
    <DialogPrimitive.Description
      data-slot="dialog-description"
      className={cn("text-muted-foreground text-sm", className)}
      {...props}
    />
  );
}

export {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogOverlay,
  DialogPortal,
  DialogTitle,
  DialogTrigger,
};
