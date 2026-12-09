"use client";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
import { canReconnect, valueIn } from "@/core/connections/presentation";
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
} from "./parts";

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
  if (c.state === "no-longer-offered") return copy.state.noLongerOfferedHelp;
  if (c.state !== "needs-reconnect") return "";
  if (c.state_reason === "secret-unreadable")
    return admin
      ? copy.state.secretUnreadableHelpForAdmin
      : copy.state.secretUnreadableHelp;
  if (row.status === "being-set-up" && !admin)
    return refusal(copy, "setup-needed", false);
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
  first,
  person,
  notify,
}: {
  row: ServiceView;
  scope: Scope;
  reason: Unavailability;
  admin: boolean;
  first: boolean;
  person: (id: string | null) => string;
  notify: (s: string) => void;
}) {
  const { copy, fmt, locale, language, t } = useConnectionCopy(row.name);
  const { run, busy, error, setError } = useConnectionAction(row.name, admin);
  const [dialog, setDialog] = useState<"company" | "key" | "disconnect" | null>(
    null,
  );
  const [fields, setFields] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");
  const c = row[scope];
  if (c && !("method" in c)) return null;
  const method = c?.method ?? row.offered[scope];
  const keptOnly = reason === "no-secret";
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
  let removalGuidance = copy.disconnect.removeThere;
  if (row.service_id === "gmail" || row.service_id === "google-calendar") {
    removalGuidance =
      scope === "company"
        ? copy.company.removeAtGoogle
        : copy.disconnect.removeAtGoogle;
  }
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
  return (
    <li className="space-y-2 rounded-lg border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <ServiceName row={row} />
        {c && (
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
        )}
      </div>
      {row.description && <p>{row.description[language]}</p>}
      <ServiceLimit row={row} scope={scope} />
      {c?.state === "connected" && (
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
      {help && <p>{fmt(help)}</p>}
      <div className="flex flex-wrap items-center gap-2">
        {!keptOnly && (!c || reconnect) && (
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
        {c?.state === "connected" && !keptOnly && (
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
        {c && (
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
      </div>
      {first && !c && !keptOnly && method === "sign-in" && (
        <p className="text-muted-foreground">{fmt(copy.connectHelp)}</p>
      )}
      {message && <p role="status">{message}</p>}
      {error && !dialog && <p role="alert">{error}</p>}
      {dialog === "company" && (
        <CompanyWarning
          row={row}
          busy={busy}
          onClose={close}
          onConfirm={start}
          error={error}
        />
      )}
      {dialog === "disconnect" && c && (
        <ActionDialog
          title={fmt(copy.disconnect.title)}
          confirm={copy.disconnect.button}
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
                        ? fmt(removalGuidance)
                        : "",
                  ]
                    .filter(Boolean)
                    .join(" "),
                );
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
            const helpMap = valueIn<Record<string, string>>(
              { stripe: copy.key.stripe, highlevel: copy.key.highlevel },
              row.service_id,
            );
            const hint = helpMap && valueIn(helpMap, field.name + "Help");
            return (
              <label className="grid gap-1" key={field.name}>
                {field.label[language]}
                <Input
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
                  <span className="text-muted-foreground">{fmt(hint)}</span>
                )}
              </label>
            );
          })}
          {error && <p role="alert">{error}</p>}
        </ActionDialog>
      )}
    </li>
  );
}
