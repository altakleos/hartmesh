"use client";

import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { signIn } from "@/core/connections/api";
import {
  useConnectionAction,
  useConnectionCopy,
  useConnections,
} from "@/core/connections/hooks";
import {
  signInOpen,
  vendorOf,
  type SuggestedService,
} from "@/core/connections/presentation";

import { InPlaceOfCard, ServiceTile, WaitingButton } from "./parts";

export function SuggestedConnection({
  card,
  threadId,
}: {
  card: SuggestedService;
  threadId: string;
}) {
  const storageKey = `connections.dismissed.${threadId}.${card.callId}`;
  const [dismissed, dismiss] = useState(false);
  const pressed = useRef(false);
  const query = useConnections();
  const row = query.data?.services.find(
    (entry) => entry.service_id === card.serviceId,
  );
  const name = row?.name ?? card.serviceName;
  const vendor = row ? vendorOf(row) : name;
  const { copy, fmt, language, t } = useConnectionCopy(name, vendor);
  const { run, busy, error } = useConnectionAction(
    name,
    query.data?.administrator === true,
    vendor,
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
    !signInOpen(row) ||
    row.personal ||
    row.offered.personal !== "sign-in"
  )
    return (
      <InPlaceOfCard
        pressed={pressed}
        error={error}
        sentence={fmt(copy.suggest.unavailable)}
      />
    );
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
        <WaitingButton
          size="sm"
          busy={busy}
          onPress={() => {
            pressed.current = true;
            void run((signal) =>
              signIn(card.serviceId, "personal", false, signal),
            );
          }}
        >
          {busy ? t.common.loading : copy.connect}
        </WaitingButton>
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
