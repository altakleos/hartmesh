"use client";
import { PlugIcon } from "lucide-react";
import Image from "next/image";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog";
import { useConnectionCopy } from "@/core/connections/hooks";
import type { ServiceView } from "@/core/connections/types";
import { useI18n } from "@/core/i18n/hooks";

const icons = new Set([
  "gmail",
  "google-calendar",
  "hubspot",
  "notion",
  "atlassian",
  "linear",
  "canva",
  "stripe",
  "highlevel",
]);
export function ServiceName({ row }: { row: ServiceView }) {
  return (
    <span className="flex items-center gap-2 font-medium">
      {row.icon && icons.has(row.icon) ? (
        <Image
          src={"/images/services/" + row.icon + ".svg"}
          width={20}
          height={20}
          alt=""
          unoptimized
        />
      ) : (
        <PlugIcon className="size-5" aria-hidden />
      )}
      <bdi>{row.name}</bdi>
    </span>
  );
}
export function ActionDialog({
  title,
  confirm,
  onConfirm,
  onClose,
  busy,
  children,
  disabled = false,
}: {
  title: string;
  confirm: string;
  onConfirm: () => void;
  onClose: () => void;
  busy: boolean;
  children: ReactNode;
  disabled?: boolean;
}) {
  const { t } = useI18n();
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent
        className="max-h-[85dvh] overflow-y-auto"
        aria-describedby={undefined}
      >
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (!busy && !disabled) onConfirm();
          }}
        >
          {children}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={onClose}
            >
              {t.common.cancel}
            </Button>
            <Button type="submit" disabled={busy || disabled}>
              {busy ? t.common.loading : confirm}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
export function CompanyWarning({
  name,
  busy,
  error,
  onConfirm,
  onClose,
}: {
  name: string;
  busy: boolean;
  error: string;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const { copy, fmt } = useConnectionCopy(name);
  return (
    <ActionDialog
      title={fmt(copy.company.warnTitle)}
      confirm={fmt(copy.company.continue)}
      onConfirm={onConfirm}
      onClose={onClose}
      busy={busy}
    >
      {[
        copy.company.warnEveryone,
        copy.company.warnAgents,
        copy.company.warnAccount,
      ].map((line) => (
        <p key={line}>{fmt(line)}</p>
      ))}
      {error && <p role="alert">{error}</p>}
    </ActionDialog>
  );
}
