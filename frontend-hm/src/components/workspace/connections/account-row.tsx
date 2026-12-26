"use client";
import { useQueryClient } from "@tanstack/react-query";
import { TriangleAlertIcon } from "lucide-react";
import {
  useEffect,
  useEffectEvent,
  useId,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { closeSettingsLayers } from "@/components/workspace/settings/settings-dialog-store";
import { dateText } from "@/core/agent-instances/dates";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  checkConnection,
  chooseForCompany,
  disconnect,
  saveKey,
  signIn,
} from "@/core/connections/api";
import {
  connectionKey,
  readAgain,
  useConnectionAction,
  useConnectionCopy,
  refusal,
} from "@/core/connections/hooks";
import {
  canReconnect,
  choiceName,
  entryText,
  fillEntry,
  signInAgain,
  signInOpen,
  stateText,
  stopsSoon,
  vendorOf,
} from "@/core/connections/presentation";
import type {
  Connection,
  Connections,
  Scope,
  ServiceChoice,
  ServiceChoices,
  ServiceView,
  Unavailability,
} from "@/core/connections/types";
import type { Translations } from "@/core/i18n/locales/types";
import { cn } from "@/lib/utils";

import { LowRow, type LowRowLink } from "../settings/low-row";

import {
  ActionDialog,
  CompanyTerms,
  ChangedMeanwhile,
  CompanyWarning,
  NotTested,
  ServiceLimit,
  ServiceTile,
  WaitingButton,
} from "./parts";
import { ChangeServiceChoice, ChoiceMark } from "./service-choice";
import { ApprovalsSentence } from "./service-notices";

export function stateHelp(
  copy: Translations["connections"],
  row: ServiceView,
  c: Connection,
  admin: boolean,
) {
  if (c.state === "switched-off")
    return admin
      ? copy.state.switchedOffHelpForAdmin
      : copy.state.switchedOffHelp;
  if (c.state === "no-longer-offered")
    return admin
      ? copy.state.noLongerOfferedHelpForAdmin
      : copy.state.noLongerOfferedHelp;
  if (c.state === "app-unavailable")
    return admin ? copy.signIn.keptForAdmin : copy.signIn.kept;
  if (c.state === "private-not-allowed")
    // With the company's own app in use there is no switch to send them to.
    return admin && !c.other_app
      ? copy.signIn.privateForAdmin
      : copy.signIn.private;
  if (c.state !== "needs-reconnect") return "";
  if (c.state_reason === "secret-unreadable" && !admin)
    return copy.state.secretUnreadableHelp;
  if (!signInOpen(row, c.method))
    return refusal(copy, "sign-in-stopped", admin);
  if (c.state_reason === "secret-unreadable")
    return copy.state.secretUnreadableHelpForAdmin;
  if (row.status === "being-set-up" && !admin)
    return refusal(copy, "setup-needed", false);
  if (c.state_reason === "service-moved") return copy.state.serviceMovedHelp;
  if (c.state_reason === "client-replaced")
    return copy.state.clientReplacedHelp;
  if (c.state_reason === "key-refused")
    return copy.state.keyRefusedHelpForAdmin;
  return copy.state.needsReconnectHelp;
}

/** Whom to ask at a connection that stops, where nobody can sign in again now. */
function whomToAsk(
  copy: Translations["connections"],
  row: ServiceView,
  reason: Unavailability,
  admin: boolean,
) {
  if (!signInOpen(row)) return refusal(copy, "sign-in-stopped", admin);
  // What else an installation cannot do now says nothing of this connection.
  if (reason) return refusal(copy, "sign-in-unavailable", admin);
  if (row.status !== "being-set-up") return "";
  return refusal(
    { ...copy, refusals: { ...copy.refusals, ...copy.againRefusals } },
    "setup-needed",
    admin,
  );
}

/** One of the company's connections, as an administrator reads the list of them. */
export function CompanyRow({
  row,
  reason,
  oneAct,
  open,
}: {
  row: ServiceView;
  reason: Unavailability;
  oneAct: boolean;
  /** `connecting` goes straight to the question or the key. */
  open: (button: HTMLButtonElement, connecting: boolean) => void;
}) {
  const { copy, fmt, locale, language, t } = useConnectionCopy(
    row.name,
    vendorOf(row),
  );
  const c = row.company;
  if (c && !("method" in c)) return null;
  const separator = locale === "zh-CN" ? "：" : ": ";
  const method = c?.method ?? row.offered.company;
  const links: LowRowLink[] = [];
  const again = c && signInAgain(row, c, reason);
  const canConnect = signInOpen(row, method);
  if (again)
    links.push({
      label: copy.signIn[again],
      onClick: (button) => open(button, true),
    });
  if (reason !== "no-secret" && (c ? canReconnect(row, c, true) : canConnect))
    links.push({
      label: c
        ? copy.reconnect
        : method === "key"
          ? copy.key.enter
          : copy.connect,
      ...(!c &&
        method === "sign-in" && {
          spoken: copy.company.connect + separator + row.name,
        }),
      held: method === "sign-in" && reason === "no-public-host",
      onClick: (button) => open(button, true),
    });
  if (c)
    links.push({
      label: copy.sheets.details,
      onClick: (button) => open(button, false),
    });
  return (
    <LowRow
      data-service={row.service_id}
      name={row.name}
      picture={
        <ServiceTile name={row.name} picture={row.picture} glyph={row.glyph} />
      }
      state={
        c
          ? c.state !== "connected"
            ? stateText(copy, c.state)
            : stopsSoon(c)
              ? copy.signIn.stops
              : again
                ? copy.signIn.works
                : (c.account_label ?? copy.state.connected)
          : canConnect
            ? copy.sheets.notConnected
            : copy.signIn.state["app-unavailable"]
      }
      mark={
        <>
          <ChoiceMark>
            {choiceName(row.choices, c?.choice, language, {
              service: row.name,
              product: t.pages.appName,
            })}
          </ChoiceMark>
          {oneAct && row.unverified && <NotTested />}
        </>
      }
      linkSubject={row.name}
      separator={separator}
      links={links}
      warning={
        c &&
        (c.state === "needs-reconnect"
          ? fmt(stateHelp(copy, row, c, true))
          : stopsSoon(c) &&
            fmt(
              whomToAsk(copy, row, reason, true) || copy.signIn.stoppingCompany,
            ))
      }
    />
  );
}

/** What needs somebody, with the mark for it. */
function Warning({ children }: { children: ReactNode }) {
  return (
    <div className="border-warn/40 bg-warn-bg flex gap-2 rounded-lg border p-3">
      <TriangleAlertIcon
        className="text-warn mt-0.5 size-4 shrink-0"
        aria-hidden="true"
      />
      <div className="min-w-0 flex-1 space-y-2">{children}</div>
    </div>
  );
}

/**
 * Why signing in again helps, with its button. A refusal takes the sentence's
 * place. It stays there when the button goes, so that it is read out once.
 */
function SignInAgain({
  sentence,
  room,
  label,
  note,
  ask,
  busy,
  opening,
  error,
  button,
  onPress,
}: {
  sentence: string;
  /** The longest refusal shown here after which the button stays. */
  room?: string;
  /** Without it signing in again is of no use any more. */
  label: string | null;
  /** The connection works: this is only something to know. */
  note: boolean;
  /** The connection stops soon. Whom to ask, where the button cannot be. */
  ask?: string;
  busy: boolean;
  opening?: string;
  error: string;
  button: RefObject<HTMLButtonElement | null>;
  onPress: () => void;
}) {
  const stops = ask !== undefined;
  const content = (
    <>
      {stops && !label && <p>{sentence}</p>}
      {/* All stand in one place, so that the button stays under the finger. */}
      {(!!label || error) && (
        <div className="grid *:col-start-1 *:row-start-1">
          {label && <p className={cn(error && "invisible")}>{sentence}</p>}
          {label && room && (
            <p aria-hidden="true" className="invisible">
              {room}
            </p>
          )}
          {error && <p role="alert">{error}</p>}
        </div>
      )}
      {!label && ask && ask !== error && <p>{ask}</p>}
      {label && (
        <WaitingButton
          ref={button}
          variant="outline"
          className="h-auto w-full whitespace-normal"
          busy={busy}
          onPress={onPress}
        >
          {opening ?? label}
        </WaitingButton>
      )}
    </>
  );
  return stops ? (
    <Warning>{content}</Warning>
  ) : (
    <div
      className={cn("space-y-2", note && "bg-accent/50 rounded-lg border p-3")}
    >
      {content}
    </div>
  );
}

/** Changes what everybody may do with the company's account. */
function ChangeCompanyChoice({
  row,
  words,
  connection,
  returnFocus,
  onClose,
}: {
  row: ServiceView;
  words: ServiceChoices;
  connection: Connection;
  returnFocus: RefObject<HTMLElement | null>;
  onClose: () => void;
}) {
  const { copy, fmt, language } = useConnectionCopy(row.name, vendorOf(row));
  const { user } = useAuth();
  const client = useQueryClient();
  const said = copy.company.choice;
  const losing = connection.choice === "with" ? connection.losing : undefined;
  return (
    <ChangeServiceChoice
      title={fmt(said.title)}
      question={said.question}
      service={row.name}
      words={words}
      holds={connection.choice ?? null}
      counts={(value) =>
        value === "with"
          ? said.with
          : [
              said.without,
              losing &&
                (losing === 1
                  ? said.losingOne
                  : fmt(said.losing, { count: losing })),
            ]
              .filter(Boolean)
              .join(language === "zh" ? "" : " ")
      }
      read={() =>
        readAgain(
          client,
          connectionKey(user?.id, user?.system_role),
          (list: Connections) =>
            list.services.find(
              ({ service_id }) => service_id === row.service_id,
            )?.company?.choice,
        )
      }
      save={(choice, signal) =>
        chooseForCompany(row.service_id, choice, signal)
      }
      refused={(failure) =>
        failure?.reason === "no-choice"
          ? fmt(copy.synth.choice.refused["no-choice"])
          : fmt(refusal(copy, failure?.reason, true, failure?.extra))
      }
      returnFocus={returnFocus}
      onClose={onClose}
    />
  );
}

/** The window of one account: a person's own, or the company's. */
export function AccountRow({
  row,
  scope,
  reason,
  admin,
  connecting = false,
  oneAct = false,
  sheet,
  person,
  notify,
}: {
  row: ServiceView;
  scope: Scope;
  reason: Unavailability;
  admin: boolean;
  /** Only the question or the key of a company connection, without its window. */
  connecting?: boolean;
  /** Connecting a service that is off also switches it on. */
  oneAct?: boolean;
  sheet: { close: () => void; opener: RefObject<HTMLElement | null> };
  person: (id: string | null) => string;
  notify: (s: string, focusService?: string) => void;
}) {
  const vendor = vendorOf(row);
  const { copy, fmt, locale, language, t } = useConnectionCopy(
    row.name,
    vendor,
  );
  const { run, busy, error, setError } = useConnectionAction(
    row.name,
    admin,
    vendor,
  );
  const company = scope === "company";
  const [opened] = useState<ServiceView["company"]>(row[scope]);
  // Somebody else can disconnect the company while this window is open. It
  // keeps what it showed until the list says so.
  const c = (row[scope] ?? (company ? opened : null)) as ServiceView["company"];
  const method = c && "method" in c ? c.method : row.offered[scope];
  // Settled as the question opens, so that only what was read is sent.
  const offNow = oneAct && company && !c && row.status === "off";
  const [switches, setSwitches] = useState(offNow);
  /** How often the service has changed under this question. */
  const [said, setSaid] = useState(0);
  const [dialog, setDialog] = useState<
    "company" | "key" | "disconnect" | "choice" | null
  >(connecting ? (method === "key" ? "key" : "company") : null);
  const [choice, setChoice] = useState<ServiceChoice>("without");
  const choiceLink = useRef<HTMLButtonElement>(null);
  const fieldPrefix = useId();
  const primaryAction = useRef<HTMLButtonElement>(null);
  const againAction = useRef<HTMLButtonElement>(null);
  const sheetTitle = useRef<HTMLHeadingElement>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");
  const [done, setDone] = useState("");
  /** Which button the last act was to go to the service with, if it was that. */
  const [leaving, setLeaving] = useState<"again" | "primary" | null>(null);
  const canSignIn = signInOpen(row, method);
  const again = c && "method" in c ? signInAgain(row, c, reason) : null;
  // Another administrator can be first, or the answer was lost on its way.
  const repaired =
    (dialog === "company" || dialog === "key") &&
    !!error &&
    row.company?.state === "connected" &&
    !row.company.other_app;
  // The pressed button can go with what the answer brought.
  const acts = `${c?.state} ${again} ${canSignIn}`;
  const drawn = useRef(acts);
  useEffect(() => {
    if (drawn.current === acts) return;
    drawn.current = acts;
    if (document.activeElement === document.body)
      primaryAction.current?.focus({ preventScroll: true });
  }, [acts]);
  const settled = repaired || (!connecting && !!opened && !row.company);
  const over = company && !busy && (!!done || settled);
  const tell = useEffectEvent(() => {
    notify(
      done ||
        fmt(
          repaired
            ? copy.return.connected
            : refusal(copy, "not-connected", admin),
        ),
      row.service_id,
    );
    closeSettingsLayers(sheet.close);
  });
  useEffect(() => {
    if (!over) return;
    // The list shows a new state one timer later. The focus needs its links.
    const timer = setTimeout(() => tell());
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- an effect event is no dependency
  }, [over]);
  if (c && !("method" in c)) return null;
  /** Puts the answer to an act on this connection into the list. */
  const keep =
    <T,>(next: (answer: T) => ServiceView[Scope]) =>
    (data: Connections, answer: T): Connections => ({
      ...data,
      services: data.services.map((item) => {
        if (item.service_id !== row.service_id) return item;
        const connection = next(answer);
        const count = item.connection_count;
        return {
          ...item,
          [scope]: connection,
          ...(count !== undefined && {
            connection_count: count + +!!connection - +!!item[scope],
          }),
        };
      }),
    });
  // Asked once, with the first connection: signing in again keeps what there is.
  const first =
    company && !c && row.choices
      ? { value: choice, onChange: setChoice }
      : undefined;
  const named = (value: ServiceChoice | null | undefined) =>
    choiceName(row.choices, value, language, {
      service: row.name,
      product: t.pages.appName,
    });
  const keptOnly = reason === "no-secret";
  const canCheck = c?.state === "connected" && !keptOnly;
  const date = dateText(c?.connected_at ?? null, locale);
  /** Says so, and asks again, where the service changed under the question. */
  function moved() {
    if (!oneAct || switches === offNow) return false;
    setSwitches(offNow);
    setError("");
    setSaid((times) => times + 1);
    return true;
  }
  const untested = oneAct && !!row.unverified;
  const alsoOn = switches
    ? fmt(
        row.offered.personal
          ? copy.company.alsoOn
          : copy.company.alsoOnCompanyOnly,
      )
    : "";
  function close() {
    if (connecting) {
      sheet.close();
      return;
    }
    setDialog(null);
    setFields({});
    setError("");
    setSaid(0);
  }
  const changed = said > 0 && (
    <ChangedMeanwhile key={said} text={fmt(copy.company.switchMoved)} />
  );
  function start() {
    if (moved()) return;
    setLeaving(again ? "again" : "primary");
    setMessage("");
    const navigate = (target: string) =>
      closeSettingsLayers(() => window.location.assign(target));
    void run(
      (signal) =>
        signIn(
          row.service_id,
          scope,
          true,
          signal,
          navigate,
          first?.value,
          ...(switches ? ([true] as const) : []),
        ),
      close,
      // Nothing changes here yet, and nothing waits for the next read.
      { update: (data) => data },
    );
  }
  const reconnect = c && canReconnect(row, c, admin);
  const help = c
    ? stateHelp(copy, row, c, admin)
    : keptOnly || method !== "sign-in"
      ? ""
      : canSignIn
        ? copy.connectHelp
        : refusal(copy, "sign-in-stopped", admin);
  const values = { service: row.name, product: t.pages.appName };
  const sharedServices = new Intl.ListFormat(locale).format(
    row.shared?.services ?? [row.name],
  );
  const note = entryText(row.note, language);
  const removalGuidance = fillEntry(
    entryText(row.disconnect_note?.[scope], language) ??
      (method === "key" ? copy.key.staysThere : copy.disconnect.removeThere),
    {
      ...values,
      vendor,
      services: sharedServices,
    },
  );
  // Where only the company has it, no other screen says what the service does.
  const introduces = !c && !row.offered.personal;
  const count = c?.agent_count ?? 0;
  const args = {
    date,
    account: c?.account_label ?? copy.signIn.account,
    person: person(c?.connected_by ?? null),
    count,
  };
  const status =
    c?.state === "connected"
      ? fmt(c.account_label ? copy.row.connectedAs : copy.row.connectedOn, args)
      : c
        ? stateText(copy, c.state)
        : copy.sheets.notConnected;
  const stops = !!c && stopsSoon(c);
  const signInHelp = stops
    ? company
      ? copy.signIn.stoppingCompany
      : copy.signIn.stopping
    : c?.state === "connected"
      ? company
        ? copy.signIn.movedCompany
        : copy.signIn.moved
      : help;
  // The window's own sentence can say the same by now. An open question has it.
  const refused = !dialog && (again || error !== fmt(help, args)) ? error : "";
  const askCompany = () => {
    setMessage("");
    setError("");
    setDialog(method === "key" ? "key" : "company");
  };
  const set = named(c?.choice);
  const [before, after] = copy.company.choice.may.split("{choice}");
  const content = (
    <>
      {row.description && (
        <p className="[overflow-wrap:anywhere]">
          {entryText(row.description, language)}
        </p>
      )}
      {note && (
        <p className="[overflow-wrap:anywhere]">{fillEntry(note, values)}</p>
      )}
      <ServiceLimit row={row} scope={scope} />
      {company && c && (
        <div>
          <p>{fmt(copy.company.connectedBy, args)}</p>
          {c.account_label && <p>{fmt(copy.agent.account, args)}</p>}
          {count > 0 && <p>{t.settings.tools.connection.givenCount(count)}</p>}
        </div>
      )}
      {company && c && row.choices && (
        <div>
          {set && (
            <p>
              {before}
              <strong>{set}</strong>
              {after}
            </p>
          )}
          <button
            ref={choiceLink}
            type="button"
            className="control-target text-primary text-left font-medium underline underline-offset-2"
            onClick={() => {
              setMessage("");
              setError("");
              setDialog("choice");
            }}
          >
            {copy.synth.choice.change}
          </button>
        </div>
      )}
      {c?.state === "needs-reconnect" ? (
        <Warning>
          {help && <p>{fmt(help)}</p>}
          {reconnect && method === "sign-in" && (
            <p>{fmt(copy.reconnectHelp)}</p>
          )}
        </Warning>
      ) : (
        !again && help && <p>{fmt(help, args)}</p>
      )}
      {(!!again || stops || (leaving === "again" && refused)) && (
        <SignInAgain
          sentence={fmt(signInHelp, args)}
          // The company's is refused in its question.
          room={
            company
              ? undefined
              : fmt(refusal(copy, "sign-in-unreachable", admin))
          }
          label={again && copy.signIn[again]}
          note={!!again && c?.state === "connected"}
          ask={stops ? fmt(whomToAsk(copy, row, reason, admin)) : undefined}
          busy={busy}
          opening={
            busy && leaving && !company ? fmt(copy.sheets.opening) : undefined
          }
          error={leaving === "again" ? refused : ""}
          button={againAction}
          onPress={company ? askCompany : start}
        />
      )}
      <div className="flex flex-wrap items-center gap-2">
        {canCheck && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => {
              setMessage("");
              setLeaving(null);
              void run(
                (signal) => checkConnection(row.service_id, scope, signal),
                (result) => {
                  if (result.problem) {
                    setMessage(
                      result.problem === "sign-in-unreachable"
                        ? copy.signIn.checkUnreachable
                        : fmt(copy.checkProblem[result.problem]),
                    );
                  } else if (result.state === "connected") {
                    setMessage(copy.checkOk);
                  }
                },
                {
                  update: keep(({ state }) => ({
                    ...c,
                    state,
                    // The answer gives no reason, and each asks for another act.
                    ...(state === "needs-reconnect" &&
                      c.method === "key" && { state_reason: "key-refused" }),
                  })),
                },
              );
            }}
          >
            {busy && !leaving ? copy.checking : copy.check}
          </Button>
        )}
        {message && <p role="status">{message}</p>}
      </div>
      {!company && c?.state === "connected" && (
        <>
          <ApprovalsSentence row={row} sentence="approvalsWindow" />
          <p>{copy.sheets.useInSynth}</p>
        </>
      )}
      {c && (
        <div className="border-t pt-3">
          <Button
            variant="destructive"
            disabled={busy}
            onClick={() => {
              setError("");
              setDialog("disconnect");
            }}
          >
            {copy.disconnect.button}
          </Button>
        </div>
      )}
      {refused && leaving !== "again" && <p role="alert">{refused}</p>}
    </>
  );
  // Asked from the window, a cancelled question leads back to its button.
  const asker = connecting ? sheet.opener : again ? againAction : primaryAction;
  const questions = (
    <>
      {dialog === "company" && (
        <CompanyWarning
          row={row}
          first={first}
          introduces={introduces}
          returnFocus={asker}
          busy={busy}
          onClose={close}
          onConfirm={start}
          error={error}
          approvals
          notice={changed}
          also={alsoOn}
          untested={untested}
        />
      )}
      {dialog === "choice" && c && row.choices && (
        <ChangeCompanyChoice
          row={row}
          words={row.choices}
          connection={c}
          returnFocus={choiceLink}
          onClose={close}
        />
      )}
      {dialog === "disconnect" && c && (
        <ActionDialog
          title={fmt(copy.disconnect.title)}
          confirm={copy.disconnect.button}
          destructive
          busy={busy}
          onClose={close}
          onConfirm={() =>
            void run(
              (signal) => disconnect(row.service_id, scope, signal),
              ({ revoked }) => {
                const text = [
                  fmt(copy.disconnect.done),
                  revoked === false
                    ? fmt(copy.disconnect.notConfirmed)
                    : revoked === null
                      ? removalGuidance
                      : "",
                ]
                  .filter(Boolean)
                  .join(" ");
                if (company) {
                  setDone(text);
                  return;
                }
                close();
                notify(text, row.service_id);
                closeSettingsLayers(sheet.close);
              },
              { update: keep(() => null) },
            )
          }
        >
          <p>
            {fmt(company ? copy.company.disconnectBody : copy.disconnect.body)}
          </p>
          {company && count > 0 && (
            <p>
              {fmt(
                count === 1
                  ? copy.company.disconnectAgentsOne
                  : copy.company.disconnectAgents,
                args,
              )}
            </p>
          )}
          <p>
            {fmt(
              // A key belongs to the service's own account; nothing cancels it.
              c.can_cancel_at_service && method !== "key"
                ? copy.disconnect.revokes
                : removalGuidance,
            )}
          </p>
          {!company && (
            <ApprovalsSentence row={row} sentence="approvalsDisconnect" />
          )}
          {error && <p role="alert">{error}</p>}
        </ActionDialog>
      )}
      {dialog === "key" && (
        <ActionDialog
          title={fmt(copy.key.title)}
          confirm={copy.key.save}
          busy={busy}
          disabled={!row.key_fields?.length}
          atTitle={!!first}
          returnFocus={asker}
          onClose={close}
          onConfirm={() =>
            !moved() &&
            void run(
              (signal) =>
                saveKey(
                  row.service_id,
                  fields,
                  signal,
                  first?.value,
                  ...(switches ? ([true] as const) : []),
                ),
              () =>
                setDone(
                  [
                    fmt(copy.return.connected),
                    first &&
                      fmt(copy.company.choice.set, {
                        choice: named(first.value) ?? "",
                      }),
                  ]
                    .filter(Boolean)
                    .join(language === "zh" ? "" : " "),
                ),
              { update: keep((saved) => saved) },
            )
          }
        >
          {changed}
          {untested && <NotTested />}
          {introduces && (
            <>
              <p>{entryText(row.description, language)}</p>
              <ServiceLimit row={row} scope="company" />
            </>
          )}
          {row.choices !== undefined && (
            <CompanyTerms row={row} approvals first={first} />
          )}
          <p>{fmt(copy.key.intro)}</p>
          {alsoOn && <p>{alsoOn}</p>}
          {row.key_fields?.map((field) => {
            const hint = entryText(field.help, language);
            const id = `${fieldPrefix}-${field.name}`;
            return (
              <div className="grid gap-1" key={field.name}>
                <label htmlFor={id}>{entryText(field.label, language)}</label>
                <Input
                  id={id}
                  aria-describedby={hint ? `${id}-help` : undefined}
                  type={field.secret ? "password" : "text"}
                  autoComplete={field.secret ? "new-password" : "off"}
                  required
                  maxLength={2000}
                  value={fields[field.name] ?? ""}
                  onChange={(e) =>
                    setFields({ ...fields, [field.name]: e.target.value })
                  }
                />
                {hint && (
                  <p
                    id={`${id}-help`}
                    className="text-muted-foreground [overflow-wrap:anywhere]"
                  >
                    {fillEntry(hint, values)}
                  </p>
                )}
              </div>
            );
          })}
          {error && <p role="alert">{error}</p>}
        </ActionDialog>
      )}
    </>
  );
  if (connecting) return questions;
  const canStart =
    !keptOnly && (company ? reconnect : c ? reconnect : canSignIn);
  return (
    <Dialog open onOpenChange={(open) => !open && sheet.close()}>
      <DialogContent
        // Room for the last buttons, which cover what scrolls.
        className="scroll-pb-20! space-y-1 [overflow-wrap:anywhere] md:max-w-[520px]"
        aria-describedby={undefined}
        returnFocus={sheet.opener}
        onOpenAutoFocus={(event) => {
          // Signing in again leaves this page, so it is not what is focused.
          if (!company && (!c || (canCheck && !again))) return;
          const primary = primaryAction.current;
          // Much stands before the company's buttons: start at the top.
          const action =
            !company && primary && !primary.disabled
              ? primary
              : sheetTitle.current;
          if (!action) return;
          event.preventDefault();
          action.focus();
        }}
      >
        {/* A long name in large text is taller than the window: it scrolls. */}
        <DialogHeader className="static! border-b pb-3">
          <DialogTitle ref={sheetTitle} tabIndex={-1}>
            {row.name}
          </DialogTitle>
        </DialogHeader>
        <div className="min-w-0 space-y-4 text-sm">
          {!company && (
            <div className="flex items-center gap-3">
              <ServiceTile
                name={row.name}
                picture={row.picture}
                glyph={row.glyph}
                large
              />
              <div className="min-w-0">
                <p className="font-semibold">{row.name}</p>
                <p className="text-muted-foreground">{status}</p>
              </div>
            </div>
          )}
          {content}
          {questions}
        </div>
        <DialogFooter>
          {canStart ? (
            <Button
              ref={primaryAction}
              className="w-full md:w-auto"
              disabled={
                busy || (method === "sign-in" && reason === "no-public-host")
              }
              // The company's is asked about first, as from its row.
              onClick={company ? askCompany : start}
            >
              {busy && !company
                ? fmt(copy.sheets.opening)
                : c
                  ? copy.reconnect
                  : copy.connect}
            </Button>
          ) : (
            <Button
              ref={primaryAction}
              className="w-full md:w-auto"
              onClick={sheet.close}
            >
              {copy.sheets.done}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
