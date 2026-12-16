import { Pause } from "lucide-react";

import { ExecutionNotice } from "@/components/workspace/instances/execution-notice";
import { useBranding, useStorage } from "@/core/features";
import type { AgentInstancesFeature } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";

export function AttentionExecutionBanner({
  feature,
}: {
  feature: AgentInstancesFeature;
}) {
  const { t } = useI18n();
  const branding = useBranding();
  const storage = useStorage();
  return (
    <div
      role="status"
      className="relative mx-4 mt-5 space-y-1 rounded-xl bg-amber-500/15 p-3 pl-10 text-sm wrap-anywhere [&>div>p:first-child]:font-semibold"
    >
      <Pause
        aria-hidden
        className="absolute top-3 left-3 size-4 text-amber-800 dark:text-amber-300"
      />
      <ExecutionNotice
        announce={false}
        area="agent"
        reason={feature.reason}
        administrator={branding.administrator}
        provider={branding.providerName}
        supportURL={branding.supportURL}
        storageReason={storage?.reason}
      />
      <p>{t.attention.unavailableStill}</p>
    </div>
  );
}
