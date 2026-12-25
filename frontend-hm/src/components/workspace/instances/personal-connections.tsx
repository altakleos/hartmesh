"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { Switch } from "@/components/ui/switch";
import { ServiceTile } from "@/components/workspace/connections/parts";
import { LowRow } from "@/components/workspace/settings/low-row";
import { InstanceApiError } from "@/core/agent-instances/api";
import {
  changePersonalGrant,
  usePersonalGrants,
  type PersonalGrant,
  type PersonalGrantList,
} from "@/core/agent-instances/connections";
import { readOnOtherList } from "@/core/agent-instances/needed-services";
import type { SynthView } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { refusal, useConnectionCopy } from "@/core/connections/hooks";
import {
  entryText,
  fill,
  fillEntry,
  stateText,
} from "@/core/connections/presentation";
import { useAgentInstances } from "@/core/features";

import { ChangePersonalChoice } from "./service-choice";

type Synth = Pick<
  SynthView,
  "id" | "name" | "generation" | "access" | "sharing"
>;

export function PersonalConnections({ instance }: { instance: Synth }) {
  const grants = usePersonalGrants(instance);
  return (
    <Controls
      key={JSON.stringify(grants.key)}
      instance={instance}
      grants={grants}
    />
  );
}
function Controls({
  instance,
  grants,
}: {
  instance: Synth;
  grants: ReturnType<typeof usePersonalGrants>;
}) {
  const { t, fmt, language, locale } = useConnectionCopy();
  const { user } = useAuth();
  const feature = useAgentInstances();
  const client = useQueryClient();
  const copy = t.connections.synth;
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [choosing, setChoosing] = useState<PersonalGrant | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const item = useRef<HTMLElement | null>(null);
  const live = useRef<AbortController | null>(null);
  useEffect(() => () => live.current?.abort(), []);
  async function change(service: string, name: string, enable: boolean) {
    if (live.current) return;
    const owner = new AbortController();
    live.current = owner;
    setPending(true);
    setError(null);
    try {
      await changePersonalGrant(instance.id, service, enable, owner.signal);
      if (!owner.signal.aborted)
        await client.invalidateQueries({ queryKey: grants.key });
    } catch (cause) {
      if (owner.signal.aborted) return;
      const failure = cause instanceof InstanceApiError ? cause : undefined;
      const reason = failure?.reason;
      if (!failure) {
        // The answer was lost on its way: the list says what became of it.
        await client.invalidateQueries({ queryKey: grants.key, exact: true });
        const list = client.getQueryData<PersonalGrantList>(grants.key);
        const now = list?.connections.find((row) => row.service_id === service);
        if (owner.signal.aborted || now?.granted === enable) return;
      }
      if (reason === "not-available" || reason === "unavailable")
        setError(t.synths.refusals[reason]);
      else
        setError(
          fmt(
            refusal(
              t.connections,
              reason,
              user?.system_role === "admin",
              failure?.extra,
            ),
            { service: name },
          ),
        );
      if (reason === "not-connected")
        await client.invalidateQueries({ queryKey: grants.key, exact: true });
    } finally {
      readOnOtherList(client, instance.id, "needed-services");
      if (!owner.signal.aborted) {
        live.current = null;
        setPending(false);
      }
    }
  }
  return (
    <div className="space-y-3">
      <p>{fill(copy.intro, { name: instance.name })}</p>
      {instance.sharing === "shared" && (
        <p>{fill(copy.memory, { name: instance.name })}</p>
      )}
      {!feature.connections && <p>{t.synths.refusals["not-available"]}</p>}
      {grants.query.isPending ? (
        <p role="status">{t.common.loading}</p>
      ) : grants.query.isError ? (
        <p role="alert">{t.agentInstances.connections.loadFailed}</p>
      ) : grants.rows.length === 0 ? (
        <p>{copy.empty}</p>
      ) : (
        <ul>
          {grants.rows.map((row) => {
            const values = {
              name: instance.name,
              service: row.name,
              product: t.pages.appName,
            };
            const limit =
              row.limited &&
              (entryText(row.limit_note, language) ??
                (instance.sharing === "shared"
                  ? t.connections.limit.sharedSynth
                  : t.connections.limit.personal));
            const chosen =
              row.granted &&
              row.choice &&
              entryText(row.choices?.[row.choice].name, language);
            // A saved choice that nothing can honour any more can still be taken back.
            const unavailable =
              row.state === "switched-off" ||
              (row.state === "no-longer-offered" &&
                !(row.granted && row.choice !== undefined));
            return (
              <LowRow
                key={row.service_id}
                name={row.name}
                picture={
                  <ServiceTile
                    name={row.name}
                    picture={row.picture}
                    glyph={row.glyph}
                  />
                }
                state={
                  <>
                    {chosen && (
                      <>
                        <strong>{fillEntry(chosen, values)}</strong>
                        {" · "}
                      </>
                    )}
                    {[row.account_label, stateText(t.connections, row.state)]
                      .filter(Boolean)
                      .join(" · ")}
                  </>
                }
                linksBelow
                linkSubject={row.name}
                separator={locale === "zh-CN" ? "：" : ": "}
                links={
                  row.granted && row.choices
                    ? [
                        {
                          label: copy.choice.change,
                          onClick: (button) => {
                            if (live.current) return;
                            opener.current = button;
                            item.current = button.closest("li");
                            setChoosing(row);
                          },
                        },
                      ]
                    : []
                }
                control={
                  <Switch
                    aria-label={fill(copy.switchLabel, {
                      name: instance.name,
                      service: row.name,
                    })}
                    checked={row.granted}
                    disabled={
                      unavailable || (!feature.connections && !row.granted)
                    }
                    aria-disabled={pending}
                    onClick={(event) =>
                      // WebKit leaves the focus elsewhere when a button is pressed.
                      event.currentTarget.focus({ preventScroll: true })
                    }
                    onCheckedChange={(value) =>
                      void change(row.service_id, row.name, value)
                    }
                  />
                }
              >
                {limit && <p>{fillEntry(limit, values)}</p>}
              </LowRow>
            );
          })}
        </ul>
      )}
      {choosing?.choices && (
        <ChangePersonalChoice
          instance={instance}
          // As the list has it now, while there is still something to choose.
          row={
            grants.rows.find(
              (row) =>
                row.service_id === choosing.service_id &&
                row.granted &&
                row.choices,
            ) ?? choosing
          }
          words={choosing.choices}
          listKey={grants.key}
          returnFocus={opener}
          onClose={() => {
            // Without its switch the link is gone, and the switch is what is left.
            if (!opener.current?.isConnected)
              opener.current =
                item.current?.querySelector<HTMLElement>("[role=switch]") ??
                null;
            setChoosing(null);
          }}
        />
      )}
      {error && <p role="alert">{error}</p>}
      <p className="text-muted-foreground text-sm">
        {fill(copy.removedNote, { name: instance.name })}
      </p>
    </div>
  );
}
