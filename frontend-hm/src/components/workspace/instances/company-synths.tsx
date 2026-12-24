"use client";

import { useInfiniteQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { BreadcrumbItem, BreadcrumbPage } from "@/components/ui/breadcrumb";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { PeoplePicker } from "@/components/workspace/people-picker";
import { PersonIdentity } from "@/components/workspace/person-identity";
import {
  usePersonName,
  usePersonNames,
} from "@/components/workspace/person-name";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { InstanceApiError, operationID } from "@/core/agent-instances/api";
import { dateText } from "@/core/agent-instances/dates";
import { SYNTH_NOTICES } from "@/core/agent-instances/notices";
import { synthRefusal } from "@/core/agent-instances/refusals";
import {
  assignOwners,
  getCompanySynths,
  MAX_SHARED_SYNTHS,
  type AssignOwners,
  type AssignResult,
  type CompanySynths,
  type OwnerlessSynth,
} from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  useAgentInstances,
  useBranding,
  useDocumentTitle,
} from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import type { Person } from "@/core/people/api";
import { usePublicProvider } from "@/core/product/provider-presentation";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

const PAGE = 100;

export function CompanySynthsPage() {
  const { user } = useAuth();
  const { t } = useI18n();
  const feature = useAgentInstances();
  const copy = t.synths.company;
  useDocumentTitle(copy.title, t.pages.appName);
  return (
    <WorkspaceContainer>
      <WorkspaceHeader
        breadcrumbSection={{
          label: t.synths.list.title,
          href: "/workspace/synths",
        }}
      >
        <BreadcrumbItem>
          <BreadcrumbPage>{copy.title}</BreadcrumbPage>
        </BreadcrumbItem>
      </WorkspaceHeader>
      <WorkspaceBody>
        <div className="mx-auto h-full w-full max-w-5xl space-y-8 overflow-y-auto p-6">
          <h1 className="text-2xl font-semibold">{copy.title}</h1>
          {feature.isLoading ? (
            <p role="status">{t.agentInstances.loading}</p>
          ) : !feature.known || !feature.enabled ? (
            <p>{t.sidebar.synthsUnavailable}</p>
          ) : !feature.administrator ? (
            <p>{t.synths.refusals["not-administrator"]}</p>
          ) : (
            <Company
              key={`${user?.id}:${user?.system_role}:${user?.permissions?.join(",")}`}
            />
          )}
        </div>
      </WorkspaceBody>
    </WorkspaceContainer>
  );
}

type List = "ownerless" | "shared";
interface Chosen {
  id: string;
  name: string;
  reason?: OwnerlessSynth["ownerless_reason"];
}

function Company() {
  const { user } = useAuth();
  const { t } = useI18n();
  const { administrator: supportVisible } = usePublicProvider();
  const copy = t.synths.company;
  const client = useQueryClient();
  const query = useInfiniteQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      "company-page",
    ],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => getCompanySynths(pageParam, signal),
    getNextPageParam: (page, _pages, offset) =>
      offset + PAGE < page.counts.ownerless ? offset + PAGE : undefined,
    retry: false,
    staleTime: 0,
  });
  const [selection, setSelection] = useState<{ list: List; ids: string[] }>({
    list: "ownerless",
    ids: [],
  });
  const [assigning, setAssigning] = useState<{
    list: List;
    chosen: Chosen[];
  }>();
  const pages = query.isError ? undefined : query.data?.pages;
  const last = pages?.at(-1);
  if (query.isPending) return <p role="status">{t.agentInstances.loading}</p>;
  if (!pages || !last)
    return (
      <>
        <p role="alert">
          {query.error instanceof InstanceApiError &&
          query.error.reason === "not-administrator"
            ? t.synths.refusals["not-administrator"]
            : t.agentInstances.operationError}
        </p>
        <Button variant="outline" onClick={() => void query.refetch()}>
          {t.agentInstances.refresh}
        </Button>
      </>
    );
  const { counts, shared } = last;
  const ownerless = pages.flatMap((page) => page.ownerless);
  function toggle(list: List, id: string, checked: boolean) {
    // Selecting in one list clears the selection in the other.
    setSelection((current) => {
      const ids = current.list === list ? current.ids : [];
      return {
        list,
        ids: checked ? [...ids, id] : ids.filter((value) => value !== id),
      };
    });
  }
  const selected = (list: List) =>
    selection.list === list ? selection.ids : [];
  const chosen = (list: List): Chosen[] =>
    selected(list).flatMap((id): Chosen[] => {
      const row =
        list === "ownerless"
          ? ownerless.find((item) => item.id === id)
          : undefined;
      if (row) return [{ id, name: row.name, reason: row.ownerless_reason }];
      const item =
        list === "shared" ? shared.find((value) => value.id === id) : undefined;
      return item ? [{ id, name: item.name }] : [];
    });
  const full = (list: List, id: string) =>
    selected(list).length >= MAX_SHARED_SYNTHS && !selected(list).includes(id);
  return (
    <>
      <section className="space-y-2">
        <p role="status">
          {counts.in_use > counts.allowed
            ? copy.over(counts.in_use, counts.allowed)
            : copy.total(counts.in_use, counts.allowed)}
        </p>
        {supportVisible && (
          <p className="text-muted-foreground text-sm">{copy.providerOnly}</p>
        )}
      </section>
      <PerPerson people={counts.people} />
      <section aria-label={copy.ownerless} className="space-y-3">
        <h2 className="text-lg font-semibold">{copy.ownerless}</h2>
        {!ownerless.length ? (
          <p>{copy.none}</p>
        ) : (
          <>
            <p className="text-muted-foreground text-sm">
              {copy.ownerlessNote}
            </p>
            <ul className="space-y-2">
              {ownerless.map((row) => (
                <OwnerlessRow
                  key={row.id}
                  row={row}
                  checked={selected("ownerless").includes(row.id)}
                  disabled={full("ownerless", row.id)}
                  toggle={(checked) => toggle("ownerless", row.id, checked)}
                />
              ))}
            </ul>
            {query.hasNextPage && (
              <Button
                variant="outline"
                disabled={query.isFetchingNextPage}
                onClick={() => void query.fetchNextPage()}
              >
                {t.agentInstances.more}
              </Button>
            )}
          </>
        )}
        {chosen("ownerless").length > 0 && (
          <Button
            onClick={() =>
              setAssigning({ list: "ownerless", chosen: chosen("ownerless") })
            }
          >
            {copy.assign}
          </Button>
        )}
      </section>
      <section aria-label={copy.sharedTitle} className="space-y-3">
        <h2 className="text-lg font-semibold">{copy.sharedTitle}</h2>
        {!shared.length ? (
          <p>{copy.sharedNone}</p>
        ) : (
          <ul className="space-y-2">
            {shared.map((row) => (
              <SharedRow
                key={row.id}
                row={row}
                checked={selected("shared").includes(row.id)}
                disabled={full("shared", row.id)}
                toggle={(checked) => toggle("shared", row.id, checked)}
              />
            ))}
          </ul>
        )}
        {chosen("shared").length > 0 && (
          <Button
            onClick={() =>
              setAssigning({ list: "shared", chosen: chosen("shared") })
            }
          >
            {copy.changeOwner}
          </Button>
        )}
      </section>
      {assigning && (
        <AssignDialog
          list={assigning.list}
          chosen={assigning.chosen}
          close={() => setAssigning(undefined)}
          changed={() => {
            setSelection({ list: assigning.list, ids: [] });
            void client.invalidateQueries({ queryKey: ["agent-instances"] });
            void client.invalidateQueries({ queryKey: [SYNTH_NOTICES] });
          }}
        />
      )}
    </>
  );
}

function PerPerson({ people }: { people: CompanySynths["counts"]["people"] }) {
  const { t, locale } = useI18n();
  const { administrator, providerName } = useBranding();
  const copy = t.synths.company;
  const names = usePersonNames(people.map((person) => person.user_id));
  if (!people.length) return null;
  const rows = people
    .map((person) => ({ ...person, name: names.get(person.user_id) ?? "…" }))
    .sort((a, b) => a.name.localeCompare(b.name, locale));
  return (
    <section className="space-y-2" aria-label={copy.perPerson}>
      <h2 className="text-lg font-semibold">{copy.perPerson}</h2>
      <table className="w-full text-left text-sm">
        <thead>
          <tr>
            <th scope="col" className="py-1">
              {copy.person}
            </th>
            <th scope="col" className="py-1">
              {copy.owned}
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((person) => (
            <tr key={person.user_id} className="border-t">
              <td className="py-1 break-words">
                {person.name}
                {person.account_off && ` ${copy.accountOff}`}
              </td>
              <td className="py-1">{person.owned}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-muted-foreground text-sm">{copy.perPersonNote}</p>
      {administrator && people.some((person) => person.account_off) && (
        <p className="text-muted-foreground text-sm">
          {copy.accountOffNote(providerName)}
        </p>
      )}
    </section>
  );
}

interface RowProps {
  checked: boolean;
  disabled: boolean;
  toggle: (checked: boolean) => void;
}

function OwnerlessRow({
  row,
  checked,
  disabled,
  toggle,
}: RowProps & { row: OwnerlessSynth }) {
  const { t, locale } = useI18n();
  const copy = t.synths.company;
  const id = useId();
  const previous = usePersonName(row.previous_owner_id ?? "", true) ?? "…";
  return (
    <li data-theme-part="card" className="rounded border">
      <label className="flex items-start gap-3 p-3">
        <input
          aria-labelledby={id}
          type="checkbox"
          checked={checked}
          disabled={disabled}
          onChange={(event) => toggle(event.target.checked)}
        />
        <div className="min-w-0">
          <span id={id} className="font-medium break-words">
            {row.name}
          </span>
          {row.status === "suspended" && (
            <Badge variant="outline" className="ml-2">
              {t.synths.card.paused}
            </Badge>
          )}
          <p className="text-muted-foreground flex flex-wrap gap-x-3 text-sm">
            <span>
              {row.shared_count === 0
                ? copy.sharedWithNobody
                : t.synths.card.sharedWith(row.shared_count)}
            </span>
            <span>{copy.previous(previous)}</span>
            <span>{copy.since(dateText(row.ownerless_since, locale))}</span>
            {row.ownerless_reason && (
              <span>
                {row.ownerless_reason === "account-off"
                  ? copy.reasonOff
                  : copy.reasonLeft}
              </span>
            )}
          </p>
        </div>
      </label>
    </li>
  );
}

function SharedRow({
  row,
  checked,
  disabled,
  toggle,
}: RowProps & { row: CompanySynths["shared"][number] }) {
  const { t } = useI18n();
  const id = useId();
  const owner = usePersonName(row.owner_id, true) ?? "…";
  return (
    <li data-theme-part="card" className="rounded border">
      <label className="flex items-start gap-3 p-3">
        <input
          aria-labelledby={id}
          type="checkbox"
          checked={checked}
          disabled={disabled}
          onChange={(event) => toggle(event.target.checked)}
        />
        <div className="min-w-0">
          <span id={id} className="font-medium break-words">
            {row.name}
          </span>
          <p className="text-muted-foreground text-sm">
            {t.synths.card.owner(owner)}
          </p>
        </div>
      </label>
    </li>
  );
}

function AssignDialog({
  list,
  chosen,
  close,
  changed,
}: {
  list: List;
  chosen: Chosen[];
  close: () => void;
  changed: () => void;
}) {
  const { t } = useI18n();
  const copy = t.synths.company;
  const capture = useSpaceActionSignal();
  const [person, setPerson] = useState<Person | null>(null);
  const [results, setResults] = useState<AssignResult[]>();
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [message, setMessage] = useState<string>();
  const [unconfirmed, setUnconfirmed] = useState(false);
  const operation = useRef<AssignOwners | null>(null);
  // The sentences speak of a third person, so the reader is named too.
  const given = person?.name?.trim();
  const name = given?.length ? given : (person?.email ?? "");
  const title = list === "ownerless" ? copy.assignTitle : copy.changeTitle;

  async function submit() {
    if (busyRef.current || !person) return;
    busyRef.current = true;
    setBusy(true);
    setMessage(undefined);
    // Sent again unchanged until its outcome is known.
    operation.current ??= {
      operation_id: operationID(),
      instance_ids: chosen.map((item) => item.id),
      owner_id: person.id,
    };
    const signal = capture();
    try {
      const answer = await awaitAbortable(
        assignOwners(operation.current, signal),
        signal,
      );
      signal.throwIfAborted();
      operation.current = null;
      setUnconfirmed(false);
      setResults(answer.results);
      changed();
    } catch (error) {
      if (signal.aborted) return;
      const refused = error instanceof InstanceApiError;
      setUnconfirmed(!refused);
      if (refused) operation.current = null;
      setMessage(
        refused
          ? error.reason === "not-administrator"
            ? t.synths.refusals["not-administrator"]
            : t.agentInstances.operationError
          : t.agentInstances.unconfirmed,
      );
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }

  function line(item: Chosen) {
    const result = results?.find((value) => value.instance_id === item.id);
    if (result?.outcome === "done") return copy.assigned(item.name, name);
    const refusal =
      result?.reason === "lifecycle-pending"
        ? t.synths.refusals["lifecycle-pending"].administrator(item.name)
        : synthRefusal(
            t,
            result?.reason,
            { name: item.name, isOwner: false, owner: null },
            { person: name },
          );
    return `${item.name}: ${refusal ?? t.agentInstances.operationError}`;
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busyRef.current) close();
      }}
    >
      <DialogContent
        className="max-h-[90dvh] overflow-y-auto"
        aria-describedby={undefined}
        showCloseButton={!busy}
      >
        <DialogTitle>{title(chosen.length)}</DialogTitle>
        {results ? (
          <ul className="space-y-1 text-sm" role="status">
            {chosen.map((item) => (
              <li key={item.id}>{line(item)}</li>
            ))}
          </ul>
        ) : (
          <>
            <PeoplePicker
              includeSelf
              value={person}
              disabled={busy || unconfirmed}
              onChange={setPerson}
            />
            {person && <PersonIdentity person={person} />}
            {list === "ownerless" ? (
              <div className="space-y-2 text-sm">
                <p>{copy.assignGets}</p>
                {chosen.some((item) => item.reason === "account-off") && (
                  <p>{copy.assignPreviousKeeps}</p>
                )}
              </div>
            ) : (
              person && <p className="text-sm">{copy.changeBody(name)}</p>
            )}
            {message && <p role="alert">{message}</p>}
          </>
        )}
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={close}
          >
            {results ? t.common.close : t.common.cancel}
          </Button>
          {!results && (
            <Button
              type="button"
              disabled={busy || !person}
              onClick={() => void submit()}
            >
              {unconfirmed
                ? t.agentInstances.retry
                : list === "ownerless"
                  ? copy.assign
                  : copy.changeOwner}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
