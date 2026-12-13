"use client";

import { useI18n } from "@/core/i18n/hooks";
import { pictureOf } from "@/core/telegram-bots/picture";
import { cn } from "@/lib/utils";

export function AgentAvatar({
  instance,
  className,
}: {
  instance: { id: string; name: string };
  className?: string;
}) {
  const { t } = useI18n();
  const { initials } = pictureOf(instance.name, instance.id);
  return (
    <span
      role="img"
      aria-label={t.synths.avatar.label}
      className={cn(
        "bg-accent text-primary inline-flex size-10 shrink-0 items-center justify-center rounded-xl text-sm font-semibold",
        className,
      )}
    >
      <span aria-hidden>{initials}</span>
    </span>
  );
}
