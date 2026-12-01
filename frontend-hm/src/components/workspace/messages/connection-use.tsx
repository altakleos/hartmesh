"use client";

import {
  connectionCallText,
  useConnectionCall,
} from "@/core/agent-instances/connection-calls";
import { useI18n } from "@/core/i18n/hooks";

/** The company connection a tool call of a synth went through, if it did. */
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
  return call ? connectionCallText(t, call, name) : null;
}
