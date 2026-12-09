"use client";
import Image from "next/image";
import { useState, type ReactNode, type RefObject } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog";
import { useConnectionCopy } from "@/core/connections/hooks";
import { valueIn } from "@/core/connections/presentation";
import type { Scope, ServiceView } from "@/core/connections/types";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

export function ServiceTile({
  name,
  icon,
  large = false,
}: {
  name: string;
  icon?: string | null;
  large?: boolean;
}) {
  const [failed, setFailed] = useState<string | null>(null);
  const hasImage =
    !!icon && /^[a-z0-9][a-z0-9-]{0,39}$/.test(icon) && failed !== icon;
  const size = large ? 32 : 20;
  return (
    <span
      aria-hidden="true"
      className={cn(
        "outline-border grid shrink-0 place-items-center rounded-lg outline",
        large ? "size-12" : "size-9",
        hasImage ? "bg-white" : "bg-muted text-muted-foreground font-semibold",
      )}
    >
      {hasImage ? (
        <Image
          src={"/images/services/" + icon + ".svg"}
          width={size}
          height={size}
          alt=""
          unoptimized
          onError={() => setFailed(icon)}
          className="object-contain"
        />
      ) : (
        Array.from(name.trim())[0]?.toLocaleUpperCase()
      )}
    </span>
  );
}

export function ServiceName({
  row,
  large = false,
}: {
  row: Pick<ServiceView, "name" | "icon">;
  large?: boolean;
}) {
  return (
    <span className="flex min-w-0 items-center gap-3 font-medium">
      <ServiceTile name={row.name} icon={row.icon} large={large} />
      <bdi className="min-w-0 [overflow-wrap:anywhere]">{row.name}</bdi>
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
  destructive = false,
  returnFocus,
}: {
  title: string;
  confirm: string;
  onConfirm: () => void;
  onClose: () => void;
  busy: boolean;
  children: ReactNode;
  disabled?: boolean;
  destructive?: boolean;
  returnFocus?: RefObject<HTMLElement | null>;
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
        returnFocus={returnFocus}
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
            <Button
              type="submit"
              disabled={busy || disabled}
              variant={destructive ? "destructive" : "default"}
            >
              {busy ? t.common.loading : confirm}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
export function ServiceLimit({
  row,
  scope,
}: {
  row: ServiceView;
  scope: Scope;
}) {
  const { copy } = useConnectionCopy(row.name);
  const limit = valueIn<Partial<Record<Scope, string>>>(
    copy.limits,
    row.service_id,
  )?.[scope];
  return row.limited[scope] && limit ? <p>{limit}</p> : null;
}

export function CompanyWarning({
  row,
  busy,
  error,
  onConfirm,
  onClose,
}: {
  row: ServiceView;
  busy: boolean;
  error: string;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const { copy, fmt } = useConnectionCopy(row.name);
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
      <ServiceLimit row={row} scope="company" />
      {error && <p role="alert">{error}</p>}
    </ActionDialog>
  );
}
