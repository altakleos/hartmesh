"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Switch } from "@/components/ui/switch";
import { ServiceName } from "@/components/workspace/connections/parts";
import { usePersonName } from "@/components/workspace/person-name";
import { InstanceApiError } from "@/core/agent-instances/api";
import {
  activeConnectionNames,
  isManaged,
  setConnection,
  useInstanceConnections,
  usePersonalGrants,
  type ManagedConnection,
} from "@/core/agent-instances/connections";
import { dateText } from "@/core/agent-instances/dates";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { synthRefusal } from "@/core/agent-instances/refusals";
import type { SynthView } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { entryText, fill, fillEntry } from "@/core/connections/presentation";
import { useI18n } from "@/core/i18n/hooks";
import { usePeople } from "@/core/people/hooks";

type Synth = Pick<
  SynthView,
  | "id"
  | "name"
  | "generation"
  | "access"
  | "status"
  | "sharing"
  | "shared_count"
  | "owner_id"
>;

/** What the synth can reach for the person who writes here. */
export function ConnectionDisclosure({
  instance,
}: {
  instance: { id: string; name: string; generation: number; access?: string };
}) {
  const { t } = useI18n();
  const { data } = useInstanceConnections(instance, true);
  const own = usePersonalGrants(instance, true);
  const names = [
    ...activeConnectionNames(data?.connections ?? []),
    ...own.rows
      .filter((item) => item.granted && item.state === "connected")
      .map((item) =>
        fill(t.connections.synth.activeOwn, { service: item.name }),
      ),
  ];
  const [open, setOpen] = useState(false);
  if (!names.length) return null;
  const copy = t.agentInstances.connections;
  return (
    <>
      <button
        type="button"
        className="control-target block max-w-full text-left text-sm wrap-anywhere underline underline-offset-2"
        onClick={() => setOpen(true)}
      >
        {copy.active(instance.name, names.join(", "))}
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{copy.heading}</DialogTitle>
            <DialogDescription>
              {copy.disclosure(instance.name)}
            </DialogDescription>
          </DialogHeader>
        </DialogContent>
      </Dialog>
    </>
  );
}

/** One line, for a person the synth is shared with. */
export function ConnectionsReadOnly({ instance }: { instance: Synth }) {
  const { t } = useI18n();
  const copy = t.synths.connections;
  const { data, query } = useInstanceConnections(instance);
  const owner = usePersonName(instance.owner_id ?? "", true);
  if (query.isPending) return <p role="status">{t.common.loading}</p>;
  if (!data)
    return <p role="alert">{t.agentInstances.connections.loadFailed}</p>;
  const names = activeConnectionNames(data.connections).join(", ");
  return (
    <p>
      {!names
        ? copy.companyNone(instance.name)
        : instance.owner_id === null
          ? copy.companyReadOnlyOwnerless(instance.name, names)
          : copy.companyReadOnly(instance.name, owner ?? "…", names)}
    </p>
  );
}

export function OwnerConnections({
  instance,
  disabled = false,
}: {
  instance: Synth;
  disabled?: boolean;
}) {
  const access = useInstanceConnections(instance);
  return (
    <ConnectionControls
      key={access.scope}
      instance={instance}
      disabled={disabled}
      access={access}
    />
  );
}
function ConnectionControls({
  instance,
  disabled,
  access,
}: {
  instance: Synth;
  disabled: boolean;
  access: ReturnType<typeof useInstanceConnections>;
}) {
  const { t, locale } = useI18n();
  const copy = t.agentInstances.connections;
  const { user } = useAuth();
  const client = useQueryClient();
  const items = access.data?.connections.filter(isManaged) ?? [];
  const people = usePeople(
    items.flatMap(({ given_by }) =>
      given_by && given_by !== user?.id ? [given_by] : [],
    ),
  );
  const [choice, setChoice] = useState<ManagedConnection | null>(null);
  const [changing, setChanging] = useState<string | null>(null);
  const [error, setError] = useState<string>();
  const owner = useRef<AbortController | null>(null);
  useLayoutEffect(() => () => owner.current?.abort(), []);
  const canWrite =
    !disabled &&
    !!user &&
    hasCeiling(user.permissions, "agents:write") &&
    instance.access === "owner";
  const selected = choice && items.find((row) => row.id === choice.id);
  const unchanged =
    !!selected && JSON.stringify(selected) === JSON.stringify(choice);
  async function change(row: ManagedConnection, give: boolean) {
    if (!canWrite || owner.current || (give && (!row.can_give || !unchanged)))
      return;
    const request = new AbortController();
    owner.current = request;
    setChanging(row.id);
    setError(undefined);
    try {
      await setConnection(instance.id, row.id, give, request.signal);
    } catch (failure) {
      if (!request.signal.aborted)
        setError(
          (failure instanceof InstanceApiError
            ? synthRefusal(t, failure.reason, {
                name: instance.name,
                isOwner: true,
                owner: t.people.you,
              })
            : null) ?? copy.writeFailed,
        );
    } finally {
      if (!request.signal.aborted) {
        setChoice(null);
        await Promise.all([
          access.query.refetch(),
          client.invalidateQueries({ queryKey: ["mcpConfig"] }),
        ]);
        if (!request.signal.aborted) {
          setChanging(null);
          owner.current = null;
        }
      }
    }
  }
  return (
    <div className="space-y-3">
      <p>{copy.intro(instance.name)}</p>
      {access.query.isPending ? (
        <p role="status">{t.common.loading}</p>
      ) : access.query.isError ? (
        <p role="alert">
          {copy.loadFailed}{" "}
          <Button variant="outline" onClick={() => void access.query.refetch()}>
            {t.agentInstances.refresh}
          </Button>
        </p>
      ) : !items.length ? (
        <p>{copy.empty}</p>
      ) : (
        <>
          <p className="text-muted-foreground text-sm">{copy.adminControl}</p>
          {items.some((row) => row.given) && (
            <p>{copy.disclosure(instance.name)}</p>
          )}
          <ul className="space-y-2">
            {items.map((row) => {
              const reason =
                row.reason === "agent-credential" &&
                user?.system_role !== "admin"
                  ? copy.credentialReserved
                  : row.reason && Object.hasOwn(copy.reasons, row.reason)
                    ? copy.reasons[row.reason]
                    : copy.unsupported;
              const date = row.given_at ? dateText(row.given_at, locale) : null;
              const person = row.given_by
                ? people.get(row.given_by)?.person
                : null;
              const by =
                row.given_by && row.given_by === user?.id
                  ? t.people.youInline
                  : person?.active
                    ? person.name?.trim()
                      ? person.name.trim()
                      : person.email
                    : null;
              return (
                <li
                  data-theme-part="card"
                  key={row.id}
                  className="space-y-1 rounded-lg border p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    {row.service_name ? (
                      <ServiceName
                        row={{
                          name: row.service_name,
                          picture: row.picture,
                          glyph: row.glyph,
                        }}
                      />
                    ) : (
                      <span className="font-medium">{row.name}</span>
                    )}
                    <Switch
                      aria-label={row.service_name ?? row.name}
                      checked={row.given}
                      disabled={
                        !canWrite ||
                        changing !== null ||
                        (!row.given && !row.can_give)
                      }
                      onCheckedChange={(give) => {
                        setError(undefined);
                        if (give) setChoice(row);
                        else void change(row, false);
                      }}
                    />
                  </div>
                  {row.host && (
                    <p className="text-muted-foreground text-xs">{row.host}</p>
                  )}
                  {row.account_label && user?.system_role === "admin" && (
                    <p>
                      {fill(t.connections.agent.account, {
                        account: row.account_label,
                      })}
                    </p>
                  )}
                  {row.description && <p>{row.description}</p>}
                  {row.limited && (
                    <p className="[overflow-wrap:anywhere]">
                      {fillEntry(
                        entryText(
                          row.limit_note,
                          locale === "zh-CN" ? "zh" : "en",
                        ) ?? t.connections.limit.company,
                        {
                          service: row.service_name ?? row.name,
                          product: t.pages.appName,
                        },
                      )}
                    </p>
                  )}
                  {row.given && date && (
                    <p>{by ? copy.givenBy(by, date) : copy.givenOn(date)}</p>
                  )}
                  {row.reason && (
                    <p>
                      {typeof reason === "function"
                        ? reason(instance.name)
                        : reason}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      <Dialog
        open={choice !== null}
        onOpenChange={(open) => {
          if (!open && !changing) setChoice(null);
        }}
      >
        <DialogContent className="max-h-[85dvh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              {copy.giveTitle(
                instance.name,
                choice?.service_name ?? choice?.name ?? "",
              )}
            </DialogTitle>
            <DialogDescription>
              {copy.giveScope(instance.name)}
            </DialogDescription>
          </DialogHeader>
          <p>{copy.giveData(instance.name)}</p>
          <p>{copy.giveAccount}</p>
          <p>{copy.brief(instance.name)}</p>
          {instance.sharing === "shared" && (
            <p>{copy.members(instance.shared_count + 1, instance.name)}</p>
          )}
          {!unchanged && <p role="alert">{copy.changed}</p>}
          <DialogFooter>
            <Button
              variant="outline"
              disabled={changing !== null}
              onClick={() => setChoice(null)}
            >
              {t.common.cancel}
            </Button>
            <Button
              disabled={!canWrite || !unchanged || changing !== null}
              onClick={() => {
                if (selected) void change(selected, true);
              }}
            >
              {copy.give}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
