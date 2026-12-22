"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { useAuth } from "@/core/auth/AuthProvider";
import { signIn } from "@/core/connections/api";
import {
  useConnections,
  useConnectionAction,
  useConnectionCopy,
} from "@/core/connections/hooks";
import {
  canReconnect,
  signInReturnPath,
} from "@/core/connections/presentation";
import type { ReconnectCard, Connections } from "@/core/connections/types";

import { stateHelp } from "./account-row";
import { CompanyWarning, ServiceTile } from "./parts";
export function ReconnectCards({ cards }: { cards: ReconnectCard[] }) {
  const { user } = useAuth();
  if (!user) return null;
  const visible = cards.filter(
    (c) => c.scope === "company" || c.owner_user_id === user.id,
  );
  return visible.length ? (
    <Confirmed
      key={JSON.stringify([user.id, user.system_role])}
      cards={visible}
      admin={user.system_role === "admin"}
    />
  ) : null;
}
function Confirmed({
  cards,
  admin,
}: {
  cards: ReconnectCard[];
  admin: boolean;
}) {
  const q = useConnections();
  // A stale cached view may belong to a connection that has since changed.
  if (!q.data || q.isError || !q.isFetchedAfterMount) return null;
  return (
    <>
      {cards.map((c) => (
        <Card
          key={JSON.stringify([c.scope, c.service_id, c.owner_user_id])}
          card={c}
          data={q.data}
          admin={admin && q.data.administrator}
        />
      ))}
    </>
  );
}
function Card({
  card,
  data,
  admin,
}: {
  card: ReconnectCard;
  data: Connections;
  admin: boolean;
}) {
  const row = data.services.find((s) => s.service_id === card.service_id);
  const name = row?.name ?? card.service_name;
  const c = row?.[card.scope];
  const { copy, fmt, t } = useConnectionCopy(name);
  const { run, busy, error, setError } = useConnectionAction(name, admin);
  const [confirm, setConfirm] = useState(false);
  const router = useRouter();
  let body = copy.card.gone,
    action = false;
  if (c?.state === "connected") body = copy.card.done;
  else if (row && c?.state === "needs-reconnect") {
    if (card.scope === "company" && !admin) body = copy.card.askAdmin;
    else if ("method" in c) {
      if (canReconnect(row, c, admin)) {
        body =
          card.scope === "company"
            ? copy.card.reconnectCompany
            : copy.card.reconnectOwn;
        action =
          !data.reason ||
          (c.method === "key" && data.reason === "no-public-host");
      } else body = stateHelp(copy, row, c, admin);
    }
  }
  function start() {
    void run(
      (signal) => signIn(card.service_id, card.scope, false, signal),
      () => setConfirm(false),
      // Nothing changes here yet, and nothing waits for the next read.
      { update: (data) => data },
    );
  }
  return (
    <aside
      data-theme-part="card"
      className="my-2 space-y-2 rounded-lg border p-3 text-sm"
    >
      <h4 className="flex items-center gap-3 font-medium">
        <ServiceTile name={name} picture={row?.picture} glyph={row?.glyph} />
        {fmt(copy.card.reconnectTitle)}
      </h4>
      <p>{fmt(body)}</p>
      {action && (
        <Button
          size="sm"
          disabled={busy}
          onClick={() => {
            if (c && "method" in c && c.method === "key")
              router.push(
                signInReturnPath(
                  window.location.pathname,
                  window.location.search,
                  true,
                ),
              );
            else if (card.scope === "company") {
              setError("");
              setConfirm(true);
            } else start();
          }}
        >
          {busy ? t.common.loading : copy.reconnect}
        </Button>
      )}
      {error && !confirm && <p role="alert">{error}</p>}
      {confirm && action && row && (
        <CompanyWarning
          row={row}
          busy={busy}
          error={error}
          onConfirm={start}
          onClose={() => {
            setConfirm(false);
            setError("");
          }}
        />
      )}
    </aside>
  );
}
