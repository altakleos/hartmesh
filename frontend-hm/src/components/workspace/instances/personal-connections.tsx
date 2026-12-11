"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { Switch } from "@/components/ui/switch";
import { ServiceName } from "@/components/workspace/connections/parts";
import { InstanceApiError } from "@/core/agent-instances/api";
import {
  changePersonalGrant,
  usePersonalGrants,
} from "@/core/agent-instances/connections";
import type { SynthView } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { refusal, useConnectionCopy } from "@/core/connections/hooks";
import { entryText, fill, fillEntry } from "@/core/connections/presentation";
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
        <ul className="divide-y">
          {grants.rows.map((row) => {
            const state = {
              connected: "connected",
              "needs-reconnect": "needsReconnect",
              "switched-off": "switchedOff",
              "no-longer-offered": "noLongerOffered",
            } as const;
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
              <li
                key={row.service_id}
                className="flex items-center justify-between gap-4 py-3"
              >
                <div>
                  <ServiceName row={row} />
                  {row.account_label && (
                    <div className="text-sm">{row.account_label}</div>
                  )}
                  <div className="text-muted-foreground text-sm">
                    {t.connections.state[state[row.state]]}
                  </div>
                  {limit && (
                    <p className="text-sm [overflow-wrap:anywhere]">
                      {fillEntry(limit, values)}
                    </p>
                  )}
                </div>
                <Switch
                  aria-label={fill(copy.switchLabel, {
                    name: instance.name,
                    service: row.name,
                  })}
                  checked={row.granted}
                  disabled={
                    pending ||
                    row.state === "switched-off" ||
                    row.state === "no-longer-offered" ||
                    (!feature.connections && !row.granted)
                  }
                  onCheckedChange={(value) =>
                    void change(row.service_id, row.name, value)
                  }
                />
              </li>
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
