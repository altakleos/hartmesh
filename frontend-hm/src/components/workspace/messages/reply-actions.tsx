"use client";

import {
  Copy,
  Ellipsis,
  GitBranchPlus,
  Pencil,
  RefreshCcw,
} from "lucide-react";
import { type ReactNode, type Ref, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { takeWorkspaceDialogDepth } from "@/components/ui/dialog-history";
import { writeTextToClipboard } from "@/core/clipboard";
import { useI18n } from "@/core/i18n/hooks";

export function ReplyActions({
  text,
  again,
  edit,
  branch,
  moreRef,
}: {
  text?: string | null;
  again?: () => void;
  edit?: () => void;
  branch?: () => void;
  moreRef: Ref<HTMLButtonElement>;
}) {
  const { t } = useI18n();
  const copy = t.reply;
  const [open, setOpen] = useState(false);
  const actions: {
    icon: ReactNode;
    label: string;
    detail: string;
    action?: () => void;
  }[] = [
    {
      icon: <RefreshCcw />,
      label: copy.again,
      detail: copy.againDetail,
      action: again,
    },
    {
      icon: <Pencil />,
      label: copy.edit,
      detail: copy.editDetail,
      action: edit,
    },
    {
      icon: <GitBranchPlus />,
      label: t.common.branch,
      detail: copy.branchDetail,
      action: branch
        ? () => {
            if (!takeWorkspaceDialogDepth()) {
              branch();
              return;
            }
            // Let the reply menu's Back finish before opening the new chat.
            window.addEventListener("popstate", branch, { once: true });
            window.history.back();
          }
        : undefined,
    },
  ];
  const available = actions.filter(({ action }) => action !== undefined);

  if (!text && available.length === 0) return null;

  return (
    <div
      className="flex flex-wrap items-center gap-1"
      data-testid="latest-reply-actions"
    >
      {text && (
        <Button
          type="button"
          variant="ghost"
          onClick={() => {
            void writeTextToClipboard(text).then(
              (copied) =>
                copied
                  ? toast.success(copy.copied)
                  : toast.error(t.clipboard.failedToCopyToClipboard),
              () => toast.error(t.clipboard.failedToCopyToClipboard),
            );
          }}
        >
          <Copy />
          {copy.copy}
        </Button>
      )}
      {available.length > 0 && (
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogTrigger asChild>
            <Button ref={moreRef} type="button" variant="ghost">
              <Ellipsis />
              {copy.more}
            </Button>
          </DialogTrigger>
          <DialogContent aria-describedby={undefined}>
            <DialogHeader>
              <DialogTitle>{copy.menuTitle}</DialogTitle>
            </DialogHeader>
            <div className="grid gap-1">
              {available.map(({ action, detail, icon, label }) => (
                <Button
                  key={label}
                  type="button"
                  variant="ghost"
                  className="h-auto min-h-11 justify-start gap-3 px-2 py-2 text-left whitespace-normal"
                  onClick={() => {
                    setOpen(false);
                    action?.();
                  }}
                >
                  {icon}
                  <span>
                    <span className="block">{label}</span>
                    <span className="text-muted-foreground block text-xs">
                      {detail}
                    </span>
                  </span>
                </Button>
              ))}
            </div>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
