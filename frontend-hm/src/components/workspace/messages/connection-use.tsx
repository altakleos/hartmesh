"use client";

import { usePersonName } from "@/components/workspace/person-name";
import {
  connectionCallText,
  useConnectionCall,
} from "@/core/agent-instances/connection-calls";
import { usePersonalGrants } from "@/core/agent-instances/connections";
import { useAuth } from "@/core/auth/AuthProvider";
import { useConnections } from "@/core/connections/hooks";
import {
  choiceName,
  signInOpen,
  vendorOf,
} from "@/core/connections/presentation";
import type { ServiceChoices } from "@/core/connections/types";
import { useBranding } from "@/core/features/hooks";
import { useProductName } from "@/core/i18n/context";
import { useI18n } from "@/core/i18n/hooks";

/** The connection a tool call of a synth went through, if it did. */
export function ConnectionUse({
  threadId,
  runId,
  callId,
  instanceId,
  name,
}: {
  threadId: string;
  runId: string;
  callId: string;
  instanceId: string;
  name: string;
}) {
  const { t, locale } = useI18n();
  const call = useConnectionCall(threadId, runId, callId);
  const { user } = useAuth();
  const product = useProductName();
  const { providerLabel } = useBranding();
  const person = usePersonName(call?.owner ?? "", true);
  // The record says why it was refused then, not whether signing in works now.
  const heldBack = call?.reason === "held-back";
  const services = useConnections(
    call?.reason === "private-not-allowed" || (heldBack && !!call?.heldBy),
  );
  const { data } = services;
  const service = data?.services.find((row) => row.name === call?.connection);
  // Only the person's own list names their choice, and only they are told it.
  const own = usePersonalGrants(
    { id: instanceId },
    false,
    heldBack && !!user && call.owner === user.id,
  );
  if (own.query.isLoading || (call?.heldBy && services.isLoading)) return null;
  // Everybody may know what the company's account is limited to.
  const rows: { service_id: string; choices?: ServiceChoices | null }[] =
    call?.heldBy ? (data?.services ?? []) : own.rows;
  const words = rows.find((row) => row.service_id === call?.service)?.choices;
  if (!call || (call.owner && (!user || !person))) return null;
  return connectionCallText(t, call, name, {
    viewer: user?.id ?? "",
    person: person ?? "",
    product,
    admin: user?.system_role === "admin",
    provider: providerLabel ?? undefined,
    vendor: service && vendorOf(service),
    canSignIn: service?.status === "on" && !data?.reason && signInOpen(service),
    choice: choiceName(words, "without", locale === "zh-CN" ? "zh" : "en", {
      service: call.connection,
      product,
    }),
  });
}
