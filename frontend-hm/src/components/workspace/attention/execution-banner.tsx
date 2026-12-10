import { ExecutionNotice } from "@/components/workspace/instances/execution-notice";
import { useBranding, useStorage } from "@/core/features";
import type { AgentInstancesFeature } from "@/core/features/api";

export function AttentionExecutionBanner({
  feature,
}: {
  feature: AgentInstancesFeature;
}) {
  const branding = useBranding();
  const storage = useStorage();
  return (
    <ExecutionNotice
      area="agent"
      reason={feature.reason}
      administrator={branding.administrator}
      provider={branding.providerName}
      supportURL={branding.supportURL}
      storageReason={storage?.reason}
    />
  );
}
