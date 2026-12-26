"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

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
  readOnOtherList,
  tellCard,
  useNeededServices,
  type CardReturn,
  type NeededService,
  type NeededServiceList,
} from "@/core/agent-instances/needed-services";
import type { RefusalReader } from "@/core/agent-instances/refusals";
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
import { cn } from "@/lib/utils";

import {
  openChatApp,
  openSettingsDialog,
  useSettingsDialog,
} from "../settings/settings-dialog-store";

import { ConnectForSynth } from "./connect-for-synth";
import type { CardUploads } from "./job-files";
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

/** What the line on return speaks of. It goes once this changes. */
const standing = (row: NeededService) =>
  JSON.stringify([row.state, row.account_label]);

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

  // Back in the browser from the service's page, with this one as it was left.
  useEffect(() => {
    const shown = (event: PageTransitionEvent) => {
      if (event.persisted && ids.length) void refetch();
    };
    window.addEventListener("pageshow", shown);
    return () => window.removeEventListener("pageshow", shown);
  }, [refetch, ids.length]);

  const rows = (data?.services ?? []).flatMap((row) => {
    const need = needs.find(({ service }) => service === row.service_id);
    return need ? [{ row, need }] : [];
  });

  const { data: arrived } = useQuery<CardReturn | null>({
    queryKey: cardReturnKey(user?.id, synth.id),
    queryFn: () => null,
    enabled: false,
  });
  const [line, setLine] = useState<{ from: CardReturn; at: string } | null>(
    null,
  );
  useEffect(() => {
    if (!arrived || !ids.length) return;
    let active = true;
    // What is said on the card is what holds now, so the services are read first.
    void refetch({ cancelRefetch: false }).then(({ isSuccess, data: now }) => {
      const row = now?.services.find(
        ({ service_id }) => service_id === arrived.service,
      );
      const key = cardReturnKey(user?.id, synth.id);
      if (!active || !isSuccess || !row || client.getQueryData(key) !== arrived)
        return;
      client.removeQueries({ queryKey: key, exact: true });
      setLine({ from: arrived, at: standing(row) });
    });
    return () => {
      active = false;
    };
  }, [arrived, client, refetch, user?.id, synth.id, ids.length]);
  const told = rows.find(({ row }) => row.service_id === line?.from.service);
  const holds = !!line && !!told && standing(told.row) === line.at;
  useEffect(() => {
    if (line && !holds) setLine(null);
  }, [line, holds]);
  // A page that is laid out anew builds the card again, which then tells it.
  const person = user?.id;
  const telling = useRef<CardReturn | null>(null);
  // The new card may be gone, too, before it has read the services.
  telling.current = holds ? line.from : arrived?.again ? arrived : null;
  useEffect(
    () => () => {
      if (person && telling.current)
        tellCard(
          client,
          person,
          synth.id,
          { ...telling.current, again: true },
          () => undefined,
          3000,
        );
    },
    [client, person, synth.id],
  );

  let state: ServicesState = "given";
  if (!ids.length || (data && !rows.length)) state = "none";
  else if (isPending) state = "looking";
  else if (!data || rows.some(({ row }) => row.state !== "in-use"))
    state = "missing";
  return {
    synth,
    state,
    rows,
    returned: holds ? { from: line.from, row: told.row } : null,
    listKey: key,
    retry: refetch,
  };
}
type ServiceNeeds = ReturnType<typeof useServiceNeeds>;

/**
 * A row's control stands under its words, and beside them where there is room.
 * Large text on a narrow card gives both the whole width. The list measures.
 */
export const ROW =
  "grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-2 py-3 @[26rem]:grid-cols-[auto_minmax(0,1fr)_auto]";
export const WORDS = "col-span-full min-w-0 wrap-anywhere @[12rem]:col-span-1";
export const CONTROL =
  "col-span-full h-auto min-h-9 max-w-full justify-self-start whitespace-normal @max-[12rem]:px-3 @[12rem]:col-span-1 @[12rem]:col-start-2 @[26rem]:col-start-3";

/** One item of the card's list for each service. */
export function ServiceRows({
  services,
  uploads,
  reader,
}: {
  services: ServiceNeeds;
  uploads: CardUploads;
  reader: RefusalReader;
}) {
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
      uploads={uploads}
      reader={reader}
    />
  ));
}

/** What came of the sign-in the person has just returned from. */
export function ServiceReturn({ services }: { services: ServiceNeeds }) {
  const { returned, synth } = services;
  const words = useJobServicesCopy().back;
  const { copy, fmt } = useConnectionCopy(returned?.row.name);
  // The words come into a place that is there already, or nobody hears them.
  const [heard, setHeard] = useState(false);
  useEffect(() => {
    const later = setTimeout(() => setHeard(true), 100);
    return () => clearTimeout(later);
  }, []);
  const place = useRef<HTMLDivElement>(null);
  const told = heard && returned?.from;
  useEffect(() => {
    // It stands below the card's rows, often under the edge of a phone.
    if (told) place.current?.scrollIntoView({ block: "nearest" });
  }, [told]);
  let text = "";
  if (returned) {
    const { from, row } = returned;
    const has = !!row.account_label;
    const sentence = !from.connected
      ? null
      : row.state === "in-use"
        ? words[has ? "on" : "onNameless"]
        : row.state === "not-in-use"
          ? words[has ? "notOn" : "notOnNameless"]
          : copy.return[has ? "connectedAs" : "connected"];
    text = sentence
      ? fmt(sentence, { name: synth.name, account: row.account_label ?? "" })
      : from.text;
  }
  return (
    <div ref={place} role="status">
      {returned && heard && (
        <StatusBlock
          kind={returned.from.connected ? "kept" : "incomplete"}
          className="mb-2 p-3"
          title={<span className="font-normal">{text}</span>}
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
  uploads,
  reader,
}: {
  synth: Synth;
  row: NeededService;
  need: ServiceNeed;
  listKey: readonly unknown[];
  uploads: CardUploads;
  reader: RefusalReader;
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
  /** Where the focus goes: what was pressed, or what the row has in its place by then. */
  const [returnFocus] = useState(() => ({
    get current() {
      if (opener.current?.isConnected) return opener.current;
      return (
        item.current?.querySelector<HTMLElement>("[role=switch], button") ??
        item.current
      );
    },
  }));
  const focused = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    // A change of the state took the control away that had the focus.
    if (
      focused.current?.isConnected === false &&
      document.activeElement === document.body
    )
      returnFocus.current?.focus({ preventScroll: true });
  }, [row.state, returnFocus]);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const live = useRef<AbortController | null>(null);
  useEffect(() => () => live.current?.abort(), []);

  const { state } = row;
  const connectable = state === "not-connected" || state === "switched-off";
  const reread = () =>
    void client.invalidateQueries({ queryKey: listKey, exact: true });
  const read = () => {
    readOnOtherList(client, synth.id, "my-connections");
    return readAgain(client, listKey, (list: NeededServiceList) =>
      list.services.find(({ service_id }) => service_id === row.service_id),
    );
  };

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
  // What was asked no longer fits, and does not come back with the state.
  useEffect(() => {
    if (asking === "connect" && !connectable) setAsking(null);
  }, [asking, connectable]);
  const args = {
    name: synth.name,
    account: row.account_label ?? "",
  };
  const has = !!row.account_label;
  const gives = entryText(need.with, language) ?? words.mentioned;
  const without = entryText(need.without, language) ?? words.withoutIt;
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
    // With nothing to choose the switch gives all of it, and says so before it is pressed.
    "not-in-use": [
      fmt(has ? words.off : words.offNameless, args),
      ...(row.choices || row.limited ? [] : [fmt(words.everything)]),
      without,
    ],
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
    <li
      ref={item}
      tabIndex={-1}
      className={cn(ROW, "outline-none")}
      onFocus={(event) => {
        focused.current = event.target;
      }}
      onBlur={() => {
        focused.current = null;
      }}
    >
      <span className="self-start *:size-8">
        <ServiceTile name={row.name} picture={row.picture} glyph={row.glyph} />
      </span>
      <div className={cn(WORDS, "space-y-1")}>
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
            className="h-auto px-0 whitespace-normal underline"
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
      {connectable && (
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
            void reconnect
              .run((signal) =>
                signIn(row.service_id, "personal", false, signal),
              )
              .then(reread)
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
      {asking === "connect" && connectable && (
        <ConnectForSynth
          synth={synth}
          row={row}
          uploads={uploads}
          reader={reader}
          returnFocus={returnFocus}
          onTried={reread}
          onClose={() => {
            setAsking(null);
            reread();
          }}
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
          returnFocus={returnFocus}
          onClose={() => setAsking(null)}
        />
      )}
    </li>
  );
}
