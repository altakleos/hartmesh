"use client";

import { useSearchParams } from "next/navigation";

import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

/** What the skill creation route asks for. Home has nothing here. */
export function Welcome({ className }: { className?: string }) {
  const { t } = useI18n();
  const searchParams = useSearchParams();

  if (searchParams.get("mode") !== "skill") {
    return null;
  }

  return (
    <div
      className={cn(
        "mx-auto flex w-full max-w-full flex-col items-center gap-2 px-4 py-4 text-center sm:px-8",
        className,
      )}
    >
      <div className="max-w-full text-2xl font-bold">
        ✨ {t.welcome.createYourOwnSkill} ✨
      </div>
      <p className="text-muted-foreground max-w-full text-sm text-wrap break-words whitespace-pre-line">
        {t.welcome.createYourOwnSkillDescription}
      </p>
    </div>
  );
}
