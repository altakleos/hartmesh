import { AIModelsRefusal } from "@/core/ai-models/api";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";

/**
 * For an act the server refused: asks who the reader is now, so that the page
 * of somebody who lost the administrator role becomes a colleague's, and says
 * so where the server said it. A refusal at the request carries no code.
 */
export function useLostRole() {
  const { refreshUser } = useAuth();
  const { t } = useI18n();
  return (reason: unknown) => {
    if (!(reason instanceof AIModelsRefusal)) return;
    const lost = reason.code === "not_administrator";
    if (lost || reason.status === 403) void refreshUser();
    return lost ? t.connections.refusals["not-administrator"] : undefined;
  };
}
