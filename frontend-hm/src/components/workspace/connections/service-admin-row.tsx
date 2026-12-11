"use client";
import { useEffect, useRef, useState } from "react";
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
import { entryText, fillEntry } from "@/core/connections/presentation";
import type { ServiceView } from "@/core/connections/types";

import { EntryStep, guideLink } from "./entry-step";
import { ActionDialog, ServiceTile } from "./parts";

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
  const switchRef = useRef<HTMLButtonElement>(null);
  const restoreSwitch = useRef(false);
  useEffect(() => {
    if (dialog || busy || !restoreSwitch.current) return;
    const frame = requestAnimationFrame(() => {
      restoreSwitch.current = false;
      switchRef.current?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [dialog, busy]);
  const list = new Intl.ListFormat(locale, { type: "conjunction" });
  const peers = setup
    ? others.filter((s) => s.setup?.client_key === setup.client_key)
    : [];
  const guide = setup?.guide;
  const steps = guide?.steps ?? [];
  const addressStep = steps.findIndex((step) => step.return_address);
  const args = {
    services: list.format(
      row.shared?.services ??
        (peers.length ? peers.map((item) => item.name) : [row.name]),
    ),
    vendor: setup?.vendor ?? row.name,
    step: addressStep + 1,
    scopes: setup?.scopes.join(", ") ?? "",
  };
  const note = entryText(guide?.note, language);
  const noteValues = {
    product: t.pages.appName,
    vendor: args.vendor,
    services: args.services,
  };
  const stepValues = { ...noteValues, scopes: args.scopes };
  const saved = !!setup && setup.state !== "needed";
  const requiresSecret =
    !saved ||
    id !== setup?.client_id ||
    setup.state === "unreadable" ||
    setup.state === "service-moved";
  let stateLine = "";
  if (setup) {
    if (setup.state === "refused") stateLine = copy.setup.refused;
    else if (setup.state === "address-changed")
      stateLine =
        addressStep >= 0
          ? copy.services.setup.addressChanged
          : copy.services.setup.addressChangedNoStep;
    else stateLine = copy.services.setup[setup.state];
  }
  const off = row.status === "off";
  function close() {
    if (dialog === "off") restoreSwitch.current = true;
    setDialog(null);
    setID("");
    setSecret("");
    setError("");
  }
  function change(enabled: boolean) {
    void run((signal) => switchService(row.service_id, enabled, signal), close);
  }
  const returnAddress = (
    <div className="space-y-2">
      <label className="grid gap-1">
        {copy.setup.returnAddress}
        <Input value={address ?? ""} readOnly />
      </label>
      <p>
        {addressStep >= 0
          ? copy.setup.returnAddressHelp
          : copy.setup.returnAddressHelpNoGuide}
      </p>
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
    </div>
  );
  return (
    <li className="space-y-2 py-3 text-sm">
      <div className="flex items-center gap-3">
        <ServiceTile name={row.name} picture={row.picture} glyph={row.glyph} />
        <div className="min-w-0 flex-1 space-y-1">
          <bdi className="block font-semibold [overflow-wrap:anywhere]">
            {row.name}
          </bdi>
          {row.description && (
            <p className="text-muted-foreground text-xs">
              {row.description[language]}
            </p>
          )}
          {row.status !== "no-longer-offered" && (
            <p className="text-muted-foreground text-xs">
              {[
                row.offered.personal
                  ? row.offered.company
                    ? copy.services.kinds.both
                    : copy.services.kinds.personal
                  : copy.services.kinds.company,
                row.offered.company === "key"
                  ? copy.services.kinds.companyKey
                  : "",
              ]
                .filter(Boolean)
                .join(locale === "zh-CN" ? "，" : ", ")}
            </p>
          )}
          {!off && row.enabled_at && row.enabled_by && (
            <p className="text-muted-foreground text-xs">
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
          {row.unverified && (
            <Badge variant="outline">{copy.services.unverified}</Badge>
          )}
          {row.status === "being-set-up" && (
            <Badge variant="outline">{copy.state.beingSetUp}</Badge>
          )}
          {row.status === "no-longer-offered" && (
            <Badge variant="outline">{copy.state.noLongerOffered}</Badge>
          )}
        </div>
        {row.status !== "no-longer-offered" && (
          <Switch
            ref={switchRef}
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
      {stateLine && (
        <p>
          {fmt(
            stateLine,
            setup?.state === "service-moved"
              ? { ...args, vendor: setup.vendor ?? args.vendor }
              : args,
          )}
        </p>
      )}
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
          destructive
          returnFocus={switchRef}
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
            if (!secret && requiresSecret) {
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
          <p>{fmt(guide ? copy.setup.intro : copy.setup.introNoGuide, args)}</p>
          {!guide && args.scopes && (
            <p className="[overflow-wrap:anywhere]">
              {fmt(copy.setup.scopesNoGuide, args)}
            </p>
          )}
          {steps.length > 0 && (
            <ol className="list-decimal space-y-3 pl-6">
              {steps.map((step, index) => {
                const href = step.link && guideLink(step.link);
                return (
                  <li
                    key={index}
                    className="space-y-2 [overflow-wrap:anywhere]"
                  >
                    <p>
                      <EntryStep
                        text={entryText(step.text, language) ?? ""}
                        values={stepValues}
                      />
                    </p>
                    {step.link && (
                      <p>
                        {href ? (
                          <a
                            href={href}
                            aria-label={fmt(copy.setup.linkNewTab, {
                              address: step.link.replace(/^https:\/\//i, ""),
                            })}
                            target="_blank"
                            rel="noopener noreferrer"
                            referrerPolicy="no-referrer"
                            className="control-target text-primary inline-flex items-center underline"
                          >
                            {step.link.replace(/^https:\/\//i, "")}
                          </a>
                        ) : (
                          step.link
                        )}
                      </p>
                    )}
                    {step.return_address && returnAddress}
                  </li>
                );
              })}
            </ol>
          )}
          {note && (
            <p className="[overflow-wrap:anywhere]">
              {fillEntry(note, noteValues)}
            </p>
          )}
          <p>{fmt(copy.setup.wait, args)}</p>
          {addressStep < 0 && returnAddress}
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
          <p>
            {requiresSecret ? copy.setup.secretHelp : copy.setup.secretSaved}
          </p>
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
