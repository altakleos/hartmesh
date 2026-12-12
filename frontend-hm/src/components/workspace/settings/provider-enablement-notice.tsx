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
  const { providerName, supportURL } = useBranding();
  return (
    <p className="text-muted-foreground text-sm">
      {t.settings.providerEnablement}{" "}
      {supportURL && (
        <a
          href={supportURL}
          target="_blank"
          rel="noopener noreferrer"
          className={cn("underline", supportLinkClassName)}
        >
          {providerName
            ? t.workspace.providerSupport(providerName)
            : t.workspace.contactSupport}
        </a>
      )}
    </p>
  );
}
