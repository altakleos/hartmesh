"use client";

import { usePersonName } from "@/components/workspace/person-name";
import {
  connectionCallText,
  useConnectionCall,
} from "@/core/agent-instances/connection-calls";
import { useAuth } from "@/core/auth/AuthProvider";
import { useConnections } from "@/core/connections/hooks";
import { signInOpen, vendorOf } from "@/core/connections/presentation";
import { useBranding } from "@/core/features/hooks";
import { useProductName } from "@/core/i18n/context";
import { useI18n } from "@/core/i18n/hooks";

/** The connection a tool call of a synth went through, if it did. */
export function ConnectionUse({
  threadId,
  runId,
  callId,
  name,
}: {
  threadId: string;
  runId: string;
  callId: string;
  name: string;
}) {
  const { t } = useI18n();
  const call = useConnectionCall(threadId, runId, callId);
  const { user } = useAuth();
  const product = useProductName();
  const { providerLabel } = useBranding();
  const person = usePersonName(call?.owner ?? "", true);
  // The record says why it was refused then, not whether signing in works now.
  const { data } = useConnections(call?.reason === "private-not-allowed");
  const service = data?.services.find((row) => row.name === call?.connection);
  if (!call || (call.owner && (!user || !person))) return null;
  return connectionCallText(t, call, name, {
    viewer: user?.id ?? "",
    person: person ?? "",
    product,
    admin: user?.system_role === "admin",
    provider: providerLabel ?? undefined,
    vendor: service && vendorOf(service),
    canSignIn: service?.status === "on" && !data?.reason && signInOpen(service),
  });
}
