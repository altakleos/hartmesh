"use client";

import { ChevronLeft } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
  type RefObject,
} from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { takeWorkspaceDialogDepth } from "@/components/ui/dialog-history";
import { useWorkspaceNavigationGuard } from "@/components/workspace/workspace-navigation";
import { useI18n } from "@/core/i18n/hooks";

type Intercept = (destination: string, opener: HTMLElement) => boolean;

/** Asks before a page that makes a synth is left with something typed. */
export function useLeaveCreation(
  dirty: boolean,
  busy: RefObject<boolean>,
  /** The person leaves knowing that what they typed goes. */
  dropped?: () => void,
) {
  const { t } = useI18n();
  const copy = t.synths.create;
  const router = useRouter();
  const guard = useWorkspaceNavigationGuard();
  const [leaving, setLeaving] = useState<string | null>(null);
  const leaveOpener = useRef<HTMLElement>(null);
  const keepEditing = useRef<HTMLButtonElement>(null);
  const intercept = useCallback<Intercept>(
    (destination, opener) => {
      if (busy.current || !dirty) return false;
      leaveOpener.current = opener;
      setLeaving(destination);
      return true;
    },
    [busy, dirty],
  );
  useLayoutEffect(() => {
    if (!guard) return;
    guard.current = intercept;
    return () => {
      if (guard.current === intercept) guard.current = null;
    };
  }, [guard, intercept]);

  const question = (
    <Dialog
      open={leaving !== null}
      onOpenChange={(open) => {
        if (!open) setLeaving(null);
      }}
    >
      <DialogContent
        returnFocus={leaveOpener}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          keepEditing.current?.focus({ preventScroll: true });
        }}
      >
        <DialogHeader className="border-b pb-3">
          <DialogTitle className="wrap-anywhere">{copy.leaveTitle}</DialogTitle>
        </DialogHeader>
        <DialogDescription>{copy.leaveHelp}</DialogDescription>
        <DialogFooter className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,8rem),1fr))] border-t pt-3 md:flex [&>button]:h-auto [&>button]:whitespace-normal">
          <Button
            ref={keepEditing}
            type="button"
            variant="outline"
            onClick={() => setLeaving(null)}
          >
            {copy.keepEditing}
          </Button>
          <Button
            type="button"
            variant="destructive"
            onClick={() => {
              if (!leaving) return;
              dropped?.();
              const replace = takeWorkspaceDialogDepth() > 0;
              setLeaving(null);
              if (replace) router.replace(leaving);
              else router.push(leaving);
            }}
          >
            {copy.leave}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
  return { intercept, question };
}

export function CreationBackLink({
  href,
  label,
  intercept,
}: {
  href: string;
  label: string;
  intercept?: Intercept;
}) {
  return (
    <Button
      asChild
      variant="ghost"
      className="h-auto min-w-0 shrink text-left whitespace-normal"
    >
      <Link
        href={href}
        onClick={(event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
            return;
          if (intercept?.(href, event.currentTarget)) event.preventDefault();
        }}
      >
        <ChevronLeft aria-hidden />
        {label}
      </Link>
    </Button>
  );
}

/** Says that the synth is being created, and that it takes long when it does. */
export function CreationProgress({
  id,
  name,
  slow,
}: {
  id: string;
  name: string;
  slow: boolean;
}) {
  const { t } = useI18n();
  return (
    <div
      id={id}
      className="text-muted-foreground flex items-center gap-2 text-[13px] leading-5 wrap-anywhere"
      role="status"
    >
      <span className="bg-primary size-2 shrink-0 rounded-full" aria-hidden />
      <p className="min-w-0">
        {t.synths.create.progress(name)}
        {slow && <> {t.agentInstances.create.slow}</>}
      </p>
    </div>
  );
}
