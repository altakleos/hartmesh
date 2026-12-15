import {
  CircleCheckIcon,
  OctagonXIcon,
  TriangleAlertIcon,
  UsersIcon,
} from "lucide-react";
import { type ReactNode } from "react";

import { cn } from "@/lib/utils";

const states = {
  incomplete: { Icon: TriangleAlertIcon, color: "bg-warn-bg text-warn" },
  failed: { Icon: OctagonXIcon, color: "bg-bad-bg text-bad" },
  kept: { Icon: CircleCheckIcon, color: "bg-ok-bg text-ok" },
  shared: { Icon: UsersIcon, color: "bg-accent text-foreground" },
};

export function StatusBlock({
  kind,
  title,
  children,
  action,
  inlineTitle = false,
  className,
  ...props
}: Omit<React.ComponentProps<"div">, "title"> & {
  kind: keyof typeof states;
  title: ReactNode;
  action?: ReactNode;
  inlineTitle?: boolean;
}) {
  const { Icon, color } = states[kind];

  return (
    <div
      className={cn(
        "rounded-[var(--card-radius)] p-4 text-sm",
        color,
        className,
      )}
      {...props}
    >
      <div className="flex min-w-0 items-start gap-2">
        <Icon aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
        <div className="min-w-0 wrap-anywhere">
          {inlineTitle ? (
            <p>
              <strong>{title}</strong> {children}
            </p>
          ) : (
            <>
              <p className="font-semibold">{title}</p>
              {children}
            </>
          )}
        </div>
      </div>
      {action && <div className="mt-2 ml-7">{action}</div>}
    </div>
  );
}
