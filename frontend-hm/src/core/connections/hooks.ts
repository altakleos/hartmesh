"use client";
import {
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { useLayoutEffect, useRef, useState } from "react";

import { InstanceApiError } from "@/core/agent-instances/api";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import type { Translations } from "@/core/i18n/locales/types";

import { loadConnections } from "./api";
import { fill, valueIn } from "./presentation";
import type { Connections, Unavailability } from "./types";
export const connectionKey = (
  id: string | undefined,
  role: string | undefined,
) => ["connections", id, role] as const;
export function useConnections(enabled = true) {
  const { user } = useAuth();
  return useQuery({
    queryKey: connectionKey(user?.id, user?.system_role),
    queryFn: ({ signal }) => loadConnections(signal),
    enabled: enabled && !!user,
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: "always",
  });
}
/** Reads a list again. Null: it no longer has what is looked for. Undefined: it could not be read. */
export async function readAgain<List, Found>(
  client: QueryClient,
  queryKey: readonly unknown[],
  find: (list: List) => Found | null | undefined,
): Promise<Found | null | undefined> {
  await client.invalidateQueries({ queryKey, exact: true });
  const list = client.getQueryState<List>(queryKey);
  return list?.status === "success" && list.data
    ? (find(list.data) ?? null)
    : undefined;
}
type Copy = Translations["connections"];
export function availabilityText(
  copy: Copy,
  reason: Unavailability,
  admin: boolean,
) {
  if (!admin) return copy.unavailable.notice;
  switch (reason) {
    case "no-public-host":
      return copy.unavailable.noPublicHostForAdmin;
    case "no-database":
      return copy.unavailable.noDatabaseForAdmin;
    case "no-secret":
      return copy.unavailable.noSecretForAdmin;
    default:
      return copy.refusals["sign-in-unavailableForAdmin"] ?? copy.actionFailed;
  }
}
export function refusal(
  copy: Copy,
  code: string | undefined,
  admin: boolean,
  extra: Record<string, unknown> = {},
) {
  if (
    code === "sign-in-unavailable" &&
    (extra.cause === "no-secret" ||
      extra.cause === "no-database" ||
      extra.cause === "no-public-host")
  )
    return availabilityText(copy, extra.cause, admin);
  if (admin && code === "setup-needed" && extra.cause === "secret-unreadable")
    return (
      copy.refusals["setup-neededSecretUnreadableForAdmin"] ?? copy.actionFailed
    );
  return (
    (admin ? valueIn(copy.refusals, code + "ForAdmin") : undefined) ??
    valueIn(copy.refusals, code) ??
    copy.actionFailed
  );
}
export function useConnectionCopy(service = "", vendor = service) {
  const { t, locale } = useI18n();
  const { providerName, providerLabel, supportURL } = useBranding();
  const provider = providerLabel ?? t.agentInstances.administratorSupport;
  const fmt = (
    sentence: string,
    values: Record<string, string | number> = {},
  ) =>
    fill(sentence, {
      service,
      name: service,
      vendor,
      product: t.pages.appName,
      provider,
      ...values,
    });
  return {
    t,
    copy: t.connections,
    fmt,
    locale,
    language: locale === "zh-CN" ? ("zh" as const) : ("en" as const),
    provider,
    providerName,
    supportURL,
  };
}
/** Mutations and their feedback belong to a single mounted identity and row. */
export function useConnectionAction(
  service: string,
  admin: boolean,
  vendor = service,
) {
  const { copy, fmt } = useConnectionCopy(service, vendor);
  const { user } = useAuth();
  const client = useQueryClient();
  const owner = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useLayoutEffect(() => () => owner.current?.abort(), []);
  async function run<T>(
    work: (signal: AbortSignal) => Promise<T>,
    success?: (value: T) => void,
    options?: {
      setup?: boolean;
      /** Puts the answer into the list. Nothing then waits for the next read. */
      update?: (data: Connections, value: T) => Connections;
      /** What a refusal of this act says, by its reason, where that is more than elsewhere. */
      said?: Record<string, string>;
      /** What a fault without a reason says. */
      failed?: string;
      /** The {name} in a refusal, where it is not the service. */
      name?: string;
    },
  ) {
    if (owner.current) return;
    const abort = new AbortController();
    owner.current = abort;
    const queryKey = connectionKey(user?.id, user?.system_role);
    const update = options?.update;
    setBusy(true);
    setError("");
    try {
      const result = await work(abort.signal);
      if (!abort.signal.aborted) {
        if (update)
          client.setQueryData<Connections>(
            queryKey,
            (data) => data && update(data, result),
          );
        success?.(result);
      }
    } catch (err) {
      if (!abort.signal.aborted) {
        const e = err instanceof InstanceApiError ? err : null;
        let text =
          valueIn(options?.said ?? {}, e?.reason) ??
          (options?.setup && e?.reason === "setup-needed"
            ? copy.setup.secretNeeded
            : !e?.reason && options?.failed
              ? options.failed
              : refusal(copy, e?.reason, admin, e?.extra));
        text = fmt(text, {
          name:
            typeof e?.extra.name === "string"
              ? e.extra.name
              : (options?.name ?? service),
        });
        if (
          admin &&
          e?.reason === "registration-refused" &&
          typeof e.extra.service_message === "string"
        )
          text +=
            " " +
            fmt(copy.return.serviceSaid, { detail: e.extra.service_message });
        setError(text);
      }
    } finally {
      if (!abort.signal.aborted) {
        const read = Promise.all([
          client.invalidateQueries({ queryKey }),
          client.invalidateQueries({
            queryKey: ["features", user?.id, user?.system_role],
          }),
        ]);
        if (!update) await read;
        if (!abort.signal.aborted) {
          owner.current = null;
          setBusy(false);
        }
      }
    }
  }
  return { busy, error, setError, run };
}
