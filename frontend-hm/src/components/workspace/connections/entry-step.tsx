import { Fragment } from "react";

import { fillEntry } from "@/core/connections/presentation";
import { validateProviderSupportURL } from "@/core/features/api";

export function EntryStep({
  text,
  values,
}: {
  text: string;
  values: Record<string, string | number>;
}) {
  return text
    .split(/(\*\*[^*]+\*\*)/g)
    .map((piece, index) =>
      index % 2 ? (
        <strong key={index}>{fillEntry(piece.slice(2, -2), values)}</strong>
      ) : (
        <Fragment key={index}>{fillEntry(piece, values)}</Fragment>
      ),
    );
}

export function guideLink(value: string) {
  if (value.length > 200 || value.includes("#")) return null;
  const href = validateProviderSupportURL(value);
  if (!href) return null;
  const host = new URL(href).hostname;
  return /^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z](?:[a-z0-9-]*[a-z0-9])?$/i.test(
    host,
  )
    ? href
    : null;
}
