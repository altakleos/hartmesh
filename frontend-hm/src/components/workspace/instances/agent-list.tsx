"use client";

import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { ChevronRight, Info, Pause, Plus, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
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
import { sentenceSubject } from "@/core/i18n/sentence-subject";
import { cn } from "@/lib/utils";

import { AgentAvatar } from "./agent-avatar";
import { DeletedAgentNotice } from "./deleted-agent-notice";
import { ExecutionNotice, ProviderSupportLink } from "./execution-notice";
import { ShareDialog } from "./share-dialog";
import { useSynthCreationPause } from "./synth-creation-pause";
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
  const selectCopy = t.synths.select;
  const feature = useAgentInstances();
  const introduction = feature.start ? t.synths.begin.inList : copy.description;
  const branding = useBranding();
  const storage = useStorage();
  const client = useQueryClient();
  const canRead = !!user && hasCeiling(user.permissions, "agents:read");
  const canWrite = !!user && hasCeiling(user.permissions, "agents:write");
  const enabled = feature.known && feature.enabled && canRead;
  const administrator = feature.administrator === true;
  const showProvider = branding.administrator;
  const router = useRouter();
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [tooMany, setTooMany] = useState(false);
  const [noSelection, setNoSelection] = useState(false);
  const [sharing, setSharing] = useState<SynthView[] | null>(null);
  const { noRoom: noStorage } = useSynthCreationPause();
  const hintId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const startSelection = useRef<HTMLButtonElement>(null);
  const shareSelection = useRef<HTMLButtonElement>(null);
  const mineCards = useRef<HTMLDivElement>(null);
  const returnFocus = useRef(false);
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
    if (returnFocus.current) {
      returnFocus.current = false;
      startSelection.current?.focus({
        preventScroll: true,
      });
    } else if (selecting) {
      heading.current?.focus({ preventScroll: true });
    }
  }, [selecting]);

  useEffect(() => {
    if (!minePages || mineList.isFetching || !user) return;
    const remembered = readCreation(user.id);
    if (
      remembered &&
      !unfinished.some((entry) => matchesCreation(remembered, entry))
    )
      clearCreation(user.id);
  }, [minePages, mineList.isFetching, user, unfinished]);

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

  const provider = branding.providerLabel;
  const providerSubject =
    provider && sentenceSubject(branding.providerName, provider);
  const sentences: string[] | null =
    state === "over-mine"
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
                {
                  allowed,
                  in_use: inUse,
                  mine: owned,
                  administrator: showProvider,
                },
                provider,
              )
            : state === "no-storage"
              ? provider
                ? creationRefusal(t, "synth-none-free", {}, provider)
                : [copy.noStorageMember]
              : null;
  const notice = (
    <ExecutionNotice
      area="agent"
      reason={feature.reason}
      administrator={showProvider}
      provider={branding.providerName}
      supportURL={branding.supportURL}
      storageReason={storage?.reason}
      memberHelp={copy.askAdministrator}
    />
  );

  function refresh() {
    void client.invalidateQueries({ queryKey: ["features"] });
    void client.invalidateQueries({ queryKey: ["agent-instances"] });
  }
  function toggle(entry: SynthView, value: boolean) {
    setNoSelection(false);
    setTooMany(value && selected.length >= MAX_SHARED_SYNTHS);
    if (!value) setSelected(selected.filter((id) => id !== entry.id));
    else if (selected.length < MAX_SHARED_SYNTHS)
      setSelected([...selected, entry.id]);
  }
  const chosen = selected
    .map((id) => mine.find((entry) => entry.id === id))
    .filter((entry): entry is SynthView => entry?.sharing === "shared");
  const canSelect =
    canWrite && mine.filter((entry) => entry.sharing === "shared").length >= 2;
  const unavailable =
    state === "off" || state === "not-offered" || state === "held";
  const canCreate = state === "ready" && !!minePages;
  const bothFailed = enabled && mineList.isError && sharedList.isError;
  const loadingLists =
    state === "loading" ||
    (enabled && mineList.isPending && sharedList.isPending);

  function leaveSelection(restoreSelectionButton = true) {
    returnFocus.current = restoreSelectionButton;
    setSelecting(false);
    setSelected([]);
    setTooMany(false);
    setNoSelection(false);
  }

  function openShare() {
    if (chosen.length) {
      setSharing(chosen);
    } else {
      setNoSelection(true);
      mineCards.current
        ?.querySelector<HTMLInputElement>('input[type="checkbox"]')
        ?.focus();
    }
  }

  const companyLine = companyCounts && (
    <p
      data-theme-part="card"
      className="flex flex-wrap items-center gap-3 rounded-lg border p-3 text-sm"
    >
      <span>
        {copy.companyLink(
          companyCounts.in_use,
          companyCounts.allowed,
          companyCounts.ownerless,
        )}
      </span>
      <Link
        className="control-target inline-flex items-center underline"
        href="/workspace/synths/company"
      >
        {copy.companyOpen}
      </Link>
    </p>
  );

  const support = provider && (
    <p className="text-muted-foreground flex flex-wrap items-center gap-x-1 text-sm">
      {copy.support}
      {branding.supportURL ? (
        <ProviderSupportLink
          provider={provider}
          supportURL={branding.supportURL}
          label={provider}
          className="control-target text-primary inline-flex max-w-full items-center font-semibold wrap-anywhere"
        />
      ) : (
        <span>{provider}</span>
      )}
    </p>
  );
  const otherReason = state === "held" && feature.reason !== "operator-hold";
  const availability = unavailable && (
    <div className="space-y-2">
      <div
        id={hintId}
        role={otherReason ? undefined : "status"}
        className={cn(
          "flex items-start gap-3 rounded-xl p-3 text-sm leading-[22px]",
          state === "held" ? "bg-warn-bg" : "bg-accent",
        )}
      >
        {state === "held" ? (
          <Pause className="text-warn mt-0.5 size-4 shrink-0" aria-hidden />
        ) : (
          <Info className="text-primary mt-0.5 size-4 shrink-0" aria-hidden />
        )}
        {otherReason ? (
          notice
        ) : (
          <p className="min-w-0 wrap-anywhere">
            <strong className="font-semibold">
              {state === "off"
                ? t.sidebar.synthsUnavailable
                : state === "not-offered"
                  ? t.sidebar.synthsOff
                  : provider
                    ? t.agentInstances.unavailable.agentsPaused(provider)
                    : copy.paused}
            </strong>
            {state === "off" ? (
              <>
                {" "}
                {providerSubject
                  ? copy.unavailableHelp(providerSubject)
                  : copy.askAdministrator}
              </>
            ) : state === "held" ? (
              <>
                {" "}
                {provider ? copy.pausedHelp(provider) : copy.pausedHelpMember}
              </>
            ) : !provider ? (
              <> {copy.askAdministrator}</>
            ) : null}
          </p>
        )}
      </div>
      {!otherReason && support}
    </div>
  );

  const mineSection = (
    <section
      aria-label={selecting ? selectCopy.title : copy.mine}
      className="space-y-2"
    >
      {selecting ? (
        <div className="space-y-1 pb-1">
          <h2
            ref={heading}
            tabIndex={-1}
            className="text-lg leading-6 font-semibold"
          >
            {selectCopy.title}
          </h2>
          <p className="text-muted-foreground text-[13px] leading-5">
            {selectCopy.description}
          </p>
        </div>
      ) : (
        <div className="flex min-h-(--control-target-size) items-center justify-between gap-2">
          <h2
            ref={heading}
            tabIndex={-1}
            className="text-lg leading-6 font-semibold"
          >
            {copy.mine}
          </h2>
          {canSelect && (
            <Button
              ref={startSelection}
              type="button"
              variant="ghost"
              className="font-semibold"
              onClick={() => setSelecting(true)}
            >
              {selectCopy.start}
            </Button>
          )}
        </div>
      )}
      {loadingLists || mineList.isPending ? (
        <ListPlaceholder count={2} />
      ) : mineList.isError ? (
        <ListFailed retry={refresh} id={`${hintId}-load`} />
      ) : (
        <>
          {!mine.length && !unfinished.length && (
            <p className="text-muted-foreground text-[13px] leading-5">
              {copy.mineEmpty}
            </p>
          )}
          <div ref={mineCards} className="space-y-2">
            {mine.map((entry) => (
              <SynthCard
                providerLabel={providerSubject}
                key={entry.id}
                entry={entry}
                isNew={entry.is_new || shownAsNew.current.has(entry.id)}
                selecting={selecting}
                selected={selected.includes(entry.id)}
                onSelect={(value) => toggle(entry, value)}
              />
            ))}
          </div>
          {!selecting && unfinished.length > 0 && (
            <section className="space-y-2 pt-1">
              <h3 className="text-muted-foreground text-sm font-semibold">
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
                  inList
                />
              ))}
            </section>
          )}
          <MoreButton list={mineList} />
          {!selecting && owned > 0 && (
            <p className="text-muted-foreground pt-1 text-[13px] leading-5">
              {copy.allowance(owned, perUser)}
            </p>
          )}
        </>
      )}
    </section>
  );

  return (
    <WorkspaceContainer className="h-full min-h-0">
      <WorkspaceHeader />
      <WorkspaceBody>
        <div className="h-full w-full overflow-y-auto">
          <div className="mx-auto w-full max-w-[720px] space-y-5 px-4 py-4 sm:p-6">
            {bothFailed ? (
              <ListFailed retry={refresh} />
            ) : (
              <>
                {!selecting && (
                  <>
                    <DeletedAgentNotice />
                    <div className="space-y-2.5 empty:hidden">
                      {availability}
                      {(companyCounts?.ownerless ?? 0) > 0 && companyLine}
                      {!canWrite && enabled && !loadingLists && owned === 0 && (
                        <p className="text-[15px] leading-[22px]">
                          {introduction}
                        </p>
                      )}
                      {canWrite && !loadingLists && state !== "off" && (
                        <div className="space-y-2">
                          {owned === 0 && (
                            <p className="text-[15px] leading-[22px]">
                              {introduction}
                            </p>
                          )}
                          <Button
                            type="button"
                            aria-disabled={!canCreate || undefined}
                            aria-describedby={
                              sentences || unavailable
                                ? hintId
                                : mineList.isError
                                  ? `${hintId}-load`
                                  : undefined
                            }
                            className="min-w-33 gap-2.5 px-4 font-semibold aria-disabled:opacity-50"
                            onClick={() => {
                              if (canCreate)
                                router.push("/workspace/synths/new");
                            }}
                          >
                            <Plus aria-hidden />
                            {copy.new}
                          </Button>
                          {sentences && (
                            <div
                              id={hintId}
                              className="text-muted-foreground space-y-1 text-[13px] leading-5"
                            >
                              {sentences.map((sentence) => (
                                <p key={sentence}>{sentence}</p>
                              ))}
                              {showProvider &&
                                (state === "company-full" ||
                                  state === "no-storage") && (
                                  <ProviderSupportLink
                                    provider={provider}
                                    supportURL={branding.supportURL}
                                  />
                                )}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  </>
                )}
                {(enabled || loadingLists) && (
                  <div
                    role={loadingLists ? "region" : undefined}
                    aria-label={loadingLists ? copy.loading : undefined}
                    className={cn("space-y-5", loadingLists && "pt-5")}
                  >
                    {mineSection}
                    {!selecting && (
                      <section aria-label={copy.shared} className="space-y-2">
                        <h2 className="flex min-h-(--control-target-size) items-center text-lg leading-6 font-semibold">
                          {copy.shared}
                        </h2>
                        {loadingLists || sharedList.isPending ? (
                          <ListPlaceholder count={1} />
                        ) : sharedList.isError ? (
                          <ListFailed retry={refresh} />
                        ) : (
                          <>
                            {!shared.length && (
                              <p className="text-muted-foreground text-[13px] leading-5">
                                {copy.sharedEmpty}
                              </p>
                            )}
                            {shared.map((entry) => (
                              <SynthCard
                                providerLabel={providerSubject}
                                key={entry.id}
                                entry={entry}
                                isNew={
                                  entry.is_new ||
                                  shownAsNew.current.has(entry.id)
                                }
                              />
                            ))}
                            <MoreButton list={sharedList} />
                          </>
                        )}
                      </section>
                    )}
                  </div>
                )}
                {!selecting && companyCounts?.ownerless === 0 && companyLine}
              </>
            )}
          </div>
        </div>
      </WorkspaceBody>
      {selecting && (
        <footer className="bg-background grid shrink-0 grid-cols-[minmax(0,1fr)_auto] items-end gap-2 border-t px-4 py-2.5 sm:px-6">
          {noSelection || tooMany ? (
            <p role="alert" className="text-destructive self-center text-sm">
              {noSelection ? selectCopy.none : selectCopy.tooMany}
            </p>
          ) : (
            <p role="status" className="self-center text-sm font-semibold">
              {selectCopy.count(chosen.length)}
            </p>
          )}
          <div className="flex gap-2">
            <Button
              type="button"
              variant="outline"
              className="font-semibold"
              onClick={() => leaveSelection()}
            >
              {selectCopy.cancel}
            </Button>
            <Button
              ref={shareSelection}
              type="button"
              className="font-semibold"
              onClick={openShare}
            >
              {selectCopy.share}
            </Button>
          </div>
        </footer>
      )}
      {sharing && (
        <ShareDialog
          synths={sharing}
          onClose={() => setSharing(null)}
          returnFocus={shareSelection}
          focusAfterChange={heading}
          changed={() => {
            leaveSelection(false);
            refresh();
          }}
        />
      )}
    </WorkspaceContainer>
  );
}

function ListPlaceholder({ count }: { count: number }) {
  return (
    <div aria-hidden="true" className="space-y-2">
      {Array.from({ length: count }, (_, index) => (
        <div key={index} className="bg-card h-16 rounded-xl" />
      ))}
    </div>
  );
}

function ListFailed({ retry, id }: { retry: () => void; id?: string }) {
  const { t } = useI18n();
  return (
    <div
      id={id}
      role="alert"
      className="bg-bad-bg flex items-start gap-3 rounded-xl p-3 text-sm"
    >
      <TriangleAlert className="text-bad mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="space-y-3">
        <p className="font-semibold">{t.synths.list.failed}</p>
        <Button
          type="button"
          variant="outline"
          className="font-semibold"
          onClick={retry}
        >
          {t.synths.list.retry}
        </Button>
      </div>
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
function useOrigin(entry: SynthView, provider: string | null): string | null {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const copy = t.synths.card;
  const owner = entry.access === "owner";
  const how = entry.owner_set_how;
  const given =
    owner && (how === "hand-over" || how === "assigned" || how === "changed");
  const by = owner ? (given ? entry.owner_set_by : null) : entry.shared_by;
  const person = usePersonName(by ?? "", "sentence") ?? "…";
  if (by === user?.id && by) return null;
  if (owner) {
    if (!given) return null;
    const date = dateText(entry.owner_since, locale);
    return by === null
      ? provider
        ? copy.assignedByProvider(provider, date)
        : copy.assignedWithoutActor(date)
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
  providerLabel,
  selecting = false,
  selected = false,
  onSelect,
}: {
  entry: SynthView;
  isNew: boolean;
  providerLabel: string | null;
  selecting?: boolean;
  selected?: boolean;
  onSelect?: (selected: boolean) => void;
}) {
  const { t } = useI18n();
  const copy = t.synths;
  const mine = entry.access === "owner";
  const owner = usePersonName(mine ? "" : (entry.owner_id ?? ""), true);
  const origin = useOrigin(entry, providerLabel);
  const privateCard = entry.sharing === "private";
  const people = mine
    ? privateCard
      ? selecting
        ? copy.select.privateCard
        : null
      : entry.shared_count === 0
        ? copy.company.sharedWithNobody
        : copy.card.sharedWith(entry.shared_count)
    : entry.owner_id === null
      ? copy.card.noOwner
      : copy.card.owner(owner ?? "…");
  const card =
    "bg-card flex min-h-16 min-w-0 items-start gap-3 rounded-xl border p-3 text-sm";
  const content = (
    <>
      <span aria-hidden="true">
        <AgentAvatar instance={entry} />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <span className="min-w-0 font-semibold wrap-anywhere">
            {entry.name}
          </span>
          {mine && (
            <Badge
              variant="outline"
              className="border-control px-2 py-px text-xs leading-4 font-semibold"
            >
              {privateCard ? copy.sharing.private : copy.sharing.shared}
            </Badge>
          )}
        </div>
        {people && (
          <p className="text-muted-foreground text-xs leading-[18px] wrap-anywhere">
            {people}
          </p>
        )}
        {isNew && origin && (
          <p className="text-muted-foreground text-xs leading-[18px] wrap-anywhere">
            {origin}
          </p>
        )}
        {(isNew || entry.status === "suspended" || entry.working) && (
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {isNew && (
              <Badge className="px-2 py-px text-xs leading-4 font-semibold">
                {copy.card.new}
              </Badge>
            )}
            {entry.status === "suspended" && (
              <Badge
                variant="secondary"
                className="px-2 py-px text-xs leading-4 font-semibold"
              >
                {copy.card.paused}
              </Badge>
            )}
            {entry.working && (
              <Badge
                variant="secondary"
                className="px-2 py-px text-xs leading-4 font-semibold"
              >
                {copy.card.working}
              </Badge>
            )}
          </div>
        )}
      </div>
    </>
  );
  if (!selecting) {
    return (
      <Link
        data-theme-part="card"
        href={synthURL(entry.id)}
        aria-label={entry.name}
        className={cn(
          card,
          "hover:border-primary focus-visible:outline-primary focus-visible:outline-2 focus-visible:outline-offset-2",
        )}
      >
        {content}
        <ChevronRight
          className="text-muted-foreground size-4 shrink-0 self-center"
          aria-hidden
        />
      </Link>
    );
  }
  if (privateCard) {
    return (
      <article data-theme-part="card" className={cn(card, "bg-sunken")}>
        <span className="w-6 shrink-0" aria-hidden />
        {content}
      </article>
    );
  }
  return (
    <label
      data-theme-part="card"
      className={cn(card, "hover:border-primary cursor-pointer")}
    >
      <input
        type="checkbox"
        className="self-center"
        aria-label={entry.name}
        checked={selected}
        onChange={(event) => onSelect?.(event.currentTarget.checked)}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            if (!event.repeat) event.currentTarget.click();
          }
        }}
      />
      {content}
    </label>
  );
}
