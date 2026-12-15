"use client";

import { type ComponentProps, useEffect, useRef, useState } from "react";
import type { ExtraProps } from "streamdown";

import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

export function ReplyTable({
  children,
  className,
  hint,
  focusable = false,
}: ComponentProps<"table"> &
  ExtraProps & { hint?: string; focusable?: boolean }) {
  const { t } = useI18n();
  const viewport = useRef<HTMLDivElement>(null);
  const table = useRef<HTMLTableElement>(null);
  const [layout, setLayout] = useState({ wide: false, end: false, name: "" });

  useEffect(() => {
    const box = viewport.current;
    const grid = table.current;
    if (!box || !grid) return;
    const name =
      grid.caption?.textContent?.trim() ??
      Array.from(grid.tHead?.querySelectorAll("th") ?? [])
        .map((cell) => cell.textContent?.trim())
        .filter(Boolean)
        .join(", ");
    const update = () => {
      const maxScroll = box.scrollWidth - box.clientWidth;
      setLayout({
        wide: maxScroll > 1,
        end: Math.abs(box.scrollLeft) >= maxScroll - 1,
        name,
      });
    };
    const observer = new ResizeObserver(update);
    observer.observe(box);
    observer.observe(grid);
    box.addEventListener("scroll", update, { passive: true });
    update();
    return () => {
      observer.disconnect();
      box.removeEventListener("scroll", update);
    };
  }, [children]);

  return (
    <div className="min-w-0">
      <div className="border-border relative overflow-hidden rounded-lg border">
        <div
          ref={viewport}
          className="focus-visible:ring-ring overflow-x-auto focus-visible:ring-2 focus-visible:ring-inset"
          role={focusable || layout.wide ? "region" : undefined}
          aria-label={
            focusable || layout.wide
              ? t.reply.tableName(layout.name)
              : undefined
          }
          tabIndex={focusable || layout.wide ? 0 : undefined}
        >
          <table
            ref={table}
            className={cn(
              "bg-surface w-full min-w-max border-separate border-spacing-0 text-sm",
              "[&_td]:border-border [&_td]:border-b [&_td]:px-3 [&_td]:py-2",
              "[&_th]:bg-muted [&_th]:px-3 [&_th]:py-2 [&_th]:text-left",
              "[&_tr:last-child_td]:border-b-0",
              layout.wide &&
                "[&_td:first-child]:bg-surface [&_tr>*:first-child]:sticky [&_tr>*:first-child]:start-0 [&_tr>*:first-child]:z-10 [&_tr>*:first-child]:max-w-[min(16rem,65vw)] [&_tr>*:first-child]:wrap-anywhere",
              className,
            )}
          >
            {children}
          </table>
        </div>
        {layout.wide && !layout.end && (
          <div
            className="from-surface/0 to-surface pointer-events-none absolute inset-y-0 end-0 z-20 w-6 bg-linear-to-r"
            aria-hidden="true"
          />
        )}
      </div>
      {layout.wide && (
        <p className="text-muted-foreground mt-2 text-xs" role="status">
          {layout.end ? t.reply.tableEnd : (hint ?? t.reply.tableHint)}
        </p>
      )}
    </div>
  );
}
