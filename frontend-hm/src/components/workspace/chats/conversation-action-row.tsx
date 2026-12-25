import type { ComponentProps, ReactNode } from "react";

import { cn } from "@/lib/utils";

export function ConversationActionRow({
  icon,
  detail,
  trailing,
  className,
  children,
  ...props
}: ComponentProps<"button"> & {
  icon: ReactNode;
  detail?: ReactNode;
  /** A mark at the far end of the row. */
  trailing?: ReactNode;
}) {
  return (
    <button
      type="button"
      className={cn(
        "hover:bg-muted focus-visible:bg-muted flex min-h-11 w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left text-sm disabled:opacity-50 [&>svg]:size-4 [&>svg]:shrink-0",
        className,
      )}
      {...props}
    >
      {icon}
      <span className="min-w-0 [overflow-wrap:anywhere]">
        {children}
        {detail && (
          <span className="text-muted-foreground block text-xs">{detail}</span>
        )}
      </span>
      {trailing && (
        <span aria-hidden className="ml-auto shrink-0">
          {trailing}
        </span>
      )}
    </button>
  );
}
