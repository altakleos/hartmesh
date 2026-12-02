"use client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { ProviderSupportLink } from "@/components/workspace/instances/execution-notice";
import { SettingsSection } from "@/components/workspace/settings/settings-section";
import { ToolSettingsPage } from "@/components/workspace/settings/tool-settings-page";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  availabilityText,
  useConnectionCopy,
  useConnections,
} from "@/core/connections/hooks";
import { serviceGroups, valueIn } from "@/core/connections/presentation";
import type { Connections, Scope } from "@/core/connections/types";
import { usePeople } from "@/core/people/hooks";

import { AccountRow } from "./account-row";
import { ServiceName } from "./parts";
import { ServiceAdminRow } from "./service-admin-row";
import { returnNoticeKey } from "./workspace-return";
export function ConnectionsSettingsPage() {
  const { user } = useAuth();
  return user ? (
    <Page
      key={JSON.stringify([user.id, user.system_role])}
      id={user.id}
      role={user.system_role}
    />
  ) : null;
}
function Page({ id, role }: { id: string; role: string }) {
  const q = useConnections();
  const { copy, fmt, t, provider, providerName, supportURL } =
    useConnectionCopy();
  const client = useQueryClient();
  const [message, notify] = useState("");
  const { data: notice } = useQuery<string>({
    queryKey: returnNoticeKey(id, role),
    queryFn: () => "",
    enabled: false,
  });
  const [claimedNotice, setClaimedNotice] = useState("");
  useEffect(() => {
    if (notice) {
      setClaimedNotice(notice);
      client.setQueryData(returnNoticeKey(id, role), null);
    }
  }, [notice, client, id, role]);
  const data = q.isError ? undefined : q.data;
  const admin = role === "admin" && (data?.administrator ?? false);
  const reason = data?.reason ?? null;
  return (
    <SettingsSection
      title={copy.page.title}
      description={fmt(copy.page.description)}
    >
      <div className="space-y-6">
        {(notice ?? claimedNotice) && (
          <p role="status">{notice ?? claimedNotice}</p>
        )}
        {q.isPending && <p role="status">{t.common.loading}</p>}
        {q.isError && (
          <div role="alert">
            {copy.loadFailed}{" "}
            <Button variant="outline" onClick={() => void q.refetch()}>
              {copy.retry}
            </Button>
          </div>
        )}
        {reason && (
          <aside className="space-y-1 rounded border p-3">
            <p>{availabilityText(copy, reason, admin)}</p>
            {!admin && reason === "no-secret" && <p>{copy.unavailable.kept}</p>}
            {admin && (
              <>
                <p>{t.agentInstances.unavailable.next(provider)}</p>
                <ProviderSupportLink
                  provider={providerName}
                  supportURL={supportURL}
                />
                <p>{t.agentInstances.unavailable.reference(reason)}</p>
              </>
            )}
          </aside>
        )}
        {data && reason !== "no-database" && (
          <Catalogue data={data} admin={admin} id={id} notify={notify} />
        )}
        {message && <p role="status">{message}</p>}
        {(admin || (q.isError && role === "admin")) && (
          <ToolSettingsPage
            serviceIds={q.data?.services.map((row) => row.service_id)}
          />
        )}
      </div>
    </SettingsSection>
  );
}
function Catalogue({
  data,
  admin,
  id,
  notify,
}: {
  data: Connections;
  admin: boolean;
  id: string;
  notify: (s: string) => void;
}) {
  const { copy, t } = useConnectionCopy();
  const actorIDs = admin
    ? data.services.flatMap((row) =>
        [
          row.enabled_by,
          row.setup?.set_by,
          row.company && "connected_by" in row.company
            ? row.company.connected_by
            : null,
        ].filter((p): p is string => !!p && p !== "host:operator" && p !== id),
      )
    : [];
  const people = usePeople(actorIDs);
  const person = (actor: string | null) => {
    if (actor === id) return t.people.youInline;
    const p = actor && people.get(actor)?.person;
    return p
      ? p.active
        ? p.name?.trim()
          ? p.name
          : p.email
        : t.people.former
      : t.people.unknown;
  };
  const readonlyCompany = data.services.filter(
    (s) =>
      (s.status === "on" || s.status === "being-set-up") &&
      (s.company?.state === "connected" ||
        s.company?.state === "needs-reconnect"),
  );
  function rows(scope: Scope | "services") {
    const groups = serviceGroups(data.services, scope, data.reason);
    const noPersonal = !data.services.some((s) => s.personal);
    return groups.map(([category, items]) => (
      <Fragment
        key={JSON.stringify([
          category,
          scope === "company" && items[0]?.status !== "on",
        ])}
      >
        {category && (
          <h4 className="text-muted-foreground mt-4 text-sm font-medium">
            {valueIn(copy.category, category) ?? category}
          </h4>
        )}
        <ul className="space-y-2">
          {items.map((row) =>
            scope === "services" ? (
              <ServiceAdminRow
                key={row.service_id + ":" + (row.setup?.client_id ?? "")}
                row={row}
                others={data.services}
                address={data.return_address}
                person={person}
                notify={notify}
              />
            ) : (
              <AccountRow
                key={row.service_id}
                row={row}
                scope={scope}
                reason={data.reason}
                admin={admin}
                person={person}
                notify={notify}
                first={scope === "personal" && noPersonal}
              />
            ),
          )}
        </ul>
      </Fragment>
    ));
  }
  const own = rows("personal"),
    company = admin ? rows("company") : [];
  return (
    <>
      {admin && (
        <header>
          <h3 className="font-semibold">{copy.admin.yourHeading}</h3>
          <p>{copy.admin.yourHelp}</p>
        </header>
      )}
      {own.length ? own : <p>{admin ? copy.admin.yourEmpty : copy.empty}</p>}
      {admin ? (
        <>
          <section className="space-y-2">
            <h3 className="font-semibold">{copy.company.heading}</h3>
            <p>{copy.company.help}</p>
            {company.length ? company : <p>{copy.company.empty}</p>}
          </section>
          {data.reason !== "no-secret" && (
            <section className="space-y-2">
              <h3 className="font-semibold">{copy.services.heading}</h3>
              <p>{copy.services.help}</p>
              {rows("services")}
            </section>
          )}
        </>
      ) : (
        data.reason !== "no-secret" &&
        readonlyCompany.length > 0 && (
          <section className="space-y-2">
            <h3 className="font-semibold">{copy.companyView.heading}</h3>
            <p>{copy.companyView.help}</p>
            <ul>
              {readonlyCompany.map((row) => (
                <li
                  key={row.service_id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-sm"
                >
                  <ServiceName row={row} />
                  <span>
                    {row.company?.state === "connected"
                      ? copy.companyView.working
                      : copy.companyView.needsReconnect}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )
      )}
    </>
  );
}
