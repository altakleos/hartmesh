"use client";

import { useI18n } from "@/core/i18n/hooks";

interface RememberSessionOptionProps {
  checked: boolean;
  setup?: boolean;
  onCheckedChange: (checked: boolean) => void;
}

export function RememberSessionOption({
  checked,
  setup = false,
  onCheckedChange,
}: RememberSessionOptionProps) {
  const { t } = useI18n();

  return (
    <label className="text-muted-foreground flex items-start gap-2 text-sm">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onCheckedChange(event.currentTarget.checked)}
        className="mt-1"
      />
      <span>
        <span className="text-foreground block font-semibold">
          {setup ? t.login.setupRememberMe : t.login.rememberMe}
        </span>
        <span className={setup ? undefined : "text-[13px]"}>
          {setup
            ? t.login.setupRememberMeDescription
            : t.login.rememberMeDescription}
        </span>
      </span>
    </label>
  );
}
