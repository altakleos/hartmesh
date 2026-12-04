"use client";

import { usePersonName } from "@/components/workspace/person-name";
import {
  connectionCallText,
  useConnectionCall,
} from "@/core/agent-instances/connection-calls";
import { useAuth } from "@/core/auth/AuthProvider";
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
  const person = usePersonName(call?.owner ?? "", true);
  if (!call || (call.owner && (!user || !person))) return null;
  return connectionCallText(t, call, name, {
    viewer: user?.id ?? "",
    person: person ?? "",
    product,
  });
}
