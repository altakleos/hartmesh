import type { ComponentProps } from "react";
import type { ExtraProps } from "streamdown";

import { cn } from "@/lib/utils";

// Keep the top-level Markdown style, but reserve level one for the page.
export function MessageHeading({
  node: _node,
  className,
  ...props
}: ComponentProps<"h1"> & ExtraProps) {
  return (
    <h2
      {...props}
      data-streamdown="heading-1"
      className={cn("mt-6 mb-2 text-3xl font-semibold", className)}
    />
  );
}
