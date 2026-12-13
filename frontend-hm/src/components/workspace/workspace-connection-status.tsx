"use client";

import { useAuth } from "@/core/auth/AuthProvider";
import { useI18nContext } from "@/core/i18n/context";
import { ProviderIdentity } from "@/core/product/provider-presentation";
import { cn } from "@/lib/utils";

export function WorkspaceConnectionStatus() {
  const { connectionStatus } = useAuth();
  const { t } = useI18nContext();
  const unreachable = connectionStatus === "unreachable";
  const message = unreachable
    ? t.workspace.connectionUnreachable
    : connectionStatus === "reconnected"
      ? t.workspace.connectionRestored
      : "";

  return (
    <div
      className={cn(
        message &&
          "bg-muted text-foreground shrink-0 border-b px-4 py-2 text-sm break-words",
      )}
    >
      <p role="status" aria-live="polite" className={cn(!message && "sr-only")}>
        {message}
      </p>
      {unreachable && (
        <div className="mt-2 empty:hidden">
          <ProviderIdentity />
        </div>
      )}
    </div>
  );
}
