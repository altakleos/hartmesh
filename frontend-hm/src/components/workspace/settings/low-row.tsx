import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * The inner grid aligns the tile and control with the main label and status.
 * Group actions so they wrap as a unit. Keep feedback outside that grid to
 * preserve the control position. Callers manage focus after a failed action.
 */
export function LowRow({
  name,
  picture,
  mark,
  state,
  links = [],
  linkSubject,
  separator = ": ",
  control,
  warning,
  refusal,
}: {
  name: ReactNode;
  picture?: ReactNode;
  mark?: ReactNode;
  state?: ReactNode;
  /** Named after each link for a screen reader, where rows repeat a label. */
  linkSubject?: string;
  separator?: string;
  links?: { label: string; onClick: (button: HTMLButtonElement) => void }[];
  control?: ReactNode;
  warning?: ReactNode;
  refusal?: ReactNode;
}) {
  const under = picture ? "col-start-2" : "col-start-1";
  return (
    <li
      className={cn(
        "border-border grid gap-x-3 border-b py-3 last:border-b-0",
        picture
          ? "grid-cols-[auto_minmax(0,1fr)_auto]"
          : "grid-cols-[minmax(0,1fr)_auto]",
      )}
    >
      <div className="col-span-full grid grid-cols-subgrid items-center">
        {picture && <div className="flex">{picture}</div>}
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <bdi className="min-w-0 text-sm font-medium [overflow-wrap:anywhere]">
              {name}
            </bdi>
            {mark}
          </div>
          {(Boolean(state) || links.length > 0) && (
            <div className="flex flex-wrap items-center gap-x-3">
              {state && (
                <span className="text-muted-foreground min-w-0 text-xs [overflow-wrap:anywhere]">
                  {state}
                </span>
              )}
              {links.length > 0 && (
                <span
                  className={cn(
                    "flex max-w-full shrink-0 flex-wrap gap-x-3 gap-y-1",
                    // The targets keep their height; only the row gets lower.
                    linkSubject && "-my-1.5",
                  )}
                >
                  {links.slice(0, 2).map((link, place) => (
                    <button
                      // A label can change while its button holds the focus.
                      key={place}
                      type="button"
                      aria-label={
                        linkSubject
                          ? link.label + separator + linkSubject
                          : undefined
                      }
                      onClick={(event) => link.onClick(event.currentTarget)}
                      className={cn(
                        "control-target text-xs underline underline-offset-2",
                        linkSubject && "text-primary text-left font-medium",
                      )}
                    >
                      {link.label}
                    </button>
                  ))}
                </span>
              )}
            </div>
          )}
        </div>
        {control && <div className="flex justify-end">{control}</div>}
      </div>
      {warning && (
        <p className={cn(under, "text-warn col-end-[-1] mt-1 text-sm")}>
          {warning}
        </p>
      )}
      {refusal && (
        <p
          role="alert"
          className={cn(under, "text-bad col-end-[-1] mt-1 text-sm")}
        >
          {refusal}
        </p>
      )}
    </li>
  );
}
