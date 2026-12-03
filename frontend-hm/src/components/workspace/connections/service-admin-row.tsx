"use client";
import { useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { dateText } from "@/core/agent-instances/dates";
import {
  removeClient,
  saveClient,
  switchService,
} from "@/core/connections/api";
import {
  useConnectionAction,
  useConnectionCopy,
} from "@/core/connections/hooks";
import type { ServiceView } from "@/core/connections/types";

import { ActionDialog, ServiceName } from "./parts";

function Step({ text }: { text: string }) {
  return (
    <>
      {text
        .split(/(\*\*[^*]+\*\*)/g)
        .map((part, i) =>
          part.startsWith("**") ? (
            <strong key={i}>{part.slice(2, -2)}</strong>
          ) : (
            part
          ),
        )}
    </>
  );
}
export function ServiceAdminRow({
  row,
  others,
  address,
  person,
  notify,
}: {
  row: ServiceView;
  others: ServiceView[];
  address: string | null;
  person: (id: string | null) => string;
  notify: (text: string) => void;
}) {
  const { copy, t, language, locale, fmt } = useConnectionCopy(row.name);
  const { busy, run, error, setError } = useConnectionAction(row.name, true);
  const setup = row.setup;
  const [dialog, setDialog] = useState<"setup" | "off" | "remove" | null>(null);
  const [id, setID] = useState("");
  const [secret, setSecret] = useState("");
  const list = new Intl.ListFormat(locale, { type: "conjunction" });
  const peers = setup
    ? others.filter((s) => s.setup?.client_key === setup.client_key)
    : [];
  const guide = setup?.setup_guide;
  const args = {
    services: list.format(peers.map((s) => s.name)),
    vendor:
      guide === "google"
        ? "Google"
        : guide === "hubspot"
          ? "HubSpot"
          : row.name,
    step: guide === "google" ? 5 : 2,
    scopes: setup?.scopes.join(", ") ?? "",
  };
  const saved = !!setup && setup.state !== "needed";
  let stateLine = "";
  if (setup) {
    if (setup.state === "refused") stateLine = copy.setup.refused;
    else if (setup.state === "address-changed")
      stateLine = copy.services.setup.addressChanged;
    else stateLine = copy.services.setup[setup.state];
  }
  const steps = guide ? copy.setup[guide] : null;
  const off = row.status === "off";
  function close() {
    setDialog(null);
    setID("");
    setSecret("");
    setError("");
  }
  function change(enabled: boolean) {
    void run((signal) => switchService(row.service_id, enabled, signal), close);
  }
  return (
    <li className="space-y-2 rounded-lg border p-3 text-sm">
      <div className="flex items-center gap-2">
        <ServiceName row={row} />
        {row.unverified && (
          <Badge variant="outline">{copy.services.unverified}</Badge>
        )}
        {row.status === "being-set-up" && (
          <Badge variant="outline">{copy.state.beingSetUp}</Badge>
        )}
        {row.status === "no-longer-offered" ? (
          <Badge variant="outline">{copy.state.noLongerOffered}</Badge>
        ) : (
          <Switch
            className="ml-auto"
            checked={!off}
            disabled={busy}
            aria-label={fmt(copy.services.switchLabel)}
            onCheckedChange={(on) => {
              if (on) change(true);
              else {
                setError("");
                setDialog("off");
              }
            }}
          />
        )}
      </div>
      {row.description && <p>{row.description[language]}</p>}
      {row.status !== "no-longer-offered" && (
        <p>
          {[
            row.offered.personal
              ? row.offered.company
                ? copy.services.kinds.both
                : copy.services.kinds.personal
              : copy.services.kinds.company,
            row.offered.company === "key" ? copy.services.kinds.companyKey : "",
          ]
            .filter(Boolean)
            .join(locale === "zh-CN" ? "，" : ", ")}
        </p>
      )}
      {!off && row.enabled_at && row.enabled_by && (
        <p>
          {fmt(
            row.enabled_by === "host:operator"
              ? copy.services.switchedOnByProvider
              : copy.services.switchedOnBy,
            {
              person: person(row.enabled_by),
              date: dateText(row.enabled_at, locale),
            },
          )}
        </p>
      )}
      {stateLine && <p>{fmt(stateLine, args)}</p>}
      {setup?.state === "ready" && setup.set_by && setup.set_at && (
        <p>
          {fmt(
            setup.set_by === "host:operator"
              ? copy.services.setup.doneByProvider
              : copy.services.setup.done,
            {
              person: person(setup.set_by),
              date: dateText(setup.set_at, locale),
            },
          )}
        </p>
      )}
      {peers.length > 1 && (
        <p>
          {fmt(copy.services.setup.shared, {
            services: list.format(
              peers
                .filter((s) => s.service_id !== row.service_id)
                .map((s) => s.name),
            ),
          })}
        </p>
      )}
      {setup?.client === "provided" && (
        <Button
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() => {
            setError("");
            setID(setup.client_id ?? "");
            setSecret("");
            setDialog("setup");
          }}
        >
          {saved ? copy.services.setup.change : copy.services.setup.open}
        </Button>
      )}
      {error && !dialog && <p role="alert">{error}</p>}
      {dialog === "off" && (
        <ActionDialog
          title={fmt(copy.services.offTitle)}
          confirm={copy.services.off}
          onConfirm={() => change(false)}
          onClose={close}
          busy={busy}
        >
          <p>{fmt(copy.services.offBody)}</p>
          {error && <p role="alert">{error}</p>}
        </ActionDialog>
      )}
      {dialog === "setup" && setup && (
        <ActionDialog
          title={fmt(copy.setup.title, args)}
          confirm={copy.setup.save}
          disabled={!address}
          busy={busy}
          onClose={close}
          onConfirm={() => {
            if (
              !secret &&
              (!saved || id !== setup.client_id || setup.state === "unreadable")
            ) {
              setError(copy.setup.secretNeeded);
              return;
            }
            void run(
              (signal) => saveClient(setup.client_key, id, secret, signal),
              () => {
                close();
                notify(fmt(copy.setup.saved, args));
              },
              { setup: true },
            );
          }}
        >
          <p>{fmt(copy.setup.intro, args)}</p>
          {steps && (
            <>
              <ol className="list-decimal space-y-2 pl-6">
                {Object.entries(steps)
                  .filter(([key]) => key !== "note")
                  .map(([key, text]) => (
                    <li key={key}>
                      <Step text={fmt(text, args)} />
                    </li>
                  ))}
              </ol>
              <p>{steps.note}</p>
              <p>{fmt(copy.setup.wait, args)}</p>
            </>
          )}
          <label className="grid gap-1">
            {copy.setup.returnAddress}
            <Input value={address ?? ""} readOnly />
          </label>
          <p>{copy.setup.returnAddressHelp}</p>
          <Button
            type="button"
            variant="outline"
            disabled={!address}
            onClick={() => {
              if (address)
                void navigator.clipboard.writeText(address).then(
                  () => toast(t.clipboard.copiedToClipboard),
                  () => setError(copy.actionFailed),
                );
            }}
          >
            {copy.setup.copy}
          </Button>
          <label className="grid gap-1">
            {copy.setup.clientId}
            <Input
              required
              autoComplete="off"
              value={id}
              onChange={(e) => setID(e.target.value)}
            />
          </label>
          <label className="grid gap-1">
            {copy.setup.clientSecret}
            <Input
              type="password"
              autoComplete="new-password"
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
            />
          </label>
          <p>{saved ? copy.setup.secretSaved : copy.setup.secretHelp}</p>
          {error && <p role="alert">{error}</p>}
          {saved && (
            <Button
              type="button"
              variant="destructive"
              disabled={busy}
              onClick={() => {
                setSecret("");
                setError("");
                setDialog("remove");
              }}
            >
              {copy.setup.remove}
            </Button>
          )}
        </ActionDialog>
      )}
      {dialog === "remove" && setup && (
        <ActionDialog
          title={fmt(copy.setup.removeTitle, args)}
          confirm={copy.setup.remove}
          busy={busy}
          onClose={close}
          onConfirm={() =>
            void run((signal) => removeClient(setup.client_key, signal), close)
          }
        >
          <p>{fmt(copy.setup.removeBody, args)}</p>
          {error && <p role="alert">{error}</p>}
        </ActionDialog>
      )}
    </li>
  );
}
