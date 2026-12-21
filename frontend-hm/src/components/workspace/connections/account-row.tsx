"use client";
import { TriangleAlertIcon } from "lucide-react";
import { useId, useRef, useState, type RefObject } from "react";

import { Badge } from "@/components/ui/badge";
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
  Scope,
  ServiceView,
  Unavailability,
} from "@/core/connections/types";
import type { Translations } from "@/core/i18n/locales/types";

import {
  ActionDialog,
  CompanyWarning,
  ServiceLimit,
  ServiceName,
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
export function AccountRow({
  row,
  scope,
  reason,
  admin,
  sheet,
  person,
  notify,
}: {
  row: ServiceView;
  scope: Scope;
  reason: Unavailability;
  admin: boolean;
  sheet?: { close: () => void; opener: RefObject<HTMLElement | null> };
  person: (id: string | null) => string;
  notify: (s: string, focusService?: string) => void;
}) {
  const { copy, fmt, locale, language, t } = useConnectionCopy(row.name);
  const { run, busy, error, setError } = useConnectionAction(row.name, admin);
  const [dialog, setDialog] = useState<"company" | "key" | "disconnect" | null>(
    null,
  );
  const fieldPrefix = useId();
  const primaryAction = useRef<HTMLButtonElement>(null);
  const sheetTitle = useRef<HTMLHeadingElement>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");
  const c = row[scope];
  if (c && !("method" in c)) return null;
  const method = c?.method ?? row.offered[scope];
  const keptOnly = reason === "no-secret";
  const canCheck = c?.state === "connected" && !keptOnly;
  const date = dateText(c?.connected_at ?? null, locale);
  function close() {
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
    );
  }
  function connect() {
    setError("");
    setMessage("");
    if (method === "key") {
      setFields({});
      setDialog("key");
    } else if (scope === "company") {
      setDialog("company");
    } else start();
  }
  const reconnect = c && canReconnect(row, c, admin);
  const help = c ? stateHelp(copy, row, c, admin) : "";
  const connectHelp = c ? copy.reconnectHelp : copy.connectHelp;
  const values = { service: row.name, product: t.pages.appName };
  const sharedServices = new Intl.ListFormat(locale).format(
    row.shared?.services ?? [row.name],
  );
  const note = entryText(row.note, language);
  const removalGuidance = fillEntry(
    entryText(row.disconnect_note?.[scope], language) ??
      copy.disconnect.removeThere,
    {
      ...values,
      vendor: row.shared?.vendor ?? row.name,
      services: sharedServices,
    },
  );
  const label = c
    ? copy.reconnect
    : method === "key"
      ? copy.key.enter
      : scope === "company"
        ? copy.company.connect
        : copy.connect;
  const count = c?.agent_count ?? 0;
  const args = {
    date,
    account: c?.account_label ?? "",
    person: person(c?.connected_by ?? null),
    count,
  };
  const connectionDate =
    c?.state === "connected"
      ? fmt(c.account_label ? copy.row.connectedAs : copy.row.connectedOn, args)
      : null;
  const content = (
    <>
      {!sheet && (
        <div className="flex flex-wrap items-center gap-2">
          <ServiceName row={row} />
          {c ? (
            <Badge
              variant={
                c.state === "connected"
                  ? "secondary"
                  : c.state === "needs-reconnect"
                    ? "destructive"
                    : "outline"
              }
            >
              {copy.state[stateKeys[c.state]]}
            </Badge>
          ) : (
            <span className="text-muted-foreground">
              {copy.sheets.notConnected}
            </span>
          )}
        </div>
      )}
      {row.description && (
        <p className="[overflow-wrap:anywhere]">
          {entryText(row.description, language)}
        </p>
      )}
      {sheet && note && (
        <p className="[overflow-wrap:anywhere]">{fillEntry(note, values)}</p>
      )}
      <ServiceLimit row={row} scope={scope} />
      {!sheet && c?.state === "connected" && (
        <>
          {scope === "personal" ? (
            <p>
              {fmt(
                c.account_label ? copy.row.connectedAs : copy.row.connectedOn,
                args,
              )}
            </p>
          ) : (
            <>
              <p>{fmt(copy.company.connectedBy, args)}</p>
              {c.account_label && <p>{fmt(copy.agent.account, args)}</p>}
              <p>{t.settings.tools.connection.givenCount(count)}</p>
            </>
          )}
        </>
      )}
      {sheet && c?.state === "needs-reconnect" ? (
        <div className="border-warn/40 bg-warn-bg flex gap-2 rounded-lg border p-3">
          <TriangleAlertIcon
            className="text-warn mt-0.5 size-4 shrink-0"
            aria-hidden="true"
          />
          <div className="min-w-0 space-y-2">
            {help && <p>{fmt(help)}</p>}
            {reconnect && <p>{fmt(copy.reconnectHelp)}</p>}
          </div>
        </div>
      ) : (
        help && <p>{fmt(help)}</p>
      )}
      {sheet && !c && !keptOnly && method === "sign-in" && (
        <p>{fmt(copy.connectHelp)}</p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {!sheet && !keptOnly && (!c || reconnect) && (
          <Button
            size="sm"
            disabled={
              busy || (method === "sign-in" && reason === "no-public-host")
            }
            title={method === "sign-in" ? fmt(connectHelp) : undefined}
            onClick={connect}
          >
            {busy ? t.common.loading : label}
          </Button>
        )}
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
              );
            }}
          >
            {busy ? copy.checking : copy.check}
          </Button>
        )}
        {!sheet && c && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => {
              setError("");
              setDialog("disconnect");
            }}
          >
            {copy.disconnect.button}
          </Button>
        )}
        {sheet && message && <p role="status">{message}</p>}
      </div>
      {!sheet && message && <p role="status">{message}</p>}
      {sheet && scope === "personal" && c?.state === "connected" && (
        <ApprovalsSentence row={row} sentence="approvalsWindow" />
      )}
      {sheet && c?.state === "connected" && <p>{copy.sheets.useInSynth}</p>}
      {sheet && c && (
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
      {dialog === "company" && (
        <CompanyWarning
          row={row}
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
                close();
                notify(
                  [
                    fmt(copy.disconnect.done),
                    revoked === false
                      ? fmt(copy.disconnect.notConfirmed)
                      : revoked === null
                        ? removalGuidance
                        : "",
                  ]
                    .filter(Boolean)
                    .join(" "),
                  sheet ? row.service_id : undefined,
                );
                if (sheet) closeSettingsLayers(sheet.close);
              },
            )
          }
        >
          <p>
            {fmt(
              scope === "company"
                ? copy.company.disconnectBody
                : copy.disconnect.body,
            )}
          </p>
          {scope === "company" && count > 0 && (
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
              c.can_cancel_at_service
                ? copy.disconnect.revokes
                : removalGuidance,
            )}
          </p>
          {scope === "personal" && (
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
          onClose={close}
          onConfirm={() =>
            void run(
              (signal) => saveKey(row.service_id, fields, signal),
              () => {
                close();
                notify(fmt(copy.return.connected));
              },
            )
          }
        >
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
  if (!sheet) {
    return (
      <li
        data-theme-part="card"
        className="space-y-2 rounded-lg border p-3 text-sm [overflow-wrap:anywhere]"
      >
        {content}
      </li>
    );
  }
  const status =
    connectionDate ??
    (c ? copy.state[stateKeys[c.state]] : copy.sheets.notConnected);
  const canStart = !keptOnly && (!c || reconnect);
  return (
    <Dialog open onOpenChange={(open) => !open && sheet.close()}>
      <DialogContent
        className="space-y-1 [overflow-wrap:anywhere] md:max-w-[520px]"
        aria-describedby={undefined}
        returnFocus={sheet.opener}
        onOpenAutoFocus={(event) => {
          if (!c || canCheck) return;
          const primary = primaryAction.current;
          const action =
            primary && !primary.disabled ? primary : sheetTitle.current;
          if (!action) return;
          event.preventDefault();
          action.focus();
        }}
      >
        <DialogHeader className="border-b pb-3">
          <DialogTitle ref={sheetTitle} tabIndex={-1}>
            {row.name}
          </DialogTitle>
        </DialogHeader>
        <div className="min-w-0 space-y-4 text-sm">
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
          {content}
        </div>
        <DialogFooter>
          {canStart ? (
            <Button
              ref={primaryAction}
              className="w-full md:w-auto"
              disabled={
                busy || (method === "sign-in" && reason === "no-public-host")
              }
              onClick={connect}
            >
              {busy ? fmt(copy.sheets.opening) : label}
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
