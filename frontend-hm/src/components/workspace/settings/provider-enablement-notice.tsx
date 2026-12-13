"use client";

import { useBranding } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

export function ProviderEnablementNotice({
  supportLinkClassName = "control-target inline-flex max-w-full items-center [overflow-wrap:anywhere]",
}: {
  supportLinkClassName?: string;
}) {
  const { t } = useI18n();
  const { administrator, providerName, supportURL } = useBranding();
  return (
    <p className="text-muted-foreground text-sm">
      {administrator
        ? t.settings.providerEnablement
        : t.settings.customizationUnavailable}{" "}
      {providerName && supportURL && (
        <a
          href={supportURL}
          target="_blank"
          rel="noopener noreferrer"
          className={cn("underline", supportLinkClassName)}
        >
          {t.workspace.providerSupport(providerName)}
        </a>
      )}
    </p>
  );
}
