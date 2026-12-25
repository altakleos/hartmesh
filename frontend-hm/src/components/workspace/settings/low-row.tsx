import type { ComponentProps, ReactNode, Ref } from "react";

import { cn } from "@/lib/utils";

export interface LowRowLink {
  /** Which act it is, where another can come to stand before it. */
  id?: string;
  label: string;
  /** What a screen reader hears, where it is more than the label and the subject. */
  spoken?: string;
  /** Opens in a tab of its own. */
  href?: string;
  /** Keeps its place, and does nothing yet. */
  held?: boolean;
  onClick?: (button: HTMLButtonElement) => void;
  marks?: Record<`data-${string}`, string>;
  /** For a link that is a button. */
  buttonRef?: Ref<HTMLButtonElement>;
}

/**
 * The inner grid aligns the tile and control with the main label and status.
 * Group actions so they wrap as a unit. Keep feedback outside that grid to
 * preserve the control position. Callers manage focus after a failed action.
 */
export function LowRow({
  name,
  picture,
  mark,
  aside,
  state,
  links = [],
  linksBelow = false,
  linkSubject,
  separator = ": ",
  control,
  warning,
  refusal,
  children,
  className,
  ...item
}: Omit<ComponentProps<"li">, "children"> & {
  name: ReactNode;
  picture?: ReactNode;
  mark?: ReactNode;
  /** At the end of the name's first line; below it only where the name has no room. */
  aside?: ReactNode;
  state?: ReactNode;
  /** Named after each link for a screen reader, where rows repeat a label. */
  linkSubject?: string;
  separator?: string;
  links?: LowRowLink[];
  /** The links stand under the state, also where both would fit in one line. */
  linksBelow?: boolean;
  control?: ReactNode;
  warning?: ReactNode;
  refusal?: ReactNode;
  /** Stands under the row: sentences with buttons of their own. */
  children?: ReactNode;
}) {
  const under = picture ? "col-start-2" : "col-start-1";
  const title = (
    <div
      className={cn(
        "flex flex-wrap items-center gap-x-[8px] gap-y-[4px]",
        // Grows with the text: large on a narrow screen, `aside` goes below
        // instead of leaving the name a letter a line.
        aside && "min-w-[min(100%,8rem)] flex-1",
      )}
    >
      <bdi className="min-w-0 text-sm font-medium [overflow-wrap:anywhere]">
        {name}
      </bdi>
      {mark}
    </div>
  );
  return (
    <li
      {...item}
      className={cn(
        "border-border grid gap-x-[12px] border-b py-3 last:border-b-0",
        picture
          ? "grid-cols-[auto_minmax(0,1fr)_auto]"
          : "grid-cols-[minmax(0,1fr)_auto]",
        className,
      )}
    >
      <div className="col-span-full grid grid-cols-subgrid items-center">
        {/* In pixels, as the gaps are: large text keeps its room on a narrow screen,
            and letters stay inside the picture. */}
        {picture && (
          <div className="flex text-[length:min(1em,16px)] [--spacing:4px]">
            {picture}
          </div>
        )}
        <div className="min-w-0">
          {aside ? (
            // Not by the baseline: of a button with several lines, WebKit takes the last.
            <div className="flex flex-wrap items-start gap-x-[8px]">
              {title}
              <span className="ms-auto shrink-0 text-sm">{aside}</span>
            </div>
          ) : (
            title
          )}
          {(Boolean(state) || links.length > 0) && (
            <div className="flex flex-wrap items-center gap-x-[12px]">
              {state && (
                <span
                  className={cn(
                    "text-muted-foreground min-w-0 text-xs [overflow-wrap:anywhere]",
                    linksBelow && "basis-full",
                  )}
                >
                  {state}
                </span>
              )}
              {links.length > 0 && (
                <span
                  className={cn(
                    "flex max-w-full shrink-0 flex-wrap gap-x-[12px] gap-y-[4px]",
                    // The targets keep their height; only the row gets lower.
                    // In pixels like the targets, or large text would overlap.
                    linkSubject && "-my-[6px]",
                  )}
                >
                  {links.slice(0, 2).map((link, place) => {
                    const shared = {
                      ...link.marks,
                      "aria-label":
                        link.spoken ??
                        (linkSubject
                          ? link.label + separator + linkSubject
                          : undefined),
                      className: cn(
                        "control-target text-xs underline underline-offset-2",
                        // The row takes 6 pixels of the padding back, also
                        // from a text of several lines. So the target reaches
                        // over the state above it, and the frame of the focus
                        // stands inside it, around the words.
                        linkSubject &&
                          "text-primary py-[8px] text-left font-medium outline-none! after:pointer-events-none after:absolute after:inset-x-0 after:inset-y-[10px] after:outline-offset-2 after:outline-(--action) focus-visible:after:outline-2",
                        link.held && "text-muted-foreground cursor-default",
                      ),
                    };
                    // A label can change while its button holds the focus.
                    const key = link.id ?? place;
                    return link.href ? (
                      <a
                        key={key}
                        {...shared}
                        className={cn(
                          shared.className,
                          "inline-flex items-center",
                        )}
                        href={link.href}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        {link.label}
                      </a>
                    ) : (
                      <button
                        key={key}
                        ref={link.buttonRef}
                        type="button"
                        {...shared}
                        aria-disabled={link.held ? true : undefined}
                        onClick={(event) => {
                          if (!link.held) link.onClick?.(event.currentTarget);
                        }}
                      >
                        {link.label}
                      </button>
                    );
                  })}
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
      {children && (
        <div
          className={cn(
            under,
            "col-end-[-1] mt-1 min-w-0 space-y-1 text-sm [overflow-wrap:anywhere]",
          )}
        >
          {children}
        </div>
      )}
    </li>
  );
}
