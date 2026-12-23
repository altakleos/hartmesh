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
  type PersonalGrantList,
} from "@/core/agent-instances/connections";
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
  const { t, fmt, language } = useConnectionCopy();
  const { user } = useAuth();
  const feature = useAgentInstances();
  const client = useQueryClient();
  const copy = t.connections.synth;
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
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
                state={[row.account_label, stateText(t.connections, row.state)]
                  .filter(Boolean)
                  .join(" · ")}
                control={
                  <Switch
                    aria-label={fill(copy.switchLabel, {
                      name: instance.name,
                      service: row.name,
                    })}
                    checked={row.granted}
                    disabled={
                      row.state === "switched-off" ||
                      row.state === "no-longer-offered" ||
                      (!feature.connections && !row.granted)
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
      {error && <p role="alert">{error}</p>}
      <p className="text-muted-foreground text-sm">
        {fill(copy.removedNote, { name: instance.name })}
      </p>
    </div>
  );
}
