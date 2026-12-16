import * as React from "react";

import { cn } from "@/lib/utils";

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      data-theme-part={
        type &&
        [
          "checkbox",
          "radio",
          "hidden",
          "file",
          "range",
          "button",
          "submit",
          "reset",
          "image",
          "color",
        ].includes(type)
          ? undefined
          : "field"
      }
      className={cn(
        "control-target file:text-foreground placeholder:text-placeholder selection:bg-primary selection:text-primary-foreground border-input bg-surface h-9 w-full min-w-0 rounded-[var(--control-radius)] border px-3 py-1 text-base shadow-xs transition-[color,box-shadow] outline-none file:inline-flex file:h-7 file:border-0 file:bg-transparent file:text-sm file:font-medium disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50",
        "focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]",
        "aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive",
        className,
      )}
      {...props}
    />
  );
}

export { Input };
