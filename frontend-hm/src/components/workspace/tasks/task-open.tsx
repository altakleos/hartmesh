"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState, type RefObject } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Switch } from "@/components/ui/switch";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { getSharing, type SynthView } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import type { Locale } from "@/core/i18n";
import { useI18n } from "@/core/i18n/hooks";
import { taskPageTranslations } from "@/core/i18n/locales/task-page";
import { usePeople } from "@/core/people/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import {
  turnSwitch,
  type SwitchOf,
  type SynthTask,
} from "@/core/synth-tasks/api";

/** The switch with its title and what it means now; without `turn` only the latter. */
export function SwitchRow({
  id,
  lines,
  open,
  turn,
  control,
}: {
  /** Names the element with the lines. */
  id: string;
  lines: string[];
  open: boolean;
  turn?: (open: boolean) => void;
  control?: RefObject<HTMLButtonElement | null>;
}) {
  const { locale } = useI18n();
  const own = useId();
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-3 text-sm wrap-anywhere">
      {/* With large text the switch goes below, so that no word is broken. */}
      <div className="min-w-0 flex-[1_1_12rem]">
        {turn && (
          <label
            id={`${own}-title`}
            htmlFor={own}
            className="text-base font-semibold"
          >
            {taskPageTranslations(locale).open.switch}
          </label>
        )}
        <div id={id} className="text-muted-foreground">
          {lines.map((line) => (
            <p key={line}>{line}</p>
          ))}
        </div>
      </div>
      {turn && (
        // A block of its own: the switch's hidden field lies over it, not beside the box.
        <div className="relative shrink-0">
          <Switch
            ref={control}
            id={own}
            aria-labelledby={`${own}-title`}
            aria-describedby={id}
            checked={open}
            onCheckedChange={turn}
          />
        </div>
      )}
    </div>
  );
}

/** Who can use the synth today besides the reader, as a sentence; none until that is known. */
function useToday(synth: Pick<SynthView, "id">) {
  const { user } = useAuth();
  const { locale } = useI18n();
  const copy = taskPageTranslations(locale).open;
  const sharing = useQuery({
    queryKey: ["agent-instances", user?.id, synth.id, "who-can-open"],
    queryFn: ({ signal }) => getSharing(synth.id, signal),
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  const ids = sharing.data
    ? [
        sharing.data.owner_id ?? "",
        ...sharing.data.people.map((entry) => entry.user_id),
      ].filter((id) => id && id !== user?.id)
    : [];
  const people = [...usePeople(ids).values()];
  if (!sharing.data || people.some(({ status }) => status === "loading"))
    return null;
  // Whoever could not be looked up is counted, and somebody whose account is off is not.
  const there = people.filter(
    ({ status, person }) => status === "error" || person?.active,
  );
  if (!there.length) return copy.nobody;
  if (there.length > 3 || there.some(({ person }) => !person))
    return copy.people(there.length);
  const names = there.map(({ person }) => {
    const name = person!.name?.trim();
    return name?.length ? name : person!.email;
  });
  return copy.names(new Intl.ListFormat(locale).format(names));
}

/** Asks before a task is there for more people than whoever gave it. */
export function AskToOpen({
  synth,
  returnFocus,
  close,
  confirm,
}: {
  synth: Pick<SynthView, "id" | "name">;
  returnFocus: RefObject<HTMLElement | null>;
  close: () => void;
  confirm: () => void;
}) {
  const { t, locale } = useI18n();
  const copy = taskPageTranslations(locale).open;
  const today = useToday(synth);
  const keep = useRef<HTMLButtonElement>(null);
  return (
    <Dialog open onOpenChange={(on) => !on && close()}>
      <DialogContent
        returnFocus={returnFocus}
        className="overflow-y-auto"
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          keep.current?.focus({ preventScroll: true });
        }}
      >
        <DialogHeader>
          <DialogTitle>{copy.title}</DialogTitle>
        </DialogHeader>
        <DialogDescription className="text-foreground text-base wrap-anywhere">
          {[copy.meaning(synth.name), today]
            .filter(Boolean)
            .join(locale === "zh-CN" ? "" : " ")}
        </DialogDescription>
        <DialogFooter>
          <Button ref={keep} type="button" variant="outline" onClick={close}>
            {t.common.cancel}
          </Button>
          <Button
            type="button"
            className="h-auto shrink whitespace-normal"
            onClick={confirm}
          >
            {copy.switch}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** What the server says about who can open a task. */
type Openness = Pick<SynthTask, "open_to_everyone" | "mine">;

/** For the line under a task's name; nothing where it is not known or goes without saying. */
export function openness(task: Openness, locale: Locale) {
  const { opens } = taskPageTranslations(locale);
  return task.open_to_everyone
    ? opens.everyone
    : task.open_to_everyone === false && task.mine
      ? opens.onlyYou
      : null;
}

/** Who else can open it, for whoever has the task in hand, and nothing for others. */
export function TaskSwitch({
  task,
  ...props
}: {
  target: SwitchOf;
  synth: Pick<SynthView, "id" | "name">;
  task: Openness;
}) {
  const { user } = useAuth();
  return typeof task.open_to_everyone === "boolean" &&
    task.mine &&
    hasCeiling(user?.permissions, "agents:write") ? (
    <SavedSwitch {...props} open={task.open_to_everyone} />
  ) : null;
}

function SavedSwitch({
  target,
  synth,
  open,
}: {
  target: SwitchOf;
  synth: Pick<SynthView, "id" | "name">;
  open: boolean;
}) {
  const { t, locale } = useI18n();
  const copy = taskPageTranslations(locale).open;
  const client = useQueryClient();
  const capture = useSpaceActionSignal();
  const id = useId();
  const control = useRef<HTMLButtonElement>(null);
  const busy = useRef(false);
  const [asking, setAsking] = useState(false);
  const [failed, setFailed] = useState(false);
  const [heard, setHeard] = useState("");
  // Until the task was read again it stands as it was sent.
  const [sent, setSent] = useState<boolean>();
  const now = sent ?? open;
  const line = (on: boolean) => (on ? copy.everyone(synth.name) : copy.onlyYou);
  async function send(next: boolean) {
    if (busy.current) return;
    busy.current = true;
    const signal = capture();
    setFailed(false);
    setHeard("");
    setSent(next);
    const done = await turnSwitch(target, next, signal).then(
      () => true,
      () => false,
    );
    if (!signal.aborted)
      await Promise.all(
        ["synth-tasks", "scheduled-tasks", "agent-work", "attention"].map(
          (key) => client.invalidateQueries({ queryKey: [key] }),
        ),
      );
    busy.current = false;
    if (signal.aborted) return;
    setSent(undefined);
    setFailed(!done);
    if (done) setHeard(line(next));
  }
  return (
    <div className="border-t pt-4">
      <SwitchRow
        id={id}
        lines={[line(now)]}
        open={now}
        turn={(next) => (next ? setAsking(true) : void send(false))}
        control={control}
      />
      {failed && (
        <p role="alert" className="text-destructive mt-2 text-sm">
          {t.agentInstances.operationError}
        </p>
      )}
      <p role="status" className="sr-only">
        {heard}
      </p>
      {asking && (
        <AskToOpen
          synth={synth}
          returnFocus={control}
          close={() => setAsking(false)}
          confirm={() => {
            setAsking(false);
            void send(true);
          }}
        />
      )}
    </div>
  );
}
