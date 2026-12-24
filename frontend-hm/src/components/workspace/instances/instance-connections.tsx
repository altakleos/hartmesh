"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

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
import { ServiceTile } from "@/components/workspace/connections/parts";
import {
  ChoiceMark,
  ServiceChoiceFields,
} from "@/components/workspace/connections/service-choice";
import { usePersonName } from "@/components/workspace/person-name";
import { LowRow } from "@/components/workspace/settings/low-row";
import { InstanceApiError } from "@/core/agent-instances/api";
import {
  activeConnectionNames,
  activeConnections,
  heldChoice,
  isManaged,
  setConnection,
  useInstanceConnections,
  usePersonalGrants,
  type ConnectionList,
  type ManagedConnection,
} from "@/core/agent-instances/connections";
import { dateText } from "@/core/agent-instances/dates";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { synthRefusal } from "@/core/agent-instances/refusals";
import type { SynthView } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  choiceName,
  entryText,
  fill,
  fillEntry,
} from "@/core/connections/presentation";
import type { ServiceChoice } from "@/core/connections/types";
import { useI18n } from "@/core/i18n/hooks";
import { usePeople } from "@/core/people/hooks";

import {
  ChangeSynthChoice,
  useChoiceRefusal,
  useCompanyLimit,
} from "./service-choice";

type Synth = Pick<
  SynthView,
  | "id"
  | "name"
  | "generation"
  | "access"
  | "status"
  | "sharing"
  | "shared_count"
  | "owner_id"
>;

/** What the synth can reach for the person who writes here. */
export function ConnectionDisclosure({
  instance,
}: {
  instance: { id: string; name: string; generation: number; access?: string };
}) {
  const { t } = useI18n();
  const { data } = useInstanceConnections(instance, true);
  const own = usePersonalGrants(instance, true);
  const names = [
    ...activeConnectionNames(data?.connections ?? []),
    ...own.rows
      .filter((item) => item.granted && item.state === "connected")
      .map((item) =>
        fill(t.connections.synth.activeOwn, { service: item.name }),
      ),
  ];
  const [open, setOpen] = useState(false);
  if (!names.length) return null;
  const copy = t.agentInstances.connections;
  return (
    <>
      <button
        type="button"
        className="control-target block max-w-full text-left text-sm wrap-anywhere underline underline-offset-2"
        onClick={() => setOpen(true)}
      >
        {copy.active(instance.name, names.join(", "))}
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{copy.heading}</DialogTitle>
            <DialogDescription>
              {copy.disclosure(instance.name)}
            </DialogDescription>
          </DialogHeader>
        </DialogContent>
      </Dialog>
    </>
  );
}

/** One line, for a person the synth is shared with. */
export function ConnectionsReadOnly({ instance }: { instance: Synth }) {
  const { t, locale } = useI18n();
  const language = locale === "zh-CN" ? "zh" : "en";
  const copy = t.synths.connections;
  const { data, query } = useInstanceConnections(instance);
  const owner = usePersonName(instance.owner_id ?? "", true);
  if (query.isPending) return <p role="status">{t.common.loading}</p>;
  if (!data)
    return <p role="alert">{t.agentInstances.connections.loadFailed}</p>;
  const names = activeConnections(data.connections)
    .map((row) => {
      const service = row.service_name ?? row.name;
      const choice = choiceName(row.choices, heldChoice(row), language, {
        service,
        product: t.pages.appName,
      });
      return choice
        ? fill(t.connections.company.choice.named, { service, choice })
        : service;
    })
    .join(", ");
  return (
    <p>
      {!names
        ? copy.companyNone(instance.name)
        : instance.owner_id === null
          ? copy.companyReadOnlyOwnerless(instance.name, names)
          : copy.companyReadOnly(instance.name, owner ?? "…", names)}
    </p>
  );
}

export function OwnerConnections({
  instance,
  disabled = false,
}: {
  instance: Synth;
  disabled?: boolean;
}) {
  const access = useInstanceConnections(instance);
  return (
    <ConnectionControls
      key={access.scope}
      instance={instance}
      disabled={disabled}
      access={access}
    />
  );
}
function ConnectionControls({
  instance,
  disabled,
  access,
}: {
  instance: Synth;
  disabled: boolean;
  access: ReturnType<typeof useInstanceConnections>;
}) {
  const { t, locale } = useI18n();
  const copy = t.agentInstances.connections;
  const reasons = { ...copy.reasons, ...t.connections.signIn.state };
  const { user } = useAuth();
  const client = useQueryClient();
  const { query } = access;
  // A list that was read stays when it cannot be read again, unless this
  // person may no longer see it.
  const denied =
    query.error instanceof InstanceApiError &&
    [403, 404].includes(query.error.status);
  const list = denied ? undefined : query.data;
  const items = list?.connections.filter(isManaged) ?? [];
  const people = usePeople(
    items.flatMap(({ given_by }) =>
      given_by && given_by !== user?.id ? [given_by] : [],
    ),
  );
  // The connection somebody is about to switch on, and what the synth may do with it.
  const [choice, setChoice] = useState<ManagedConnection | null>(null);
  const [allowed, setAllowed] = useState<ServiceChoice>("without");
  // The connection whose choice is being changed.
  const [limiting, setLimiting] = useState<ManagedConnection | null>(null);
  const limit = useCompanyLimit();
  const refused = useChoiceRefusal(instance.name);
  const [changing, setChanging] = useState<string | null>(null);
  const [error, setError] = useState<{ id: string; text: string }>();
  // The switch that was pressed, and the sentence that stands in for its row.
  const opener = useRef<HTMLButtonElement>(null);
  const farewell = useRef<HTMLParagraphElement>(null);
  // The connection whose Details are open, and the link that opened them.
  const [shownId, setShownId] = useState<string | null>(null);
  const shown = items.find((row) => row.id === shownId && row.given);
  if (shownId && !shown) setShownId(null);
  const detailsLink = useRef<HTMLButtonElement>(null);
  const detailsRow = useRef<HTMLElement>(null);
  const intro = useRef<HTMLParagraphElement>(null);
  const detailsReturn = {
    // A connection switched off elsewhere takes the link with it, and its
    // switch can be gone or disabled too.
    get current() {
      if (detailsLink.current?.isConnected) return detailsLink.current;
      const flip =
        detailsRow.current?.querySelector<HTMLButtonElement>('[role="switch"]');
      return flip?.isConnected && !flip.disabled ? flip : intro.current;
    },
  };
  const gone = !!error && !items.some(({ id }) => id === error.id);
  useLayoutEffect(() => {
    if (gone && document.activeElement?.contains(farewell.current))
      farewell.current?.focus();
  }, [gone]);
  const owner = useRef<AbortController | null>(null);
  useLayoutEffect(() => () => owner.current?.abort(), []);
  const canWrite =
    !disabled &&
    !!user &&
    hasCeiling(user.permissions, "agents:write") &&
    instance.access === "owner";
  const selected = choice && items.find((row) => row.id === choice.id);
  const unchanged =
    !!selected && JSON.stringify(selected) === JSON.stringify(choice);
  const chosen = choice?.service_name ?? choice?.name ?? "";
  const language = locale === "zh-CN" ? "zh" : "en";
  /** What is said before a connection is switched on, and again in its Details. */
  function terms(row: ManagedConnection, asked?: ReactNode) {
    // What the row leaves out stands first.
    const about = [
      row.service_name ? "" : row.host,
      row.service_name
        ? entryText(row.service_description, language)
        : row.description,
      row.limited
        ? fillEntry(
            entryText(row.limit_note, language) ?? t.connections.limit.company,
            { service: row.service_name ?? row.name, product: t.pages.appName },
          )
        : "",
      row.account_label && user?.system_role === "admin"
        ? fill(t.connections.agent.account, { account: row.account_label })
        : "",
    ].filter(Boolean);
    return (
      <>
        {about.length > 0 && (
          <div className="text-muted-foreground space-y-1 text-sm">
            {about.map((said) => (
              <p key={said}>{said}</p>
            ))}
          </div>
        )}
        {asked}
        <DialogDescription className="text-foreground text-base">
          {copy.giveScope(instance.name)}
        </DialogDescription>
        <p>{copy.giveData(instance.name)}</p>
        <p>{copy.giveAccount}</p>
        <p>{copy.brief(instance.name)}</p>
        {instance.sharing === "shared" && (
          <p>{copy.members(instance.shared_count + 1, instance.name)}</p>
        )}
      </>
    );
  }
  /** "Switched on by {person} on {date}", as far as both are known. */
  function switchedOn(row: ManagedConnection) {
    const date = row.given_at ? dateText(row.given_at, locale) : null;
    const person = row.given_by ? people.get(row.given_by)?.person : null;
    const by =
      row.given_by && row.given_by === user?.id
        ? t.people.youInline
        : person?.active
          ? person.name?.trim()
            ? person.name.trim()
            : person.email
          : null;
    return date && (by ? copy.givenBy(by, date) : copy.givenOn(date));
  }
  async function change(row: ManagedConnection, give: boolean) {
    if (!canWrite || owner.current || (give && (!row.can_give || !unchanged)))
      return;
    const request = new AbortController();
    owner.current = request;
    setChanging(row.id);
    setError(undefined);
    const named = give && row.choices ? allowed : undefined;
    try {
      await setConnection(instance.id, row.id, give, request.signal, named);
      // A read that began before the change may still bring the old rows.
      await client.cancelQueries({ queryKey: access.key });
      if (!request.signal.aborted)
        // The read that follows brings the server's own time.
        client.setQueryData<ConnectionList>(
          access.key,
          (known) =>
            known && {
              ...known,
              connections: known.connections.map((item) =>
                isManaged(item) && item.id === row.id
                  ? {
                      ...item,
                      given: give,
                      given_by: give ? (user?.id ?? null) : null,
                      given_at: give ? new Date().toISOString() : null,
                      ...(item.choices && { choice: named ?? null }),
                    }
                  : item,
              ),
            },
        );
    } catch (failure) {
      if (!request.signal.aborted)
        setError({
          id: row.id,
          text:
            (named &&
            failure instanceof InstanceApiError &&
            (failure.reason === "company-choice" ||
              failure.reason === "no-choice")
              ? refused(row.service_name ?? row.name, failure)
              : null) ??
            (failure instanceof InstanceApiError
              ? synthRefusal(t, failure.reason, {
                  name: instance.name,
                  isOwner: true,
                  owner: t.people.you,
                })
              : null) ??
            copy.writeFailed,
        });
    } finally {
      if (!request.signal.aborted) {
        setChoice(null);
        setChanging(null);
        owner.current = null;
        void query.refetch();
        void client.invalidateQueries({ queryKey: ["mcpConfig"] });
      }
    }
  }
  return (
    <div className="space-y-3">
      <p ref={intro} tabIndex={-1}>
        {copy.intro(instance.name)}
      </p>
      {query.isPending && <p role="status">{t.common.loading}</p>}
      {query.isError && (
        <p role="alert">
          {copy.loadFailed}{" "}
          <Button variant="outline" onClick={() => void query.refetch()}>
            {t.agentInstances.refresh}
          </Button>
        </p>
      )}
      {!list ? null : !items.length ? (
        <p>{copy.empty}</p>
      ) : (
        <>
          {items.some((row) => row.given) && (
            <p>{copy.disclosure(instance.name)}</p>
          )}
          <ul>
            {items.map((row) => {
              const name = row.service_name ?? row.name;
              const why =
                row.reason === "agent-credential" &&
                user?.system_role !== "admin"
                  ? copy.credentialReserved
                  : row.reason && Object.hasOwn(reasons, row.reason)
                    ? reasons[row.reason]
                    : copy.unsupported;
              const reason =
                row.reason &&
                (typeof why === "function" ? why(instance.name) : why);
              // Without a service's name, only the host tells what is reached.
              const host = row.service_name ? "" : row.host;
              const state = row.given
                ? switchedOn(row)
                : (reason ?? (host ? null : copy.off));
              return (
                <LowRow
                  key={row.id}
                  name={name}
                  picture={
                    <ServiceTile
                      name={name}
                      picture={row.picture}
                      glyph={row.glyph}
                    />
                  }
                  mark={
                    <ChoiceMark>
                      {row.given
                        ? choiceName(row.choices, heldChoice(row), language, {
                            service: name,
                            product: t.pages.appName,
                          })
                        : undefined}
                    </ChoiceMark>
                  }
                  state={[host, state].filter(Boolean).join(" · ")}
                  linkSubject={name}
                  separator={locale === "zh-CN" ? "：" : ": "}
                  links={
                    row.given
                      ? [
                          {
                            label: t.connections.sheets.details,
                            onClick: (button) => {
                              detailsLink.current = button;
                              detailsRow.current = button.closest("li");
                              setShownId(row.id);
                            },
                          },
                          ...(row.choices && canWrite
                            ? [
                                {
                                  label: t.connections.synth.choice.change,
                                  onClick: (button: HTMLButtonElement) => {
                                    if (changing !== null) return;
                                    detailsLink.current = button;
                                    detailsRow.current = button.closest("li");
                                    setError(undefined);
                                    setLimiting(row);
                                  },
                                },
                              ]
                            : []),
                        ]
                      : []
                  }
                  control={
                    <Switch
                      aria-label={name}
                      checked={row.given}
                      disabled={!canWrite || (!row.given && !row.can_give)}
                      aria-disabled={changing !== null}
                      onClick={(event) => {
                        opener.current = event.currentTarget;
                        // WebKit leaves the focus elsewhere when a button is pressed.
                        event.currentTarget.focus({ preventScroll: true });
                      }}
                      onCheckedChange={(give) => {
                        if (changing !== null) return;
                        setError(undefined);
                        if (give) {
                          setAllowed("without");
                          setChoice(row);
                        } else void change(row, false);
                      }}
                    />
                  }
                  warning={row.given && reason}
                  refusal={error?.id === row.id && error.text}
                />
              );
            })}
          </ul>
        </>
      )}
      {gone && (
        <p
          ref={farewell}
          tabIndex={-1}
          role="alert"
          className="text-bad text-sm"
        >
          {error.text}
        </p>
      )}
      <Dialog
        open={choice !== null}
        onOpenChange={(open) => {
          if (!open && !changing) setChoice(null);
        }}
      >
        <DialogContent
          className="max-h-[85dvh] overflow-y-auto [overflow-wrap:anywhere]"
          returnFocus={opener}
          onCloseAutoFocus={(event) => {
            if (opener.current?.isConnected) return;
            event.preventDefault();
            farewell.current?.focus();
          }}
        >
          {/* A long name in large text is taller than the window: it scrolls. */}
          <DialogTitle className="static!">
            {copy.giveTitle(instance.name, chosen)}
          </DialogTitle>
          {choice &&
            terms(
              choice,
              choice.choices && (
                <ServiceChoiceFields
                  service={chosen}
                  question={fill(t.connections.company.choice.synth.question, {
                    name: instance.name,
                  })}
                  words={choice.choices}
                  value={allowed}
                  limit={choice.company_choice === "with" ? undefined : limit}
                  onChange={(value) => changing === null && setAllowed(value)}
                />
              ),
            )}
          {!unchanged && <p role="alert">{copy.changed}</p>}
          <DialogFooter>
            <Button
              variant="outline"
              disabled={changing !== null}
              onClick={() => setChoice(null)}
            >
              {t.common.cancel}
            </Button>
            <Button
              disabled={!canWrite || !unchanged || changing !== null}
              onClick={() => {
                if (selected) void change(selected, true);
              }}
            >
              {copy.give}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {limiting?.choices && (
        <ChangeSynthChoice
          instance={instance}
          // As the list has it now, while there is still something to choose.
          row={
            items.find(
              (row) => row.id === limiting.id && row.given && row.choices,
            ) ?? limiting
          }
          words={limiting.choices}
          listKey={access.key}
          returnFocus={detailsReturn}
          onClose={() => setLimiting(null)}
        />
      )}
      <Dialog open={!!shown} onOpenChange={(open) => !open && setShownId(null)}>
        <DialogContent
          className="max-h-[85dvh] overflow-y-auto [overflow-wrap:anywhere]"
          returnFocus={detailsReturn}
        >
          {shown && (
            <>
              <DialogTitle className="static!">
                {shown.service_name ?? shown.name}
              </DialogTitle>
              {terms(shown)}
              <p>{switchedOn(shown)}</p>
              <DialogFooter>
                <Button onClick={() => setShownId(null)}>
                  {t.connections.sheets.done}
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
