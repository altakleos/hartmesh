"use client";
import { useAuth } from "@/core/auth/AuthProvider";
import { fill } from "@/core/connections/presentation";
import { useFeatures } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
export function ConnectionAttention() {
  const { user } = useAuth();
  const q = useFeatures((f) => f.connection_sign_in?.attention ?? 0);
  const { t } = useI18n();
  const count = q.isError ? 0 : (q.data ?? 0);
  if (!user || count < 1) return null;
  const copy = t.connections;
  const sentence =
    user.system_role === "admin"
      ? count === 1
        ? copy.markForAdminOne
        : copy.markForAdmin
      : count === 1
        ? copy.markOne
        : copy.mark;
  return (
    <span
      className="bg-destructive inline-block size-2 shrink-0 rounded-full"
      role="img"
      aria-label={fill(sentence, { count })}
    />
  );
}
