"use client";

import {
  CopyIcon,
  EllipsisIcon,
  PauseIcon,
  PencilIcon,
  PlayIcon,
  XIcon,
} from "lucide-react";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { taskPageTranslations } from "@/core/i18n/locales/task-page";
import type { SynthTask, TaskAct } from "@/core/synth-tasks/api";

import { MenuAction } from "./menu-action";

/** Two buttons side by side: gaps and icons that do not grow leave the room to large text. */
export const TASK_FOOT =
  "bg-background grid shrink-0 grid-cols-2 gap-[8px] border-t px-[16px] py-2 [&>button]:h-auto [&>button]:min-w-0 [&>button]:gap-[8px] [&>button]:px-[12px]! [&>button]:whitespace-normal [&_svg]:size-[16px]! min-[1024px]:flex min-[1024px]:justify-end min-[1024px]:[&>button]:min-w-32";

/** What the owner of a synth can do with one of its tasks, at the foot of its page. */
export function TaskMenu({
  task,
  busy,
  canRun,
  resumeLimit,
  act,
  edit,
  copy: makeCopy,
}: {
  task: SynthTask;
  busy: boolean;
  /** Whether the scheduler is there to start it. */
  canRun: boolean;
  /** Why nothing more can be active now. */
  resumeLimit: string | null;
  act: (act: TaskAct) => void;
  edit: () => void;
  copy: () => void;
}) {
  const { t, locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const page = taskPageTranslations(locale);
  const [open, setOpen] = useState<"more" | "withdraw" | null>(null);
  const more = useRef<HTMLButtonElement>(null);
  const keep = useRef<HTMLButtonElement>(null);
  if (!task.acts.length) return null;
  const close = (then: () => void) =>
    closeWorkspaceDialogThen(() => setOpen(null), then);
  const can = (name: TaskAct) => task.acts.includes(name);
  return (
    <footer className={TASK_FOOT}>
      <Button variant="outline" onClick={edit}>
        <PencilIcon aria-hidden />
        {t.scheduledTasks.actions.edit}
      </Button>
      <Button ref={more} variant="outline" onClick={() => setOpen("more")}>
        <EllipsisIcon aria-hidden />
        {copy.more}
      </Button>
      <Dialog open={open !== null} onOpenChange={(on) => !on && setOpen(null)}>
        <DialogContent
          returnFocus={more}
          className="overflow-y-auto"
          onOpenAutoFocus={(event) => {
            if (open !== "withdraw") return;
            event.preventDefault();
            keep.current?.focus({ preventScroll: true });
          }}
        >
          <DialogHeader>
            <DialogTitle>
              {open === "withdraw" ? page.withdrawTitle : copy.more}
            </DialogTitle>
          </DialogHeader>
          {open === "withdraw" ? (
            <>
              <DialogDescription asChild>
                <div className="text-foreground space-y-2 text-base wrap-anywhere">
                  <p>{page.withdrawHelp}</p>
                  {task.state === "working" && (
                    <p>{page.stopsWorking(task.synth.name)}</p>
                  )}
                </div>
              </DialogDescription>
              <DialogFooter>
                <Button
                  ref={keep}
                  variant="outline"
                  onClick={() => setOpen(null)}
                >
                  {t.common.cancel}
                </Button>
                <Button
                  variant="destructive"
                  disabled={busy}
                  onClick={() => close(() => act("withdraw"))}
                >
                  {page.withdraw}
                </Button>
              </DialogFooter>
            </>
          ) : (
            <div className="grid gap-1">
              {can("run") && canRun && (
                <MenuAction
                  icon={PlayIcon}
                  label={copy.runNow}
                  hint={
                    task.schedule_type === "once" ? undefined : copy.runNowHint
                  }
                  disabled={busy}
                  onClick={() => close(() => act("run"))}
                />
              )}
              {can("pause") && (
                <MenuAction
                  icon={PauseIcon}
                  label={t.scheduledTasks.actions.pause}
                  hint={copy.pausedDetail}
                  disabled={busy}
                  onClick={() => close(() => act("pause"))}
                />
              )}
              {can("resume") && (
                <MenuAction
                  icon={PlayIcon}
                  label={t.scheduledTasks.actions.resume}
                  hint={resumeLimit ?? undefined}
                  disabled={busy || !!resumeLimit}
                  onClick={() => close(() => act("resume"))}
                />
              )}
              {task.synth.status === "active" && (
                <MenuAction
                  icon={CopyIcon}
                  label={copy.makeCopy}
                  hint={copy.copyHint}
                  onClick={() => close(makeCopy)}
                />
              )}
              <div className="border-t pt-1">
                <MenuAction
                  icon={XIcon}
                  label={page.withdrawAction}
                  destructive
                  disabled={busy}
                  onClick={() => {
                    setOpen("withdraw");
                    requestAnimationFrame(() =>
                      keep.current?.focus({ preventScroll: true }),
                    );
                  }}
                />
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </footer>
  );
}
