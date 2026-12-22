"use client";
import { useRef, useState } from "react";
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
import type {
  ClientSetup,
  Connections,
  ServiceView,
} from "@/core/connections/types";

import { LowRow } from "../settings/low-row";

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
  /** Where the switch was last asked to go. */
  const [wanted, setWanted] = useState<boolean | null>(null);
  const switchRef = useRef<HTMLButtonElement>(null);
  const opener = useRef<HTMLElement | null>(null);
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
  // The title can be too long to show each service that shares the set-up.
  const sharedWith = (
    row.shared?.services ?? peers.map((item) => item.name)
  ).filter((name) => name !== row.name);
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
  const off = row.status === "off";
  const gone = row.status === "no-longer-offered";
  const count = row.connection_count;
  const kept = count ? fmt(copy.services.kept, { n: count }) : "";
  const companyOnly = !!row.offered.company && !row.offered.personal;
  let state = "";
  if (gone) state = kept;
  else if (setup?.state === "needed")
    state = [copy.services.notSetUp, kept].filter(Boolean).join(" · ");
  else
    state = [
      companyOnly && copy.services.companyOnly,
      ...(off
        ? [copy.services.switchedOff, kept]
        : companyOnly
          ? [
              !row.company
                ? copy.services.companyNotConnected
                : row.company.state === "needs-reconnect"
                  ? copy.state.needsReconnect
                  : copy.services.companyConnected,
            ]
          : count === undefined
            ? []
            : [
                count
                  ? fmt(copy.sheets.connected, { n: count })
                  : copy.services.nobody,
              ]),
    ]
      .filter(Boolean)
      .join(" · ");
  let warning = "";
  if (setup?.state === "refused") warning = copy.setup.refused;
  else if (setup?.state === "address-changed")
    warning =
      addressStep >= 0
        ? copy.services.setup.addressChanged
        : copy.services.setup.addressChangedNoStep;
  else if (
    setup?.state === "needed" ||
    setup?.state === "unreadable" ||
    setup?.state === "service-moved"
  )
    warning = copy.services.setup[setup.state];
  const whoAndWhen = (
    who: string | null | undefined,
    when: string | null | undefined,
    byPerson: string,
    byProvider: string,
  ) =>
    who && when
      ? fmt(who === "host:operator" ? byProvider : byPerson, {
          person: person(who),
          date: dateText(when, locale),
        })
      : "";
  // While it is off, the server knows only who switched it off.
  const switchedOn =
    !off &&
    whoAndWhen(
      row.enabled_by,
      row.enabled_at,
      copy.services.switchedOnBy,
      copy.services.switchedOnByProvider,
    );
  const setUpBy = whoAndWhen(
    setup?.set_by,
    setup?.set_at,
    copy.services.setup.done,
    copy.services.setup.doneByProvider,
  );
  function close() {
    setDialog(null);
    setID("");
    setSecret("");
    setError("");
  }
  const change = (enabled: boolean) => {
    setWanted(enabled);
    return run(
      (signal) => switchService(row.service_id, enabled, signal),
      undefined,
      {
        update: (data, answer) => ({
          ...data,
          services: data.services.map((item) =>
            item.service_id === row.service_id ? { ...item, ...answer } : item,
          ),
        }),
      },
    );
  };
  // An answer can be lost although the change was made.
  if (error && !gone && wanted === !off) {
    setWanted(null);
    setError("");
  }
  /** The set-up of each service that shares it, as it is after an answer. */
  const withSetup = (
    data: Connections,
    changes: Partial<ClientSetup>,
  ): Connections => ({
    ...data,
    services: data.services.map((item) =>
      setup && item.setup?.client_key === setup.client_key
        ? {
            ...item,
            status:
              item.status === "on" || item.status === "being-set-up"
                ? changes.state === "ready"
                  ? "on"
                  : "being-set-up"
                : item.status,
            setup: { ...item.setup, ...changes },
          }
        : item,
    ),
  });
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
    <>
      <LowRow
        name={row.name}
        picture={
          <ServiceTile
            name={row.name}
            picture={row.picture}
            glyph={row.glyph}
          />
        }
        mark={
          (gone || row.unverified) && (
            <Badge variant="outline" className="max-w-full whitespace-normal">
              {gone ? copy.state.noLongerOffered : copy.services.unverified}
            </Badge>
          )
        }
        state={state}
        linkSubject={row.name}
        separator={locale === "zh-CN" ? "：" : ": "}
        links={
          setup?.client === "provided"
            ? [
                {
                  label: saved
                    ? copy.services.setup.change
                    : copy.services.setup.open,
                  held: busy,
                  onClick: (button) => {
                    opener.current = button;
                    setWanted(null);
                    setError("");
                    setID(setup.client_id ?? "");
                    setSecret("");
                    setDialog("setup");
                  },
                },
              ]
            : []
        }
        control={
          !gone && (
            <Switch
              ref={switchRef}
              checked={!off}
              aria-disabled={busy}
              aria-label={fmt(copy.services.switchLabel)}
              onCheckedChange={(on) => {
                // WebKit leaves the focus elsewhere when a button is pressed.
                switchRef.current?.focus({ preventScroll: true });
                if (busy) return;
                if (on) void change(true);
                else {
                  setError("");
                  setDialog("off");
                }
              }}
            />
          )
        }
        warning={!off && warning && fmt(warning, args)}
        refusal={!dialog && error}
      />
      {dialog === "off" && (
        <ActionDialog
          title={fmt(copy.services.offTitle)}
          confirm={copy.services.off}
          pending={copy.services.switchingOff}
          destructive
          returnFocus={switchRef}
          // The row shows the answer, a refusal too.
          onConfirm={() => void change(false).then(() => setDialog(null))}
          onClose={close}
          busy={busy}
        >
          <p>
            {fmt(
              count === undefined
                ? copy.services.offBody
                : count > 1
                  ? copy.services.offSeveral
                  : count
                    ? copy.services.offOne
                    : copy.services.offNone,
              { n: count ?? 0 },
            )}
          </p>
          {switchedOn && (
            <p className="text-muted-foreground text-sm">{switchedOn}</p>
          )}
        </ActionDialog>
      )}
      {dialog === "setup" && setup && (
        <ActionDialog
          title={fmt(copy.setup.title, args)}
          confirm={copy.setup.save}
          disabled={!address}
          busy={busy}
          returnFocus={opener}
          topOnPhone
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
              {
                setup: true,
                update: (data, answer) =>
                  withSetup(data, { ...answer, state: "ready" }),
              },
            );
          }}
        >
          {sharedWith.length > 0 && (
            <p className="[overflow-wrap:anywhere]">
              {fmt(copy.services.setup.shared, {
                services: list.format(sharedWith),
              })}
            </p>
          )}
          <p>{fmt(guide ? copy.setup.intro : copy.setup.introNoGuide, args)}</p>
          {(setUpBy || switchedOn) && (
            <p className="text-muted-foreground text-sm">
              {[setUpBy, switchedOn]
                .filter(Boolean)
                .join(locale === "zh-CN" ? "" : " ")}
            </p>
          )}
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
          returnFocus={opener}
          onClose={close}
          onConfirm={() =>
            void run(
              (signal) => removeClient(setup.client_key, signal),
              close,
              {
                update: (data) =>
                  withSetup(data, {
                    state: "needed",
                    client_id: null,
                    set_by: null,
                    set_at: null,
                  }),
              },
            )
          }
        >
          <p>{fmt(copy.setup.removeBody, args)}</p>
          {error && <p role="alert">{error}</p>}
        </ActionDialog>
      )}
    </>
  );
}
