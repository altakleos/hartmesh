import type { LucideIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/** One thing to do with a task, in the window behind "More". */
export function MenuAction({
  icon: Icon,
  label,
  hint,
  disabled,
  destructive,
  onClick,
}: {
  icon: LucideIcon;
  label: string;
  hint?: string;
  disabled?: boolean;
  destructive?: boolean;
  onClick: () => void;
}) {
  return (
    <Button
      variant="ghost"
      aria-disabled={disabled}
      onClick={disabled ? undefined : onClick}
      className={cn(
        "h-auto min-h-11 w-full items-center justify-start gap-3 text-left whitespace-normal",
        destructive && "text-bad",
        disabled && "text-muted-foreground cursor-default",
      )}
    >
      <Icon aria-hidden />
      <span className="flex min-w-0 flex-col gap-0.5">
        <span>{label}</span>
        {hint && (
          <span className="text-muted-foreground text-xs font-normal">
            {hint}
          </span>
        )}
      </span>
    </Button>
  );
}
