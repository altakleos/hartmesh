"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { signIn } from "@/core/connections/api";
import {
  useConnectionAction,
  useConnectionCopy,
  useConnections,
} from "@/core/connections/hooks";
import type { SuggestedService } from "@/core/connections/presentation";

import { ServiceTile } from "./parts";

export function SuggestedConnection({
  card,
  threadId,
}: {
  card: SuggestedService;
  threadId: string;
}) {
  const storageKey = `connections.dismissed.${threadId}.${card.callId}`;
  const [dismissed, dismiss] = useState(false);
  const query = useConnections();
  const row = query.data?.services.find(
    (entry) => entry.service_id === card.serviceId,
  );
  const name = row?.name ?? card.serviceName;
  const { copy, fmt, language, t } = useConnectionCopy(name);
  const { run, busy, error } = useConnectionAction(
    name,
    query.data?.administrator === true,
  );
  let hidden = dismissed;
  try {
    hidden ||= window.localStorage.getItem(storageKey) === "1";
  } catch {
    // The active conversation can still dismiss the offer with storage disabled.
  }
  if (hidden || !query.isFetchedAfterMount || !query.data || query.isError)
    return null;
  if (row?.personal?.state === "connected")
    return <p>{fmt(copy.suggest.connected)}</p>;
  if (
    !query.data.sign_in ||
    row?.status !== "on" ||
    row.personal ||
    row.offered.personal !== "sign-in"
  )
    return <p>{fmt(copy.suggest.unavailable)}</p>;
  return (
    <aside
      data-theme-part="card"
      className="my-2 space-y-2 rounded-lg border p-3 text-sm"
    >
      <h4 className="flex items-center gap-3 font-medium">
        <ServiceTile name={name} picture={row.picture} glyph={row.glyph} />
        {fmt(copy.suggest.title)}
      </h4>
      {row.description && <p>{row.description[language]}</p>}
      <p>{fmt(copy.suggest.body)}</p>
      <div className="flex gap-2">
        <Button
          size="sm"
          disabled={busy}
          onClick={() =>
            void run((signal) =>
              signIn(card.serviceId, "personal", false, signal),
            )
          }
        >
          {busy ? t.common.loading : copy.connect}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={busy}
          onClick={() => {
            dismiss(true);
            try {
              window.localStorage.setItem(storageKey, "1");
            } catch {
              /* In-memory dismissal remains available. */
            }
          }}
        >
          {copy.suggest.notNow}
        </Button>
      </div>
      {error && <p role="alert">{error}</p>}
    </aside>
  );
}
