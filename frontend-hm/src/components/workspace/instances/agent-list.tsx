"use client";

import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useId, useMemo, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { usePersonName } from "@/components/workspace/person-name";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { synthURL } from "@/core/agent-instances/addresses";
import { dateText } from "@/core/agent-instances/dates";
import { SYNTH_NOTICES } from "@/core/agent-instances/notices";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { creationRefusal } from "@/core/agent-instances/refusals";
import {
  getCompanySynths,
  listSynths,
  markNoticesSeen,
  MAX_SHARED_SYNTHS,
  SYNTH_PAGE,
  type SynthView,
} from "@/core/agent-instances/synths";
import {
  clearCreation,
  matchesCreation,
  readCreation,
} from "@/core/agent-instances/unfinished";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  useAgentInstances,
  useBranding,
  useDocumentTitle,
  useStorage,
} from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";

import { AgentAvatar } from "./agent-avatar";
import { CreateSynthDialog } from "./create-agent";
import { DeletedAgentNotice } from "./deleted-agent-notice";
import { ExecutionNotice, ProviderSupportLink } from "./execution-notice";
import { ShareDialog } from "./share-dialog";
import { UnfinishedCard } from "./unfinished-card";

export function SynthList() {
  const { user } = useAuth();
  return (
    <ScopedSynthList
      key={`${user?.id}:${user?.system_role}:${user?.permissions?.join(",")}`}
    />
  );
}

function useOwnList(filter: "mine" | "shared", enabled: boolean) {
  const { user } = useAuth();
  return useInfiniteQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      filter,
    ],
    enabled,
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => listSynths(filter, pageParam, signal),
    getNextPageParam: (page, _pages, offset) =>
      page.instances.length === SYNTH_PAGE ? offset + SYNTH_PAGE : undefined,
    retry: false,
    refetchOnWindowFocus: false,
  });
}

/** Active synths come first and paused ones after them, each in name order. */
function inOrder(entries: SynthView[], locale: string) {
  return entries
    .filter(
      (entry) => entry.status === "active" || entry.status === "suspended",
    )
    .sort(
      (a, b) =>
        Number(a.status === "suspended") - Number(b.status === "suspended") ||
        a.name.localeCompare(b.name, locale) ||
        a.id.localeCompare(b.id),
    );
}

type CreateState =
  | "loading"
  | "off"
  | "not-offered"
  | "held"
  | "over-mine"
  | "unfinished"
  | "mine"
  | "company-over"
  | "company-full"
  | "no-storage"
  | "ready";

function ScopedSynthList() {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const copy = t.synths.list;
  const feature = useAgentInstances();
  const branding = useBranding();
  const storage = useStorage();
  const client = useQueryClient();
  const canRead = !!user && hasCeiling(user.permissions, "agents:read");
  const canWrite = !!user && hasCeiling(user.permissions, "agents:write");
  const enabled = feature.known && feature.enabled && canRead;
  const administrator = feature.administrator === true;
  const [creating, setCreating] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [tooMany, setTooMany] = useState(false);
  const [sharing, setSharing] = useState<SynthView[] | null>(null);
  const [noStorage, setNoStorage] = useState(false);
  const hintId = useId();
  useDocumentTitle(copy.title, t.pages.appName);

  const mineList = useOwnList("mine", enabled);
  const sharedList = useOwnList("shared", enabled);
  const minePages =
    enabled && !mineList.isError ? mineList.data?.pages : undefined;
  const sharedPages =
    enabled && !sharedList.isError ? sharedList.data?.pages : undefined;
  const mine = inOrder(
    minePages?.flatMap((page) => page.instances) ?? [],
    locale,
  );
  const shared = inOrder(
    sharedPages?.flatMap((page) => page.instances) ?? [],
    locale,
  );
  const unfinished = useMemo(
    () => minePages?.[0]?.unfinished ?? [],
    [minePages],
  );
  const counts = minePages?.[0]?.synths;
  const allowed = counts?.allowed ?? feature.synths.allowed;
  const inUse = counts?.in_use ?? feature.synths.inUse;
  const perUser = counts?.per_user ?? feature.synths.perUser;
  const owned = counts?.mine ?? feature.synths.mine;

  const company = useQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      "company",
      0,
    ],
    queryFn: ({ signal }) => getCompanySynths(0, signal),
    enabled: enabled && administrator,
    retry: false,
    staleTime: 0,
  });
  const companyCounts =
    administrator && !company.isError ? company.data?.counts : undefined;

  // What the first loaded lists said is marked seen once. The lists are not
  // read again for it, so "New" stays on the cards of this visit.
  const mineLoaded = minePages?.[0]?.loaded_at;
  const sharedLoaded = sharedPages?.[0]?.loaded_at;
  const marked = useRef(false);
  useEffect(() => {
    if (marked.current || !mineLoaded || !sharedLoaded) return;
    marked.current = true;
    const earliest =
      Date.parse(mineLoaded) <= Date.parse(sharedLoaded)
        ? mineLoaded
        : sharedLoaded;
    void markNoticesSeen(earliest)
      .catch(() => undefined)
      .then(() => client.invalidateQueries({ queryKey: [SYNTH_NOTICES] }));
  }, [mineLoaded, sharedLoaded, client]);
  const shownAsNew = useRef(new Set<string>());
  useEffect(() => {
    for (const entry of [...mine, ...shared])
      if (entry.is_new) shownAsNew.current.add(entry.id);
  });

  useEffect(() => {
    if (!noStorage) return;
    const timer = setTimeout(() => setNoStorage(false), 60_000);
    return () => clearTimeout(timer);
  }, [noStorage]);

  useEffect(() => {
    if (creating || !minePages || mineList.isFetching || !user) return;
    const remembered = readCreation(user.id);
    if (
      remembered &&
      !unfinished.some((entry) => matchesCreation(remembered, entry))
    )
      clearCreation(user.id);
  }, [creating, minePages, mineList.isFetching, user, unfinished]);

  let state: CreateState;
  if (feature.isLoading) state = "loading";
  else if (!feature.known || !feature.enabled) state = "off";
  else if (
    feature.reason === "agents-none" ||
    (feature.execution === "ready" && allowed === 0)
  )
    state = "not-offered";
  else if (feature.execution === "unavailable") state = "held";
  else if (owned > perUser) state = "over-mine";
  else if (owned === perUser) state = unfinished.length ? "unfinished" : "mine";
  else if (inUse > allowed) state = "company-over";
  else if (inUse === allowed) state = "company-full";
  else if (noStorage) state = "no-storage";
  else state = "ready";

  const provider = branding.providerName ?? t.agentInstances.providerFallback;
  const sentences: string[] | null =
    state === "off"
      ? [t.sidebar.synthsUnavailable]
      : state === "not-offered"
        ? [t.sidebar.synthsOff]
        : state === "over-mine"
          ? [copy.overAllowance(owned, perUser)]
          : state === "unfinished"
            ? [copy.limitUnfinished(unfinished[0]!.name)]
            : state === "mine"
              ? creationRefusal(
                  t,
                  "synth-owner-limit",
                  { mine: owned, per_user: perUser },
                  provider,
                )
              : state === "company-over" || state === "company-full"
                ? creationRefusal(
                    t,
                    "synth-limit",
                    { allowed, in_use: inUse, mine: owned, administrator },
                    provider,
                  )
                : state === "no-storage"
                  ? creationRefusal(t, "synth-none-free", {}, provider)
                  : state === "ready" && minePages
                    ? [copy.allowance(owned, perUser)]
                    : null;
  const notice = (
    <ExecutionNotice
      area="agent"
      reason={feature.reason}
      administrator={administrator}
      provider={branding.providerName}
      supportURL={branding.supportURL}
      storageReason={storage?.reason}
    />
  );

  function refresh() {
    void client.invalidateQueries({ queryKey: ["features"] });
    void client.invalidateQueries({ queryKey: ["agent-instances"] });
  }
  function toggle(entry: SynthView, value: boolean) {
    setTooMany(value && selected.length >= MAX_SHARED_SYNTHS);
    if (!value) setSelected(selected.filter((id) => id !== entry.id));
    else if (selected.length < MAX_SHARED_SYNTHS)
      setSelected([...selected, entry.id]);
  }
  const chosen = selected
    .map((id) => mine.find((entry) => entry.id === id))
    .filter((entry) => entry !== undefined);

  const companyLine = companyCounts && (
    <p className="flex flex-wrap items-center gap-3 rounded-lg border p-3 text-sm">
      <span>
        {copy.companyLink(
          companyCounts.in_use,
          companyCounts.allowed,
          companyCounts.ownerless,
        )}
      </span>
      <Link className="underline" href="/workspace/synths/company">
        {copy.companyOpen}
      </Link>
    </p>
  );

  return (
    <WorkspaceContainer className="h-full min-h-0">
      <WorkspaceHeader />
      <WorkspaceBody>
        <div className="mx-auto h-full w-full max-w-5xl space-y-5 overflow-y-auto p-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h1 className="text-2xl font-semibold">{copy.title}</h1>
            {canWrite && (
              <Button
                type="button"
                disabled={state !== "ready" || !minePages}
                aria-describedby={
                  sentences || state === "held" ? hintId : undefined
                }
                onClick={() => setCreating(true)}
              >
                {copy.new}
              </Button>
            )}
          </div>
          <p className="text-muted-foreground">{copy.description}</p>
          <div id={hintId} className="space-y-2">
            {state === "held"
              ? notice
              : sentences?.map((sentence) => <p key={sentence}>{sentence}</p>)}
            {administrator &&
              (state === "company-full" || state === "no-storage") && (
                <ProviderSupportLink
                  provider={branding.providerName}
                  supportURL={branding.supportURL}
                />
              )}
          </div>
          <DeletedAgentNotice />
          {(companyCounts?.ownerless ?? 0) > 0 && companyLine}
          {enabled && (
            <>
              <section className="space-y-3" aria-label={copy.mine}>
                <h2 className="text-lg font-semibold">{copy.mine}</h2>
                {chosen.length > 0 && (
                  <div className="bg-muted flex flex-wrap items-center gap-3 rounded-lg p-3">
                    <span>{t.synths.select.count(chosen.length)}</span>
                    <Button
                      type="button"
                      size="sm"
                      onClick={() => setSharing(chosen)}
                    >
                      {t.synths.select.share}
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setSelected([]);
                        setTooMany(false);
                      }}
                    >
                      {t.synths.select.clear}
                    </Button>
                    {tooMany && <p role="alert">{t.synths.select.tooMany}</p>}
                  </div>
                )}
                {mineList.isPending ? (
                  <p role="status">{t.agentInstances.loading}</p>
                ) : mineList.isError ? (
                  <ListFailed retry={refresh} />
                ) : (
                  <>
                    {!mine.length && !unfinished.length && (
                      <p>{copy.mineEmpty}</p>
                    )}
                    <div className="grid gap-3 sm:grid-cols-2">
                      {mine.map((entry) => (
                        <SynthCard
                          key={entry.id}
                          entry={entry}
                          isNew={
                            entry.is_new || shownAsNew.current.has(entry.id)
                          }
                          selected={selected.includes(entry.id)}
                          onSelect={
                            entry.sharing === "shared" && canWrite
                              ? (value) => toggle(entry, value)
                              : undefined
                          }
                        />
                      ))}
                    </div>
                    {unfinished.length > 0 && (
                      <section className="space-y-3">
                        <h3 className="font-semibold">
                          {t.agentInstances.group.unfinished}
                        </h3>
                        {unfinished.map((entry) => (
                          <UnfinishedCard
                            key={entry.id}
                            entry={entry}
                            executable={feature.execution === "ready"}
                            notice={notice}
                            refresh={refresh}
                            providerName={branding.providerName}
                            supportURL={branding.supportURL}
                          />
                        ))}
                      </section>
                    )}
                    <MoreButton list={mineList} />
                  </>
                )}
              </section>
              <section className="space-y-3" aria-label={copy.shared}>
                <h2 className="text-lg font-semibold">{copy.shared}</h2>
                {sharedList.isPending ? (
                  <p role="status">{t.agentInstances.loading}</p>
                ) : sharedList.isError ? (
                  <ListFailed retry={refresh} />
                ) : (
                  <>
                    {!shared.length && <p>{copy.sharedEmpty}</p>}
                    <div className="grid gap-3 sm:grid-cols-2">
                      {shared.map((entry) => (
                        <SynthCard
                          key={entry.id}
                          entry={entry}
                          isNew={
                            entry.is_new || shownAsNew.current.has(entry.id)
                          }
                        />
                      ))}
                    </div>
                    <MoreButton list={sharedList} />
                  </>
                )}
              </section>
            </>
          )}
          {companyCounts?.ownerless === 0 && companyLine}
          <CreateSynthDialog
            open={creating}
            onOpenChange={setCreating}
            onNoStorage={() => setNoStorage(true)}
            providerName={branding.providerName}
            supportURL={branding.supportURL}
          />
          {sharing && (
            <ShareDialog
              synths={sharing}
              onClose={() => setSharing(null)}
              changed={() => {
                setSelected([]);
                refresh();
              }}
            />
          )}
        </div>
      </WorkspaceBody>
    </WorkspaceContainer>
  );
}

function ListFailed({ retry }: { retry: () => void }) {
  const { t } = useI18n();
  return (
    <div role="alert">
      <p>{t.synths.list.failed}</p>
      <Button type="button" variant="outline" onClick={retry}>
        {t.agentInstances.refresh}
      </Button>
    </div>
  );
}

function MoreButton({
  list,
}: {
  list: Pick<
    ReturnType<typeof useOwnList>,
    "hasNextPage" | "isFetchingNextPage" | "fetchNextPage"
  >;
}) {
  const { t } = useI18n();
  return list.hasNextPage ? (
    <Button
      type="button"
      variant="outline"
      disabled={list.isFetchingNextPage}
      onClick={() => void list.fetchNextPage()}
    >
      {t.agentInstances.more}
    </Button>
  ) : null;
}

/** How the reader came to have it, from the fields stored when it happened. */
function useOrigin(entry: SynthView): string | null {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const copy = t.synths.card;
  const owner = entry.access === "owner";
  const how = entry.owner_set_how;
  const given =
    owner && (how === "hand-over" || how === "assigned" || how === "changed");
  const by = owner ? (given ? entry.owner_set_by : null) : entry.shared_by;
  const person = usePersonName(by ?? "", true) ?? "…";
  if (by === user?.id && by) return null;
  if (owner) {
    if (!given) return null;
    const date = dateText(entry.owner_since, locale);
    return by === null
      ? copy.assignedByProvider(date)
      : how === "hand-over"
        ? copy.handedBy(person, date)
        : copy.assignedBy(person, date);
  }
  return by === null
    ? null
    : copy.sharedBy(person, dateText(entry.shared_at, locale));
}

function SynthCard({
  entry,
  isNew,
  selected = false,
  onSelect,
}: {
  entry: SynthView;
  isNew: boolean;
  selected?: boolean;
  onSelect?: (selected: boolean) => void;
}) {
  const { t } = useI18n();
  const copy = t.synths;
  const mine = entry.access === "owner";
  const owner = usePersonName(mine ? "" : (entry.owner_id ?? ""), true);
  const origin = useOrigin(entry);
  const people = mine
    ? entry.sharing === "private"
      ? null
      : entry.shared_count === 0
        ? copy.company.sharedWithNobody
        : copy.card.sharedWith(entry.shared_count)
    : entry.owner_id === null
      ? copy.card.noOwner
      : copy.card.owner(owner ?? "…");
  return (
    <article className="flex items-start gap-3 rounded-lg border p-4">
      {onSelect && (
        <input
          type="checkbox"
          className="mt-3"
          aria-label={copy.card.select(entry.name)}
          checked={selected}
          onChange={(event) => onSelect(event.target.checked)}
        />
      )}
      <AgentAvatar instance={entry} />
      <div className="min-w-0 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href={synthURL(entry.id)}
            className="font-medium break-words underline"
          >
            {entry.name}
          </Link>
          {mine && (
            <Badge variant="outline">
              {entry.sharing === "private"
                ? copy.sharing.private
                : copy.sharing.shared}
            </Badge>
          )}
        </div>
        {people && <p className="text-muted-foreground text-sm">{people}</p>}
        {origin && <p className="text-muted-foreground text-sm">{origin}</p>}
        <div className="flex flex-wrap gap-2">
          {isNew && <Badge>{copy.card.new}</Badge>}
          {entry.status === "suspended" && (
            <Badge variant="secondary">{copy.card.paused}</Badge>
          )}
          {entry.working && (
            <Badge variant="secondary">{copy.card.working}</Badge>
          )}
        </div>
      </div>
    </article>
  );
}
