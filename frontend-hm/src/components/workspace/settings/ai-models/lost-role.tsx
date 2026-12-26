import { AIModelsRefusal } from "@/core/ai-models/api";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";

/**
 * The accounts refused an act here. Reading who they are again builds the whole
 * product anew where the role is gone, so this stays outside of it.
 */
const refused = new Set<string>();

export const wasRefused = (id?: string) => !!id && refused.has(id);

/**
 * For an act the server refused: asks who the reader is now, so that the page
 * of somebody who lost the administrator role becomes a colleague's, and says
 * so where the server said it. A refusal at the request carries no code.
 */
export function useLostRole() {
  const { user, refreshUser } = useAuth();
  const { t } = useI18n();
  return (reason: unknown) => {
    if (!(reason instanceof AIModelsRefusal)) return;
    const lost = reason.code === "not_administrator";
    if (lost || reason.status === 403) {
      if (user) refused.add(user.id);
      void refreshUser();
    }
    return lost ? t.connections.refusals["not-administrator"] : undefined;
  };
}

const focus = (node: HTMLElement | null) => node?.focus();

/** What stands where the page was, for whoever was refused on it. */
export function LostRole({ children }: { children: string }) {
  const { t } = useI18n();
  return (
    <div
      role="status"
      data-lost-role
      tabIndex={-1}
      ref={focus}
      className="space-y-2 text-sm"
    >
      <p>{t.connections.refusals["not-administrator"]}</p>
      <p>{children}</p>
    </div>
  );
}
