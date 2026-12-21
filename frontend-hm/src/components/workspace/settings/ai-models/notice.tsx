import { useId, type PropsWithChildren } from "react";

import { cn } from "@/lib/utils";

type NoticeProps = PropsWithChildren<{ title: string; failed?: boolean }>;
export function Notice({ title, children, failed }: NoticeProps) {
  const id = useId();
  return (
    <div
      role="group"
      aria-labelledby={id}
      className={cn(
        "flex gap-3 rounded-lg p-3 text-sm [overflow-wrap:anywhere]",
        failed ? "bg-bad-bg" : "bg-warn-bg",
      )}
    >
      <span
        aria-hidden="true"
        className={cn(
          "mt-1.5 size-2 shrink-0 rounded-full",
          failed ? "bg-bad" : "bg-warn",
        )}
      />
      <div className="min-w-0 space-y-2">
        <p id={id} className="font-semibold">
          {title}
        </p>
        {children}
      </div>
    </div>
  );
}
