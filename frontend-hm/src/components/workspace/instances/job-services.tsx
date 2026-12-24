"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import { Switch } from "@/components/ui/switch";
import {
  ServiceTile,
  WaitingButton,
} from "@/components/workspace/connections/parts";
import { ChangeServiceChoice } from "@/components/workspace/connections/service-choice";
import { InstanceApiError } from "@/core/agent-instances/api";
import {
  changePersonalGrant,
  choosePersonalGrant,
} from "@/core/agent-instances/connections";
import {
  cardReturnKey,
  useNeededServices,
  type CardReturn,
  type NeededService,
  type NeededServiceList,
} from "@/core/agent-instances/needed-services";
import type { SynthView } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { signIn } from "@/core/connections/api";
import {
  readAgain,
  refusal,
  useConnectionAction,
  useConnectionCopy,
} from "@/core/connections/hooks";
import { choiceName, entryText } from "@/core/connections/presentation";
import type { Localized } from "@/core/connections/types";
import type { Translations } from "@/core/i18n/locales/types";

import {
  openChatApp,
  openSettingsDialog,
  useSettingsDialog,
} from "../settings/settings-dialog-store";

import { ConnectForSynth } from "./connect-for-synth";
import { useChoiceRefusal } from "./service-choice";
import { ServiceLimitNote } from "./service-limit-note";
import { useJobServicesCopy } from "./use-job-services-copy";

type Synth = Pick<SynthView, "id" | "name" | "sharing">;

/** The two sentences come with a job of the list; a described synth has none. */
export interface ServiceNeed {
  service: string;
  with?: Localized;
  without?: Localized;
}

/** What the services of a job come to: none to show, or whether all are given. */
export type ServicesState = "none" | "looking" | "missing" | "given";

/** Reads the services once for the card, which needs to know whether one is missing. */
export function useServiceNeeds(synth: Synth, needs: readonly ServiceNeed[]) {
  const { user } = useAuth();
  const client = useQueryClient();
  const ids = [...new Set(needs.map(({ service }) => service))];
  const { query, key } = useNeededServices(synth.id, ids);
  const { data, isPending, refetch } = query;

  // What was changed in the settings shows as soon as they are closed.
  const { open } = useSettingsDialog();
  const wasOpen = useRef(open);
  useEffect(() => {
    if (wasOpen.current && !open && ids.length) void refetch();
    wasOpen.current = open;
  }, [open, refetch, ids.length]);

  const lineKey = cardReturnKey(user?.id, synth.id);
  const { data: arrived } = useQuery<CardReturn | null>({
    queryKey: lineKey,
    queryFn: () => null,
    enabled: false,
  });
  const [line, setLine] = useState<CardReturn | null>(null);
  useEffect(() => {
    if (!arrived || !ids.length) return;
    setLine(arrived);
    client.removeQueries({
      queryKey: cardReturnKey(user?.id, synth.id),
      exact: true,
    });
  }, [arrived, client, user?.id, synth.id, ids.length]);

  const rows = (data?.services ?? []).flatMap((row) => {
    const need = needs.find(({ service }) => service === row.service_id);
    return need ? [{ row, need }] : [];
  });
  let state: ServicesState = "given";
  if (!ids.length || (data && !rows.length)) state = "none";
  else if (isPending) state = "looking";
  else if (!data || rows.some(({ row }) => row.state !== "in-use"))
    state = "missing";
  return { synth, state, rows, line, listKey: key, retry: refetch };
}
type ServiceNeeds = ReturnType<typeof useServiceNeeds>;

const ROW =
  "grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-2 py-3 sm:grid-cols-[auto_minmax(0,1fr)_auto]";
const CONTROL = "col-start-2 justify-self-start sm:col-start-3";

/** One item of the card's list for each service. */
export function ServiceRows({ services }: { services: ServiceNeeds }) {
  const copy = useJobServicesCopy();
  const { t } = useConnectionCopy();
  if (services.state === "missing" && !services.rows.length)
    return (
      <li className="space-y-2 py-3">
        <p role="alert">{copy.loadFailed}</p>
        <Button
          type="button"
          variant="outline"
          onClick={() => void services.retry()}
        >
          {t.agentInstances.retry}
        </Button>
      </li>
    );
  return services.rows.map(({ row, need }) => (
    <ServiceRow
      key={row.service_id}
      synth={services.synth}
      row={row}
      need={need}
      listKey={services.listKey}
    />
  ));
}

/** What came of the sign-in the person has just returned from. */
export function ServiceReturn({ services }: { services: ServiceNeeds }) {
  const { line } = services;
  return (
    <div role="status">
      {line && (
        <StatusBlock
          kind={line.connected ? "kept" : "incomplete"}
          className="mb-2 p-3"
          title={<span className="font-normal">{line.text}</span>}
        />
      )}
    </div>
  );
}

/** Why nothing can be done about a service from here. */
function unavailableText(
  t: Translations,
  reason: string | null,
  admin: boolean,
) {
  const copy = t.connections;
  switch (reason) {
    case "connections-off":
      return t.synths.refusals["not-available"];
    case "app-unavailable":
      return admin ? copy.signIn.keptForAdmin : copy.signIn.kept;
    case "private-not-allowed":
      return admin ? copy.signIn.privateForAdmin : copy.signIn.private;
    case "no-longer-offered":
      return admin
        ? copy.state.noLongerOfferedHelpForAdmin
        : copy.state.noLongerOfferedHelp;
    case "secret-unreadable":
      return copy.state.secretUnreadableHelp;
    case "sign-in-stopped":
    case "setup-needed":
      return refusal(copy, reason, admin);
    default:
      return refusal(copy, "sign-in-unavailable", admin);
  }
}

/** Why an account needs signing in to again, as the connections' own page says it. */
function reconnectText(
  { connections: { state } }: Translations,
  reason: string | null,
) {
  switch (reason) {
    case "secret-unreadable":
      return state.secretUnreadableHelpForAdmin;
    case "service-moved":
      return state.serviceMovedHelp;
    case "client-replaced":
      return state.clientReplacedHelp;
    default:
      return state.needsReconnectHelp;
  }
}

function ServiceRow({
  synth,
  row,
  need,
  listKey,
}: {
  synth: Synth;
  row: NeededService;
  need: ServiceNeed;
  listKey: readonly unknown[];
}) {
  const words = useJobServicesCopy();
  const { t, copy, fmt, language } = useConnectionCopy(row.name, row.vendor);
  const { user } = useAuth();
  const admin = user?.system_role === "admin";
  const client = useQueryClient();
  const refused = useChoiceRefusal(synth.name);
  const reconnect = useConnectionAction(row.name, admin, row.vendor);
  const [asking, setAsking] = useState<"connect" | "choice" | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const item = useRef<HTMLLIElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const live = useRef<AbortController | null>(null);
  useEffect(() => () => live.current?.abort(), []);

  const read = () =>
    readAgain(client, listKey, (list: NeededServiceList) =>
      list.services.find(({ service_id }) => service_id === row.service_id),
    );

  async function change(enable: boolean) {
    if (live.current) return;
    const owner = new AbortController();
    live.current = owner;
    setPending(true);
    setError(null);
    try {
      await changePersonalGrant(synth.id, row.service_id, enable, owner.signal);
      if (!owner.signal.aborted) await read();
    } catch (cause) {
      if (owner.signal.aborted) return;
      // Also after a lost answer: the list says what became of it.
      const now = await read();
      if (owner.signal.aborted) return;
      const failure = cause instanceof InstanceApiError ? cause : undefined;
      if (!failure && now && (now.state === "in-use") === enable) return;
      setError(refused(row.name, failure));
    } finally {
      if (!owner.signal.aborted) {
        live.current = null;
        setPending(false);
      }
    }
  }

  const ask = (what: "connect" | "choice", button: HTMLElement) => {
    // WebKit leaves the focus elsewhere when a button is pressed.
    button.focus({ preventScroll: true });
    opener.current = button;
    setAsking(what);
  };
  const args = {
    name: synth.name,
    account: row.account_label ?? "",
  };
  const has = !!row.account_label;
  const gives = entryText(need.with, language) ?? words.mentioned;
  const without = entryText(need.without, language) ?? words.withoutIt;
  const { state } = row;
  const on = state === "in-use";
  const switchable = on || state === "not-in-use";
  const chosen =
    on &&
    choiceName(row.choices, row.choice, language, {
      service: row.name,
      product: t.pages.appName,
    });
  const sentences = {
    "in-use": [gives, fmt(has ? words.uses : words.usesNameless, args)],
    "not-in-use": [fmt(has ? words.off : words.offNameless, args), without],
    "needs-reconnect": [fmt(reconnectText(t, row.reason))],
    "not-connected": [gives, without],
    // Of an account that is there it says that nothing uses it now.
    "switched-off": has
      ? [fmt(copy.state.switchedOffHelpForAdmin)]
      : [gives, without],
    "set-up": [
      // With an account that is there it was set up before.
      row.reason ? fmt(refusal(copy, row.reason, admin)) : words.setUpFirst,
      without,
    ],
    "ask-administrator": [words.ask, without],
    unavailable: [
      fmt(unavailableText(t, row.reason, admin), {
        account: row.account_label ?? copy.signIn.account,
      }),
      without,
    ],
  }[state];
  const labelled = (label: string) => ({
    "aria-label": `${label}${language === "zh" ? "：" : ": "}${row.name}`,
  });
  const problem = error ?? reconnect.error;

  return (
    <li ref={item} className={ROW}>
      <span className="self-start">
        <ServiceTile name={row.name} picture={row.picture} glyph={row.glyph} />
      </span>
      <div className="min-w-0 space-y-1 wrap-anywhere">
        <p className="font-medium">{row.name}</p>
        <p className="text-muted-foreground">
          {chosen && (
            <>
              <strong className="text-foreground">
                {chosen}
                {language === "zh" ? "。" : "."}
              </strong>
              {language === "zh" ? "" : " "}
            </>
          )}
          {sentences.join(language === "zh" ? "" : " ")}
        </p>
        {switchable && synth.sharing === "shared" && (
          <p className="text-muted-foreground">{fmt(words.colleagues, args)}</p>
        )}
        {switchable && <ServiceLimitNote synth={synth} row={row} />}
        {on && row.choices && (
          <Button
            type="button"
            variant="link"
            className="h-auto px-0 whitespace-normal"
            {...labelled(copy.synth.choice.change)}
            onClick={(event) => {
              if (!live.current) ask("choice", event.currentTarget);
            }}
          >
            {copy.synth.choice.change}
          </Button>
        )}
        {problem && (
          <p role="alert" className="text-destructive">
            {problem}
          </p>
        )}
      </div>
      {switchable && (
        <Switch
          className={CONTROL}
          aria-label={fmt(copy.synth.switchLabel, args)}
          checked={on}
          aria-disabled={pending}
          onClick={(event) =>
            event.currentTarget.focus({ preventScroll: true })
          }
          onCheckedChange={(value) => void change(value)}
        />
      )}
      {(state === "not-connected" || state === "switched-off") && (
        <Button
          type="button"
          variant="outline"
          className={CONTROL}
          {...labelled(words.connect)}
          onClick={(event) => ask("connect", event.currentTarget)}
        >
          {words.connect}
        </Button>
      )}
      {state === "needs-reconnect" && (
        <WaitingButton
          type="button"
          variant="outline"
          className={CONTROL}
          {...labelled(copy.reconnect)}
          busy={reconnect.busy}
          onPress={() =>
            void reconnect.run((signal) =>
              signIn(row.service_id, "personal", false, signal),
            )
          }
        >
          {copy.reconnect}
        </WaitingButton>
      )}
      {state === "set-up" && (
        <Button
          type="button"
          variant="outline"
          className={CONTROL}
          {...labelled(words.setUp)}
          onClick={(event) => {
            openSettingsDialog("connections", event.currentTarget);
            openChatApp("services", "connections");
          }}
        >
          {words.setUp}
        </Button>
      )}
      {asking === "connect" && (
        <ConnectForSynth
          synth={synth}
          row={row}
          returnFocus={opener}
          onClose={() => setAsking(null)}
        />
      )}
      {asking === "choice" && row.choices && (
        <ChangeServiceChoice
          title={fmt(copy.synth.choice.title, args)}
          question={fmt(copy.synth.choice.question)}
          service={row.name}
          words={row.choices}
          holds={row.choice}
          counts={() => copy.synth.choice.counts}
          read={async () => {
            const now = await read();
            return now && (now.state === "in-use" ? now.choice : null);
          }}
          save={(choice, signal) =>
            choosePersonalGrant(synth.id, row.service_id, choice, signal)
          }
          refused={(failure) => refused(row.name, failure)}
          returnFocus={opener}
          onClose={() => {
            // Without its switch the link is gone, and the switch is what is left.
            if (!opener.current?.isConnected)
              opener.current =
                item.current?.querySelector<HTMLElement>("[role=switch]") ??
                null;
            setAsking(null);
          }}
        />
      )}
    </li>
  );
}
