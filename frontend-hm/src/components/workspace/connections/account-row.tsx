"use client";
import { TriangleAlertIcon } from "lucide-react";
import {
  useEffect,
  useEffectEvent,
  useId,
  useRef,
  useState,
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
import {
  checkConnection,
  disconnect,
  saveKey,
  signIn,
} from "@/core/connections/api";
import {
  useConnectionAction,
  useConnectionCopy,
  refusal,
} from "@/core/connections/hooks";
import {
  canReconnect,
  entryText,
  fillEntry,
} from "@/core/connections/presentation";
import type {
  Connection,
  Connections,
  Scope,
  ServiceView,
  Unavailability,
} from "@/core/connections/types";
import type { Translations } from "@/core/i18n/locales/types";

import { LowRow, type LowRowLink } from "../settings/low-row";

import {
  ActionDialog,
  CompanyWarning,
  ServiceLimit,
  ServiceTile,
} from "./parts";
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
  if (c.state !== "needs-reconnect") return "";
  if (c.state_reason === "secret-unreadable")
    return admin
      ? copy.state.secretUnreadableHelpForAdmin
      : copy.state.secretUnreadableHelp;
  if (row.status === "being-set-up" && !admin)
    return refusal(copy, "setup-needed", false);
  if (c.state_reason === "service-moved") return copy.state.serviceMovedHelp;
  if (c.state_reason === "client-replaced")
    return copy.state.clientReplacedHelp;
  if (c.state_reason === "key-refused")
    return copy.state.keyRefusedHelpForAdmin;
  return copy.state.needsReconnectHelp;
}
const stateKeys = {
  connected: "connected",
  "needs-reconnect": "needsReconnect",
  "switched-off": "switchedOff",
  "no-longer-offered": "noLongerOffered",
} as const;

/** One of the company's connections, as an administrator reads the list of them. */
export function CompanyRow({
  row,
  reason,
  open,
}: {
  row: ServiceView;
  reason: Unavailability;
  /** `connecting` goes straight to the question or the key. */
  open: (button: HTMLButtonElement, connecting: boolean) => void;
}) {
  const { copy, fmt, locale } = useConnectionCopy(row.name);
  const c = row.company;
  if (c && !("method" in c)) return null;
  const separator = locale === "zh-CN" ? "：" : ": ";
  const method = c?.method ?? row.offered.company;
  const links: LowRowLink[] = [];
  if (reason !== "no-secret" && (!c || canReconnect(row, c, true)))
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
          ? c.state === "connected" && c.account_label
            ? c.account_label
            : copy.state[stateKeys[c.state]]
          : copy.sheets.notConnected
      }
      linkSubject={row.name}
      separator={separator}
      links={links}
      warning={
        c?.state === "needs-reconnect" && fmt(stateHelp(copy, row, c, true))
      }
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
  sheet: { close: () => void; opener: RefObject<HTMLElement | null> };
  person: (id: string | null) => string;
  notify: (s: string, focusService?: string) => void;
}) {
  const { copy, fmt, locale, language, t } = useConnectionCopy(row.name);
  const { run, busy, error, setError } = useConnectionAction(row.name, admin);
  const company = scope === "company";
  const [opened] = useState<ServiceView["company"]>(row[scope]);
  // Somebody else can disconnect the company while this window is open. It
  // keeps what it showed until the list says so.
  const c = (row[scope] ?? (company ? opened : null)) as ServiceView["company"];
  const method = c && "method" in c ? c.method : row.offered[scope];
  const [dialog, setDialog] = useState<"company" | "key" | "disconnect" | null>(
    connecting ? (method === "key" ? "key" : "company") : null,
  );
  const fieldPrefix = useId();
  const primaryAction = useRef<HTMLButtonElement>(null);
  const sheetTitle = useRef<HTMLHeadingElement>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");
  const [done, setDone] = useState("");
  // Another administrator can be first, or the answer was lost on its way.
  const repaired =
    (dialog === "company" || dialog === "key") &&
    !!error &&
    row.company?.state === "connected";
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
    closeSettingsLayers(sheet.close, 1);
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
  const keptOnly = reason === "no-secret";
  const canCheck = c?.state === "connected" && !keptOnly;
  const date = dateText(c?.connected_at ?? null, locale);
  function close() {
    if (connecting) {
      sheet.close();
      return;
    }
    setDialog(null);
    setFields({});
    setError("");
  }
  function start() {
    const navigate = (target: string) =>
      closeSettingsLayers(() => window.location.assign(target));
    void run(
      (signal) => signIn(row.service_id, scope, true, signal, navigate),
      close,
      // Nothing changes here yet, and nothing waits for the next read.
      { update: (data) => data },
    );
  }
  const reconnect = c && canReconnect(row, c, admin);
  const help = c ? stateHelp(copy, row, c, admin) : "";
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
      vendor: row.shared?.vendor ?? row.name,
      services: sharedServices,
    },
  );
  // Where only the company has it, no other screen says what the service does.
  const introduces = !c && !row.offered.personal;
  const count = c?.agent_count ?? 0;
  const args = {
    date,
    account: c?.account_label ?? "",
    person: person(c?.connected_by ?? null),
    count,
  };
  const status =
    c?.state === "connected"
      ? fmt(c.account_label ? copy.row.connectedAs : copy.row.connectedOn, args)
      : c
        ? copy.state[stateKeys[c.state]]
        : copy.sheets.notConnected;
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
      {c?.state === "needs-reconnect" ? (
        <div className="border-warn/40 bg-warn-bg flex gap-2 rounded-lg border p-3">
          <TriangleAlertIcon
            className="text-warn mt-0.5 size-4 shrink-0"
            aria-hidden="true"
          />
          <div className="min-w-0 space-y-2">
            {help && <p>{fmt(help)}</p>}
            {reconnect && method === "sign-in" && (
              <p>{fmt(copy.reconnectHelp)}</p>
            )}
          </div>
        </div>
      ) : (
        help && <p>{fmt(help)}</p>
      )}
      {!c && !keptOnly && method === "sign-in" && (
        <p>{fmt(copy.connectHelp)}</p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {canCheck && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => {
              setMessage("");
              void run(
                (signal) => checkConnection(row.service_id, scope, signal),
                (result) => {
                  if (result.problem) {
                    setMessage(fmt(copy.checkProblem[result.problem]));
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
            {busy ? copy.checking : copy.check}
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
      {error && !dialog && <p role="alert">{error}</p>}
    </>
  );
  // Asked from the window, a cancelled question leads back to its button.
  const asker = connecting ? sheet.opener : primaryAction;
  const questions = (
    <>
      {dialog === "company" && (
        <CompanyWarning
          row={row}
          introduces={introduces}
          returnFocus={asker}
          busy={busy}
          onClose={close}
          onConfirm={start}
          error={error}
          approvals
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
          returnFocus={asker}
          onClose={close}
          onConfirm={() =>
            void run(
              (signal) => saveKey(row.service_id, fields, signal),
              () => setDone(fmt(copy.return.connected)),
              { update: keep((saved) => saved) },
            )
          }
        >
          {introduces && (
            <>
              <p>{entryText(row.description, language)}</p>
              <ServiceLimit row={row} scope="company" />
            </>
          )}
          <p>{fmt(copy.key.intro)}</p>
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
  const canStart = !keptOnly && (company ? reconnect : !c || reconnect);
  return (
    <Dialog open onOpenChange={(open) => !open && sheet.close()}>
      <DialogContent
        // Room for the last buttons, which cover what scrolls.
        className="scroll-pb-20! space-y-1 [overflow-wrap:anywhere] md:max-w-[520px]"
        aria-describedby={undefined}
        returnFocus={sheet.opener}
        onOpenAutoFocus={(event) => {
          if (!company && (!c || canCheck)) return;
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
              onClick={() => {
                setMessage("");
                // The company's is asked about first, as from its row.
                if (!company) start();
                else {
                  setError("");
                  setDialog(method === "key" ? "key" : "company");
                }
              }}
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
