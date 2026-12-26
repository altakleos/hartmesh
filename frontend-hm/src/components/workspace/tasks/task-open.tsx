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
import { useTold, type Page } from "@/core/acts/told";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { getSharing, type SynthView } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import type { Locale } from "@/core/i18n";
import { useI18n } from "@/core/i18n/hooks";
import { taskPageTranslations } from "@/core/i18n/locales/task-page";
import { getPeople, type Person } from "@/core/people/api";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import {
  turnSwitch,
  type SwitchOf,
  type SynthTask,
} from "@/core/synth-tasks/api";
import { isRefused } from "@/core/synth-tasks/refusals";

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
  const read = { retry: false, staleTime: 0, gcTime: 0 } as const;
  const sharing = useQuery({
    ...read,
    queryKey: ["agent-instances", user?.id, synth.id, "who-can-open"],
    queryFn: ({ signal }) => getSharing(synth.id, signal),
  });
  const ids = sharing.data
    ? [
        sharing.data.owner_id ?? "",
        ...sharing.data.people.map((entry) => entry.user_id),
      ].filter((id) => id && id !== user?.id)
    : [];
  // Read anew each time: accounts are turned off and on while a page is open.
  const people = useQuery({
    ...read,
    queryKey: ["people", user?.id, "who-can-open", ids],
    queryFn: async ({ signal }) => {
      const found: Person[] = [];
      for (let from = 0; from < ids.length; from += 50)
        found.push(
          ...(await getPeople(ids.slice(from, from + 50), signal)).users,
        );
      return found;
    },
    enabled: ids.length > 0,
  });
  if (!sharing.data) return null;
  if (!ids.length) return copy.nobody;
  if (people.isFetching) return null;
  if (!people.data) return copy.people(ids.length);
  const there = people.data.filter(({ active }) => active);
  if (!there.length) return copy.nobody;
  if (there.length > 3) return copy.people(there.length);
  const names = there.map((person) => {
    const name = person.name?.trim();
    return name?.length ? name : person.email;
  });
  return copy.names(new Intl.ListFormat(locale).format(names));
}

/** Asks before a task is there for more people than whoever gave it. */
export function AskToOpen({
  synth,
  question = false,
  returnFocus,
  close,
  confirm,
}: {
  synth: Pick<SynthView, "id" | "name">;
  /** Asked at a question of the task, which everyone is then asked. */
  question?: boolean;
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
          <DialogTitle>{question ? copy.askTitle : copy.title}</DialogTitle>
        </DialogHeader>
        <DialogDescription className="text-foreground text-base wrap-anywhere">
          {[(question ? copy.askMeaning : copy.meaning)(synth.name), today]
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
            {question ? copy.ask : copy.switch}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** What the server says about who can open a task. */
type Openness = Pick<SynthTask, "open_to_everyone" | "mine"> & {
  /** Nobody answered, so it counts as open until it was read again. */
  assumed?: boolean;
};

/**
 * For the line under a task's name; nothing where it is not known or goes
 * without saying. It is `stale` while the server cannot be asked: somebody may
 * have opened it since.
 */
export function openness(task: Openness, locale: Locale, stale: boolean) {
  const { opens } = taskPageTranslations(locale);
  return task.open_to_everyone
    ? opens.everyone
    : task.open_to_everyone === false && task.mine && !stale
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
  stale: boolean;
}) {
  const { user } = useAuth();
  return typeof task.open_to_everyone === "boolean" &&
    task.mine &&
    hasCeiling(user?.permissions, "agents:write") ? (
    <SavedSwitch {...props} task={task} />
  ) : null;
}

/**
 * Turns the switch of a stored task, and has every screen say what is stored.
 * `sent` is what was sent until then. `turn` tells whether it was stored.
 */
export function useTurning(
  target: SwitchOf,
  { open_to_everyone, assumed }: Openness,
  stale: boolean,
) {
  const open = !!open_to_everyone;
  const client = useQueryClient();
  const capture = useSpaceActionSignal();
  const busy = useRef(false);
  const [sent, setSent] = useState<boolean>();
  // What the page shows until it was read again is not what the server said.
  const reading = assumed && !stale;
  const its = "task" in target ? target.task : target.work;
  const failure = useTold<true, Page & { open: boolean }>(
    stale ? undefined : { of: its, open },
    { busy: sent !== undefined || reading },
  );
  async function turn(next: boolean) {
    if (busy.current) return false;
    busy.current = true;
    const signal = capture();
    failure.tell(null);
    setSent(next);
    const error: unknown = await turnSwitch(target, next, signal).then(
      () => null,
      (reason: unknown) => reason,
    );
    if (!signal.aborted) {
      // What is stored now; without an answer it may be open. Reading it again
      // corrects this, and where that fails it goes on standing.
      const known = !error ? next : isRefused(error) ? open : true;
      for (const queryKey of [["synth-tasks"], ["agent-work"]]) {
        await client.cancelQueries({ queryKey });
        client.setQueriesData<unknown>({ queryKey }, (read: unknown) => {
          const one = read as
            | { id?: string; task?: { id?: string } }
            | null
            | undefined;
          return one?.id === its || one?.task?.id === its
            ? {
                ...one,
                open_to_everyone: known,
                assumed: !!error && !isRefused(error),
              }
            : read;
        });
      }
      await Promise.all(
        ["synth-tasks", "scheduled-tasks", "agent-work", "attention"].map(
          (key) => client.invalidateQueries({ queryKey: [key] }),
        ),
      );
    }
    busy.current = false;
    if (signal.aborted) return false;
    setSent(undefined);
    if (error)
      failure.tell({
        of: its,
        lost: !isRefused(error),
        wished: (page) => page.open === next,
        said: true,
      });
    return !error;
  }
  return { sent, failed: !!failure.said && !reading, turn };
}

/** At a question of a closed task: asks the giver, and then everyone. */
export function AskEveryone({
  button,
  synth,
  sending,
  disabled,
  ask,
}: {
  button: RefObject<HTMLButtonElement | null>;
  synth: Pick<SynthView, "id" | "name">;
  sending: boolean;
  disabled: boolean;
  ask: () => void;
}) {
  const { locale } = useI18n();
  const [asking, setAsking] = useState(false);
  return (
    <>
      <Button
        ref={button}
        type="button"
        variant="outline"
        className="aria-disabled:bg-muted aria-disabled:text-muted-foreground h-auto min-w-0 flex-auto px-2 font-semibold whitespace-normal aria-disabled:cursor-not-allowed md:flex-none md:px-4"
        aria-busy={sending}
        // Not `disabled`: the dialog gives the focus back while this is sent.
        aria-disabled={disabled || sending}
        onClick={disabled || sending ? undefined : () => setAsking(true)}
      >
        {taskPageTranslations(locale).open.ask}
      </Button>
      {asking && (
        <AskToOpen
          question
          synth={synth}
          returnFocus={button}
          close={() => setAsking(false)}
          confirm={() => {
            setAsking(false);
            ask();
          }}
        />
      )}
    </>
  );
}

function SavedSwitch({
  target,
  synth,
  task,
  stale,
}: {
  target: SwitchOf;
  synth: Pick<SynthView, "id" | "name">;
  task: Openness;
  stale: boolean;
}) {
  const { t, locale } = useI18n();
  const copy = taskPageTranslations(locale).open;
  const id = useId();
  const control = useRef<HTMLButtonElement>(null);
  const [asking, setAsking] = useState(false);
  const [heard, setHeard] = useState("");
  const { sent, failed, turn } = useTurning(target, task, stale);
  const open = !!task.open_to_everyone;
  const now = sent === true || open;
  const line = (on: boolean) => (on ? copy.everyone(synth.name) : copy.onlyYou);
  async function send(next: boolean) {
    setHeard("");
    if (await turn(next)) setHeard(line(next));
  }
  return (
    <div className="border-t pt-4" aria-busy={sent !== undefined}>
      <SwitchRow
        id={id}
        lines={now || !stale ? [line(now)] : []}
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
