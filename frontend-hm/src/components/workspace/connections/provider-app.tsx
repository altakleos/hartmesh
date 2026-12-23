"use client";
import { TriangleAlertIcon } from "lucide-react";
import {
  useId,
  useState,
  type ComponentProps,
  type ReactNode,
  type RefObject,
} from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { useConnectionCopy } from "@/core/connections/hooks";
import { entryText } from "@/core/connections/presentation";
import type { ProviderApp } from "@/core/connections/types";
import { cn } from "@/lib/utils";

import { EntryStep } from "./entry-step";
import { ActionDialog } from "./parts";

/** What an administrator does about the app people sign in with. */
export type AppAct =
  | "switch"
  | "use-old"
  | "use-new"
  | "remove"
  | "allow"
  | "restrict";

/** Whether the list shows what was asked for, by whomever it was done. */
export function isDone(
  act: AppAct,
  app: ProviderApp | null | undefined,
  savedId: boolean,
) {
  switch (act) {
    case "switch":
      return app?.in_use === "provider";
    case "use-old":
      return app?.in_use === "own";
    case "use-new":
      return app?.in_use === "own" && savedId;
    case "remove":
      return !!app && !app.own_app;
    case "allow":
      return app?.private_accounts?.allowed === true;
    case "restrict":
      return app?.private_accounts?.allowed === false;
  }
}

const Untested = ({ app }: { app: ProviderApp }) => {
  const { copy } = useConnectionCopy();
  return (
    !app.tested && (
      <Badge variant="outline" className="max-w-full whitespace-normal">
        {copy.services.unverified}
      </Badge>
    )
  );
};

/** A button in the words of the window. It keeps the focus while it is held. */
export function TextButton({
  held = false,
  onClick,
  className,
  ...props
}: ComponentProps<"button"> & { held?: boolean }) {
  return (
    <button
      type="button"
      aria-disabled={held || undefined}
      onClick={(event) => {
        // WebKit leaves the focus elsewhere when a button is pressed.
        event.currentTarget.focus({ preventScroll: true });
        if (!held) onClick?.(event);
      }}
      className={cn(
        "control-target text-primary block max-w-full text-left text-sm font-medium [overflow-wrap:anywhere] underline underline-offset-2",
        held && "text-muted-foreground cursor-default",
        className,
      )}
      {...props}
    />
  );
}

/** Keeps the room of each text it can come to hold, so that nothing moves under a press. */
function Room({ texts, children }: { texts: string[]; children: ReactNode }) {
  return (
    <div className="grid text-sm *:[grid-area:1/1]">
      {texts.map((text, place) => (
        <span key={place} aria-hidden="true" className="invisible">
          {text}
        </span>
      ))}
      {children}
    </div>
  );
}

/** Above the steps of the company's own app: the provider's can be used instead. */
export function SimplerWay({
  app,
  vendor,
  busy,
  switching,
  error,
  onSwitch,
}: {
  app: ProviderApp;
  vendor: string;
  busy: boolean;
  switching: boolean;
  error: string;
  onSwitch: () => void;
}) {
  const { copy, fmt, locale } = useConnectionCopy();
  return (
    <div className="bg-accent/50 space-y-2 rounded-lg border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <p className="font-semibold">{copy.app.simpler}</p>
        <Untested app={app} />
      </div>
      <p className="[overflow-wrap:anywhere]">
        {[
          fmt(copy.app.simplerBody, { vendor }),
          app.own_connections > 0 && copy.app.everyoneStays,
        ]
          .filter(Boolean)
          .join(locale === "zh-CN" ? "" : " ")}
      </p>
      <Button
        type="button"
        variant="outline"
        className={cn("w-full", busy && "text-muted-foreground cursor-default")}
        aria-disabled={busy || undefined}
        onClick={(event) => {
          event.currentTarget.focus({ preventScroll: true });
          if (!busy) onSwitch();
        }}
      >
        {switching ? copy.app.switching : copy.app.switch}
      </Button>
      {error && (
        <p role="alert" className="[overflow-wrap:anywhere]">
          {error}
        </p>
      )}
    </div>
  );
}

/** What "Details" holds while people sign in with the provider's app. */
export function AppDetails({
  app,
  vendor,
  services,
  busy,
  error,
  removeRef,
  privateRef,
  onPrivate,
  onUseOwn,
  onUseOld,
  onRemove,
}: {
  app: ProviderApp;
  vendor: string;
  services: string;
  busy: boolean;
  /** The refusal, beside what was pressed. */
  error: { act: AppAct | null; text: string };
  removeRef: RefObject<HTMLButtonElement | null>;
  privateRef: RefObject<HTMLButtonElement | null>;
  onPrivate: (allowed: boolean) => void;
  onUseOwn: () => void;
  onUseOld: () => void;
  onRemove: () => void;
}) {
  const { copy, t, fmt, language } = useConnectionCopy();
  const id = useId();
  const [help, setHelp] = useState(false);
  const trouble = entryText(app.trouble, language);
  const accounts = app.private_accounts;
  /** Its refusal in place of a line, with room for each. */
  const line = (acts: AppAct[], now = "", ...others: string[]) => {
    const refused = !!error.act && acts.includes(error.act) && !!error.text;
    return (
      <Room texts={[now, copy.app.failed, ...others]}>
        {refused ? (
          <p role="alert">{error.text}</p>
        ) : (
          now && (
            <p id={`${id}-state`} className="text-muted-foreground">
              {now}
            </p>
          )
        )}
      </Room>
    );
  };
  // What was pressed can be gone when its refusal is read.
  const placed: AppAct[] =
    app.state === "open"
      ? accounts
        ? ["allow", "restrict"]
        : []
      : app.own_app
        ? ["use-old"]
        : [];
  const elsewhere = error.text &&
    !(error.act && placed.includes(error.act)) && (
      <p role="alert" className="text-sm [overflow-wrap:anywhere]">
        {error.text}
      </p>
    );
  const privateLines = [copy.app.privateOff, copy.app.privateOn].map((text) =>
    fmt(text, { vendor }),
  );
  const ownInstead = (
    <TextButton held={busy} onClick={onUseOwn}>
      {fmt(copy.app.useOwn, { vendor })}
    </TextButton>
  );
  if (app.state !== "open")
    return (
      <>
        <div className="border-warn/40 bg-warn-bg flex gap-2 rounded-lg border p-3">
          <TriangleAlertIcon
            className="text-warn mt-0.5 size-4 shrink-0"
            aria-hidden="true"
          />
          <p className="min-w-0 [overflow-wrap:anywhere]">
            {fmt(copy.app.state[app.state])}
          </p>
        </div>
        <Untested app={app} />
        {app.own_app ? (
          <TextButton held={busy} onClick={onUseOld}>
            {fmt(copy.app.useOld, { vendor })}
          </TextButton>
        ) : (
          ownInstead
        )}
        {app.own_app && line(["use-old"])}
        {elsewhere}
      </>
    );
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <p className="min-w-0 [overflow-wrap:anywhere]">
          {fmt(copy.app.ready, { vendor })}
        </p>
        <Untested app={app} />
      </div>
      {accounts && (
        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0 [overflow-wrap:anywhere]">
            <p id={`${id}-name`} className="font-semibold">
              {fmt(copy.app.private, { vendor })}
            </p>
            {line(
              ["allow", "restrict"],
              privateLines[+accounts.allowed],
              privateLines[+!accounts.allowed]!,
            )}
          </div>
          <Switch
            ref={privateRef}
            checked={accounts.allowed}
            aria-disabled={busy}
            aria-labelledby={`${id}-name`}
            aria-describedby={`${id}-state`}
            onCheckedChange={(allowed) => {
              privateRef.current?.focus({ preventScroll: true });
              if (!busy) onPrivate(allowed);
            }}
          />
        </div>
      )}
      <div className="space-y-2 border-t pt-3">
        {app.own_app && (
          <>
            <p className="text-muted-foreground text-sm [overflow-wrap:anywhere]">
              {fmt(
                app.own_connections > 1
                  ? copy.app.oldUsers
                  : app.own_connections
                    ? copy.app.oldUser
                    : copy.app.oldUnused,
                { vendor, n: app.own_connections },
              )}
            </p>
            <TextButton ref={removeRef} held={busy} onClick={onRemove}>
              {copy.app.remove}
            </TextButton>
          </>
        )}
        {trouble && (
          <>
            <TextButton
              aria-expanded={help}
              aria-controls={help ? `${id}-help` : undefined}
              onClick={() => setHelp(!help)}
            >
              {copy.app.trouble}
            </TextButton>
            {help && (
              <p
                id={`${id}-help`}
                className="text-muted-foreground text-sm [overflow-wrap:anywhere]"
              >
                <EntryStep
                  text={trouble}
                  values={{ product: t.pages.appName, vendor, services }}
                />
              </p>
            )}
          </>
        )}
        {!app.own_app && ownInstead}
        {elsewhere}
      </div>
    </>
  );
}

type Question = {
  app: ProviderApp;
  vendor: string;
  busy: boolean;
  error: string;
  returnFocus: RefObject<HTMLElement | null>;
  onConfirm: () => void;
  onClose: () => void;
};

/** Stands over the window it was asked from. */
function AppQuestion({
  title,
  confirm,
  pending,
  children,
  error,
  ...act
}: Omit<Question, "app" | "vendor"> & {
  title: string;
  confirm: string;
  pending?: string;
  children: ReactNode;
}) {
  return (
    <ActionDialog
      title={title}
      confirm={confirm}
      pending={pending}
      destructive
      {...act}
    >
      <p className="[overflow-wrap:anywhere]">{children}</p>
      {error && <p role="alert">{error}</p>}
    </ActionDialog>
  );
}

export function RemoveAppQuestion({
  app,
  vendor,
  inUse,
  ...act
}: Question & {
  /** It was asked of the app in use, which the provider's then replaces. */
  inUse: boolean;
}) {
  const { copy, fmt } = useConnectionCopy();
  const n = app.own_connections;
  return (
    <AppQuestion
      title={fmt(copy.app.removeTitle, { vendor })}
      confirm={copy.app.removeConfirm}
      {...act}
    >
      {fmt(
        n > 1
          ? copy.app.removeSeveral
          : n
            ? copy.app.removeOne
            : copy.app.removeNone,
        { n },
      )}
      {inUse && " " + fmt(copy.app.removeThen, { vendor })}
    </AppQuestion>
  );
}

export function PrivateAccountsQuestion({ app, vendor, ...act }: Question) {
  const { copy, fmt } = useConnectionCopy();
  const n = app.private_accounts?.number ?? 0;
  return (
    <AppQuestion
      title={copy.app.privateTitle}
      confirm={copy.app.privateConfirm}
      pending={copy.question.sending}
      {...act}
    >
      {fmt(n === 1 ? copy.app.privateOne : copy.app.privateSeveral, {
        vendor,
        n,
      })}
    </AppQuestion>
  );
}
