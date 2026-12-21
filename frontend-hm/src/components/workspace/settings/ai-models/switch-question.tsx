"use client";

import type { RefObject } from "react";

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
}: {
  title: string;
  body: string;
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
        <DialogFooter className="[&_button]:h-auto [&_button]:max-w-full [&_button]:whitespace-normal">
          <Button type="button" variant="outline" onClick={onClose}>
            {confirm ? t.common.cancel : t.aiModels.close}
          </Button>
          {confirm && (
            <Button type="button" onClick={onConfirm}>
              {confirm}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
