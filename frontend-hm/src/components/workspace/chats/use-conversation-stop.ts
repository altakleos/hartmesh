import { useEffect, useRef, useState } from "react";

import { conversationStopAllowed } from "@/core/agent-instances/conversation-presentation";
import { hasCeiling } from "@/core/agent-instances/presentation";
import type {
  ConversationKind,
  SynthDetail,
} from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import type { AgentThread } from "@/core/threads/types";

export interface ConversationStopOptions {
  threadId: string;
  binding: AgentThread["agent_instance"];
  detail: SynthDetail | null;
  kind: ConversationKind | null;
  legacy: boolean;
  streaming: boolean;
  stopStream: () => Promise<void>;
}
interface Owner {
  key: string;
  active: boolean;
}

/** Stops the reply that is running here; the service decides whether it may. */
export function useConversationStop(options: ConversationStopOptions) {
  const { user } = useAuth();
  const { t } = useI18n();
  const { threadId, binding, detail, kind, legacy, streaming } = options;
  const allowed = binding
    ? conversationStopAllowed({
        detail,
        kind,
        userId: user?.id,
        canCancel: hasCeiling(user?.permissions, "runs:cancel"),
      })
    : legacy;
  const key = JSON.stringify([
    user?.id,
    user?.system_role,
    user?.permissions,
    threadId,
    binding?.id,
    detail?.access,
    allowed,
  ]);
  const lifetime = useRef<Owner>({ key, active: true });
  if (lifetime.current.key !== key) {
    lifetime.current.active = false;
    lifetime.current = { key, active: true };
  }
  const owner = lifetime.current;
  useEffect(() => {
    owner.active = true;
    return () => {
      owner.active = false;
    };
  }, [owner]);
  const current = useRef(options);
  current.current = options;
  const busyOwner = useRef<Owner | null>(null);
  const [state, setState] = useState<{
    owner: Owner;
    busy: boolean;
    message: string | null;
  } | null>(null);
  const own = state?.owner === owner ? state : null;
  useEffect(() => {
    if (!streaming)
      setState((value) =>
        value?.owner === owner && value.message === null ? null : value,
      );
  }, [owner, streaming]);
  const clear = () => setState(null);
  const stop = async () => {
    if (
      !owner.active ||
      !allowed ||
      !current.current.streaming ||
      busyOwner.current === owner
    )
      return;
    const live = () => owner.active && lifetime.current === owner;
    busyOwner.current = owner;
    setState({ owner, busy: true, message: null });
    let message: string | null = null;
    try {
      await options.stopStream();
    } catch {
      message = t.agentInstances.operationError;
    } finally {
      if (busyOwner.current === owner) busyOwner.current = null;
      if (live()) setState({ owner, busy: false, message });
    }
  };
  return {
    allowed,
    busy: own?.busy ?? false,
    message: own?.message ?? null,
    stop,
    clear,
  };
}
