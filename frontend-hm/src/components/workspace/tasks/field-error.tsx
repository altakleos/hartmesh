import { TriangleAlertIcon } from "lucide-react";
import type { ReactNode } from "react";

export function FieldError({
  id,
  children,
}: {
  id: string;
  children?: ReactNode;
}) {
  if (!children) return null;
  return (
    <p id={id} className="text-bad text-sm wrap-anywhere">
      <TriangleAlertIcon aria-hidden className="mr-1 inline size-4" />
      {children}
    </p>
  );
}
