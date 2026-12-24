import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { synthCopyURL } from "@/core/agent-instances/addresses";
import { noPlaceFor } from "@/core/agent-instances/copies";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useBranding } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";

import { useSynthCreationPause } from "./synth-creation-pause";

/** Leads to the page for a shared copy, or says at the pressed button why there is no place for one. */
export function useSharedCopy() {
  const { user } = useAuth();
  const { t } = useI18n();
  const feature = useAgentInstances();
  const branding = useBranding();
  const client = useQueryClient();
  const { noRoom } = useSynthCreationPause();
  const [pressed, setPressed] = useState(false);
  const offered =
    feature.start === true && hasCeiling(user?.permissions, "agents:write");
  const full =
    offered && feature.execution === "ready"
      ? noPlaceFor(t, feature.synths, {
          noRoom,
          provider: branding.administrator ? branding.providerLabel : null,
        })
      : null;
  return {
    offered,
    noPlace: pressed ? full : null,
    start(id: string, go: (destination: string) => void) {
      if (!full) {
        go(synthCopyURL(id));
        return;
      }
      setPressed(true);
      void client.invalidateQueries({ queryKey: ["features"] });
    },
  };
}
