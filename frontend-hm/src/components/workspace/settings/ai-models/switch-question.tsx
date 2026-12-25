"use client";

import type { ReactNode, RefObject } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/core/i18n/hooks";

export function Question({
  title,
  body,
  confirm,
  onConfirm,
  onClose,
  returnFocus,
  destructive,
  children,
}: {
  title: string;
  body: ReactNode;
  /** Stands under the text: more than a screen reader should hear at once. */
  children?: ReactNode;
  destructive?: boolean;
  confirm?: string;
  onConfirm?: () => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const { t } = useI18n();
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="p-(--dialog-padding)! [overflow-wrap:anywhere]"
        returnFocus={returnFocus}
        onCloseAutoFocus={(event) => {
          if (!returnFocus?.current) event.preventDefault();
        }}
      >
        <DialogHeader className="static!">
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription className="text-foreground">
            {body}
          </DialogDescription>
        </DialogHeader>
        {children && <div className="space-y-3 text-sm">{children}</div>}
        <DialogFooter className="[&_button]:h-auto [&_button]:max-w-full [&_button]:whitespace-normal">
          <Button type="button" variant="outline" onClick={onClose}>
            {confirm ? t.common.cancel : t.aiModels.close}
          </Button>
          {confirm && (
            <Button
              type="button"
              variant={destructive ? "destructive" : "default"}
              onClick={onConfirm}
            >
              {confirm}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
