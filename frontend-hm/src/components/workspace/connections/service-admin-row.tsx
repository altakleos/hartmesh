"use client";
import { useEffect, useEffectEvent, useRef, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { dateText } from "@/core/agent-instances/dates";
import {
  allowPrivateAccounts,
  chooseApp,
  removeClient,
  saveClient,
  switchService,
} from "@/core/connections/api";
import {
  useConnectionAction,
  useConnectionCopy,
} from "@/core/connections/hooks";
import {
  entryText,
  fillEntry,
  stateText,
} from "@/core/connections/presentation";
import type {
  ClientSetup,
  Connections,
  ProviderApp,
  ServiceView,
} from "@/core/connections/types";

import { LowRow } from "../settings/low-row";
import { closeSettingsLayers } from "../settings/settings-dialog-store";

import { EntryStep, guideLink } from "./entry-step";
import { ActionDialog, ServiceTile } from "./parts";
import {
  AppDetails,
  isDone,
  PrivateAccountsQuestion,
  RemoveAppQuestion,
  SimplerWay,
  TextButton,
  type AppAct,
} from "./provider-app";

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
  const [dialog, setDialog] = useState<
    "details" | "setup" | "off" | "remove" | null
  >(null);
  const app = setup?.app;
  /** People sign in with the provider's app. */
  const simple = app?.in_use === "provider";
  // What the list last said of it. Details keeps that until it is closed.
  const [shown, setShown] = useState(app);
  if (app && shown !== app && (simple || dialog !== "details")) setShown(app);
  /** What a window about the app asks, over it: "remove-old" is about a kept one. */
  const [question, setQuestion] = useState<
    "remove" | "remove-old" | "private" | null
  >(null);
  /** What was last done about the app, for its refusal and for a lost answer. */
  const [act, setAct] = useState<AppAct | null>(null);
  const removeRef = useRef<HTMLButtonElement>(null);
  const privateRef = useRef<HTMLButtonElement>(null);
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
  const saved = app ? app.own_app : !!setup && setup.state !== "needed";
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
                : row.company.state === "connected"
                  ? copy.services.companyConnected
                  : stateText(copy, row.company.state),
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
  else if (simple && app.state !== "open")
    warning = copy.app.rowState[app.state];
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
    setQuestion(null);
    setID("");
    setSecret("");
    setAct(null);
    setError("");
  }
  /** Nothing that was refused before is part of a new question. */
  function ask(next: typeof question) {
    setAct(null);
    setError("");
    setQuestion(next);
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
            ...("app" in changes && {
              sign_in_state:
                changes.app?.in_use === "provider"
                  ? changes.app.state
                  : undefined,
            }),
          }
        : item,
    ),
  });
  const withApp = (data: Connections, next: ProviderApp | null | undefined) =>
    withSetup(data, { state: "ready", app: next });
  const about = { services: args.services, vendor: args.vendor };
  /** Says what was done about the app, and returns to the row, or to the switch. */
  function finish(done: AppAct) {
    if (done === "allow" || done === "restrict") {
      ask(null);
      return;
    }
    const text = {
      switch: copy.app.switched,
      "use-old": copy.app.usingOld,
      "use-new": copy.setup.saved,
      remove: copy.app.removed,
    }[done];
    notify(fmt(text, about));
    closeSettingsLayers(close);
  }
  const notAvailable = fmt(copy.app.notAvailable, about);
  const backInUse = fmt(copy.app.backInUse, about);
  function changeApp<T>(
    next: AppAct,
    work: (signal: AbortSignal) => Promise<T>,
    update: (data: Connections, answer: T) => Connections,
  ) {
    setAct(next);
    void run(work, () => finish(next), {
      update,
      name: args.vendor,
      failed: copy.app.failed,
      said: {
        "sign-in-stopped": notAvailable,
        "app-not-offered": next === "switch" ? notAvailable : copy.app.failed,
        "app-in-use": backInUse,
        "setup-needed": copy.app.failed,
      },
    });
  }
  const putInUse = (use: ProviderApp["in_use"]) =>
    setup &&
    changeApp(
      use === "own" ? "use-old" : "switch",
      (signal) => chooseApp(setup.client_key, use, signal),
      (data, answer) => withApp(data, answer.app && { ...app, ...answer.app }),
    );
  const setPrivate = (allowed: boolean) =>
    setup &&
    app &&
    changeApp(
      allowed ? "allow" : "restrict",
      (signal) => allowPrivateAccounts(setup.client_key, allowed, signal),
      (data, answer) =>
        withApp(data, { ...app, private_accounts: answer.private_accounts }),
    );
  // An answer can be lost although the change was made, somebody else can be
  // first, and what Details says can be over.
  const reached = !!error && !!act && isDone(act, app, setup?.client_id === id);
  // What a question says holds only while people can sign in again.
  if (question && app?.state !== "open" && !busy && !reached) setQuestion(null);
  const outdated = dialog === "details" && !simple && (!act || !!error);
  const over = !busy && (reached ? act : outdated ? "outdated" : null);
  const settle = useEffectEvent((what: AppAct | "outdated") => {
    if (what !== "outdated") {
      finish(what);
      return;
    }
    // Each window clears the refusal as it closes. The row then has it.
    const refused = error;
    if (!refused && question === "remove-old" && app) notify(backInUse);
    closeSettingsLayers(() => {
      close();
      setError(refused);
    });
  });
  useEffect(() => {
    if (!over) return;
    // The focus needs the links of the list as it is now.
    const timer = setTimeout(() => settle(over));
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- an effect event is no dependency
  }, [over]);
  /** The same question for a kept app and for one that the provider's replaces. */
  const removesApp = app?.state === "open";
  // A refusal stays in its card, also when the list then takes the app away,
  // and so does the wait of the next try.
  const card =
    !simple &&
    (app?.state === "open" || (act === "switch" && (busy || !!error)));
  const asked = question &&
    app && {
      app,
      vendor: args.vendor,
      busy,
      error,
      onClose: () => ask(null),
    };
  const removed: Partial<ClientSetup> = {
    client_id: null,
    set_by: null,
    set_at: null,
    ...(app
      ? {
          state: "ready",
          app: {
            ...app,
            in_use: "provider",
            own_app: false,
            own_connections: 0,
          },
        }
      : { state: "needed" }),
  };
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
        data-service={row.service_id}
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
                  label: simple
                    ? copy.sheets.details
                    : saved
                      ? copy.services.setup.change
                      : copy.services.setup.open,
                  held: busy,
                  onClick: (button) => {
                    opener.current = button;
                    setWanted(null);
                    setAct(null);
                    setError("");
                    setID(setup.client_id ?? "");
                    setSecret("");
                    setDialog(simple ? "details" : "setup");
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
      {(dialog === "setup" || dialog === "details") && setup && (
        <ActionDialog
          view={dialog === "details" ? `details-${shown?.state}` : dialog}
          title={
            dialog === "details" ? args.services : fmt(copy.setup.title, args)
          }
          confirm={dialog === "details" ? copy.sheets.done : copy.setup.save}
          pending={act && act !== "use-new" ? copy.setup.save : undefined}
          disabled={!address}
          busy={busy}
          returnFocus={opener}
          topOnPhone
          atTitle={!!app}
          onClose={close}
          onConfirm={
            dialog === "details"
              ? undefined
              : () => {
                  setAct(simple ? "use-new" : null);
                  if (!secret && requiresSecret) {
                    setError(copy.setup.secretNeeded);
                    return;
                  }
                  void run(
                    (signal) =>
                      saveClient(setup.client_key, id, secret, signal),
                    () => {
                      close();
                      notify(fmt(copy.setup.saved, args));
                    },
                    {
                      setup: true,
                      update: (data, answer) =>
                        withSetup(data, {
                          ...answer,
                          state: "ready",
                          ...(app && {
                            app: { ...app, in_use: "own", own_app: true },
                          }),
                        }),
                    },
                  );
                }
          }
        >
          {dialog === "details" ? (
            shown && (
              <AppDetails
                app={shown}
                vendor={args.vendor}
                services={args.services}
                busy={busy}
                error={{ act, text: question ? "" : error }}
                removeRef={removeRef}
                privateRef={privateRef}
                onPrivate={(allowed) => {
                  if (!allowed && shown.private_accounts?.number)
                    ask("private");
                  else setPrivate(allowed);
                }}
                onUseOwn={() => {
                  setAct(null);
                  setError("");
                  setDialog("setup");
                }}
                onUseOld={() => putInUse("own")}
                onRemove={() => ask("remove-old")}
              />
            )
          ) : (
            <>
              {simple && (
                <TextButton
                  held={busy}
                  onClick={() => {
                    setAct(null);
                    setError("");
                    setDialog("details");
                  }}
                >
                  {copy.app.back}
                </TextButton>
              )}
              {card && shown && (
                <SimplerWay
                  app={shown}
                  vendor={args.vendor}
                  busy={busy}
                  switching={busy && act === "switch"}
                  error={act === "switch" ? error : ""}
                  onSwitch={() => putInUse("provider")}
                />
              )}
              {sharedWith.length > 0 && (
                <p className="[overflow-wrap:anywhere]">
                  {fmt(copy.services.setup.shared, {
                    services: list.format(sharedWith),
                  })}
                </p>
              )}
              <p>
                {fmt(guide ? copy.setup.intro : copy.setup.introNoGuide, args)}
              </p>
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
                                  address: step.link.replace(
                                    /^https:\/\//i,
                                    "",
                                  ),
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
                {requiresSecret
                  ? copy.setup.secretHelp
                  : copy.setup.secretSaved}
              </p>
              {error && !question && act !== "switch" && (
                <p role="alert">{error}</p>
              )}
              {saved && !simple && (
                <Button
                  ref={removeRef}
                  type="button"
                  variant="destructive"
                  disabled={busy}
                  onClick={() => {
                    if (removesApp) {
                      ask("remove");
                      return;
                    }
                    setError("");
                    setSecret("");
                    setDialog("remove");
                  }}
                >
                  {copy.setup.remove}
                </Button>
              )}
            </>
          )}
        </ActionDialog>
      )}
      {asked && question !== "private" && (
        <RemoveAppQuestion
          {...asked}
          inUse={question === "remove"}
          returnFocus={removeRef}
          onConfirm={() =>
            setup &&
            changeApp(
              "remove",
              // As it was asked: the server refuses a kept one that is in use.
              (signal) =>
                removeClient(
                  setup.client_key,
                  signal,
                  question === "remove-old",
                ),
              (data) => withSetup(data, removed),
            )
          }
        />
      )}
      {asked && question === "private" && (
        <PrivateAccountsQuestion
          {...asked}
          returnFocus={privateRef}
          onConfirm={() => setPrivate(false)}
        />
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
              { update: (data) => withSetup(data, removed) },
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
