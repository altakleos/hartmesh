"use client";

import { ChevronRight } from "lucide-react";
import Link from "next/link";
import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
} from "react";

import { Button } from "@/components/ui/button";
import { usePersonName } from "@/components/workspace/person-name";
import {
  TelegramInstanceConnect,
  TelegramInstanceState,
  useInstanceTelegram,
} from "@/components/workspace/telegram/instance-controls";
import { TelegramPolicySection } from "@/components/workspace/telegram/policy-section";
import {
  readSynthAddress,
  synthURL,
  type SettingsSection,
} from "@/core/agent-instances/addresses";
import {
  isManaged,
  useInstanceConnections,
  usePersonalGrants,
} from "@/core/agent-instances/connections";
import { agentBlock } from "@/core/agent-instances/presentation";
import { isOwner } from "@/core/agent-instances/synths";
import { useAgentInstances, useFeatures } from "@/core/features";
import { selectSynthTasks } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";
import { synthSettingsTranslations } from "@/core/i18n/locales/synth-settings";
import { taskListsTranslations } from "@/core/i18n/locales/task-lists";
import {
  telegramNeedsCompanySetup,
  telegramPaused,
} from "@/core/telegram-bots/rows";
import { useIsMobile } from "@/hooks/use-mobile";
import { cn } from "@/lib/utils";

import { AgentAvailabilityNotice } from "./agent-header";
import { BriefSettings } from "./brief-settings";
import { DeleteAgentDialog } from "./delete-agent-dialog";
import { HandOverDialog } from "./hand-over-dialog";
import {
  ConnectionDisclosure,
  ConnectionsReadOnly,
  OwnerConnections,
} from "./instance-connections";
import type { CardUploads } from "./job-files";
import { useLifecycleActions } from "./lifecycle-actions";
import { MemorySection } from "./memory-tab";
import { PeopleSection } from "./people-section";
import { PersonalConnections } from "./personal-connections";
import { SettingsJobCard } from "./settings-job-card";
import { PauseConfirmation, RenameQuestion } from "./settings-questions";

const rowClass =
  "control-target hover:bg-muted focus-visible:outline-ring aria-disabled:text-muted-foreground aria-disabled:hover:bg-transparent flex w-full min-w-0 items-center justify-between gap-3 border-b px-2 py-2 text-left text-sm focus-visible:outline-2 focus-visible:-outline-offset-2";

function RowWords({ label, value }: { label: string; value?: string }) {
  return (
    <>
      <span className="grid min-w-0 flex-1 gap-0.5">
        <span className="font-semibold break-words">{label}</span>
        {value !== undefined && (
          <span className="text-muted-foreground truncate text-xs">
            {value}
          </span>
        )}
      </span>
      <ChevronRight aria-hidden className="size-4 shrink-0" />
    </>
  );
}

type SectionLinkProps = {
  id: SettingsSection;
  label: string;
  value?: string;
  instanceId: string;
  selected: boolean;
  beforeOpen: (section: SettingsSection) => void;
};

function SectionLink({
  id,
  label,
  value,
  instanceId,
  selected,
  beforeOpen,
}: SectionLinkProps) {
  const link = synthURL(instanceId, { tab: "settings", section: id });
  function open(event: MouseEvent<HTMLAnchorElement>) {
    if (!isSettingsNavigationClick(event)) return;
    event.preventDefault();
    beforeOpen(id);
    if (window.location.pathname + window.location.search === link) {
      document.getElementById(`synth-settings-heading-${id}`)?.focus();
      return;
    }
    const previous = readSynthAddress(
      new URLSearchParams(window.location.search),
    );
    if (previous.section) {
      window.history.replaceState(
        { synthSettingsList: window.history.state?.synthSettingsList },
        "",
        link,
      );
    } else {
      window.history.pushState(
        { synthSettingsList: synthURL(instanceId, { tab: "settings" }) },
        "",
        link,
      );
    }
  }
  return (
    <Link
      data-synth-settings-row={id}
      href={link}
      prefetch={false}
      aria-current={selected ? "page" : undefined}
      className={cn(
        rowClass,
        "border-s-2 border-s-transparent",
        selected && "border-s-primary bg-background",
      )}
      onClick={open}
      onKeyDown={(event) => {
        if (event.key === " ") {
          event.preventDefault();
          event.currentTarget.click();
        }
      }}
    >
      <RowWords label={label} value={value} />
    </Link>
  );
}

export function isSettingsNavigationClick(
  event: MouseEvent<HTMLAnchorElement>,
) {
  return (
    !event.defaultPrevented &&
    event.button === 0 &&
    !event.altKey &&
    !event.ctrlKey &&
    !event.metaKey &&
    !event.shiftKey
  );
}

function CompanyConnectionsLink(props: Omit<SectionLinkProps, "id" | "value">) {
  const { instance } = useLifecycleActions();
  const { locale } = useI18n();
  const copy = synthSettingsTranslations(locale);
  const { data } = useInstanceConnections(instance);
  const count = data?.connections.filter(
    (connection) => !isManaged(connection) || connection.given,
  ).length;
  return (
    <SectionLink
      {...props}
      id="connections"
      value={count === undefined ? undefined : copy.switchedOn(count)}
    />
  );
}

function PersonalConnectionsLink(
  props: Omit<SectionLinkProps, "id" | "value">,
) {
  const { instance } = useLifecycleActions();
  const { locale } = useI18n();
  const copy = synthSettingsTranslations(locale);
  const { query, rows } = usePersonalGrants(instance);
  return (
    <SectionLink
      {...props}
      id="my-connections"
      value={
        query.isSuccess
          ? copy.switchedOn(
              rows.filter((connection) => connection.granted).length,
            )
          : undefined
      }
    />
  );
}

function Section({
  id,
  title,
  current,
  children,
}: {
  id: SettingsSection;
  title: string;
  current: SettingsSection | null;
  children: ReactNode;
}) {
  const { instance } = useLifecycleActions();
  const headingId = `synth-settings-heading-${id}`;
  return (
    <section
      hidden={id !== current}
      className="min-w-0 space-y-3 break-words"
      aria-labelledby={headingId}
    >
      <p className="text-muted-foreground text-sm lg:hidden">{instance.name}</p>
      <h2
        id={headingId}
        tabIndex={-1}
        data-synth-settings-heading=""
        className="text-lg font-semibold"
      >
        {title}
      </h2>
      {children}
    </section>
  );
}

function BriefReadOnly({
  brief,
  failed,
  refresh,
}: {
  brief?: string;
  failed: boolean;
  refresh?: () => void;
}) {
  const { instance } = useLifecycleActions();
  const { t, locale } = useI18n();
  const copy = synthSettingsTranslations(locale);
  const ownerName = usePersonName(instance.owner_id ?? "", true);
  if (failed)
    return (
      <div role="alert">
        <p>{t.agentInstances.create.briefFailed}</p>
        <Button type="button" onClick={refresh}>
          {t.agentInstances.refresh}
        </Button>
      </div>
    );
  if (brief === undefined)
    return <p role="status">{t.agentInstances.loading}</p>;
  return (
    <>
      {!isOwner(instance) && (
        <p
          className={
            instance.owner_id === null
              ? undefined
              : "text-muted-foreground text-xs"
          }
        >
          {instance.owner_id
            ? copy.briefReader(ownerName ?? "…", instance.name)
            : copy.briefOwnerless(instance.name)}
        </p>
      )}
      <p
        data-theme-part="card"
        className="bg-surface min-h-12 rounded-lg border p-3 wrap-anywhere whitespace-pre-wrap"
      >
        {brief}
      </p>
    </>
  );
}

type Question = "name" | "pause" | "hand-over" | "delete";

export function SettingsTab({
  brief,
  briefFailed = false,
  refreshBrief,
  section = null,
  onHandedOver,
  onUnavailableSection,
  cardUploads,
}: {
  brief?: string;
  briefFailed?: boolean;
  refreshBrief?: () => void;
  section?: SettingsSection | null;
  /** Held by the page, which another tab does not end. Without it there is no card. */
  cardUploads?: CardUploads;
  onHandedOver?: () => void;
  onUnavailableSection?: () => void;
}) {
  const actions = useLifecycleActions();
  const { instance } = actions;
  const { t, locale } = useI18n();
  const copy = synthSettingsTranslations(locale);
  const feature = useAgentInstances();
  const synthTasks = useFeatures(selectSynthTasks).data === true;
  const { telegram, bot, readingBots } = useInstanceTelegram(instance);
  const narrow = useIsMobile(1024);
  const owner = isOwner(instance);
  const shared = instance.sharing === "shared";
  const company = !owner || feature.connections;
  const telegramConnect =
    !!bot || !(telegramNeedsCompanySetup(telegram) || telegramPaused(telegram));
  const hasTelegram = telegram.known && (owner || telegramConnect);
  const selected = section === "people" && !shared ? null : section;
  const current = selected ?? (narrow ? null : "brief");
  const root = useRef<HTMLDivElement>(null);
  const lastSection = useRef<SettingsSection | null>(null);
  const restoreList = useRef<{ section: SettingsSection; top: number } | null>(
    null,
  );
  const actionRow = useRef<HTMLButtonElement>(null);
  const [question, setQuestion] = useState<Question | null>(null);
  const [status, setStatus] = useState<"paused" | "renamed">();
  const [briefBusy, setBriefBusy] = useState(false);
  const block = agentBlock(instance, feature);
  const busy = actions.pending || actions.busy || briefBusy;
  const disabled = !actions.canManage || busy;
  const blockId = useId();
  const paused = instance.status === "suspended";
  // Pause can be confirmed before the refreshed instance arrives.
  // Clear its announcement only when we actually leave the paused state.
  const [wasPaused, setWasPaused] = useState(paused);
  if (wasPaused !== paused) {
    setWasPaused(paused);
    if (!paused && status === "paused") setStatus(undefined);
  }
  const pauseAction = paused ? "restore" : "suspend";
  const unavailableTelegram =
    selected === "telegram" && telegram.known && !readingBots && !hasTelegram;

  useLayoutEffect(() => {
    if (unavailableTelegram) onUnavailableSection?.();
  }, [onUnavailableSection, unavailableTelegram]);

  useLayoutEffect(() => {
    if (lastSection.current === selected) return;
    const previous = lastSection.current;
    lastSection.current = selected;
    const container = root.current?.closest<HTMLElement>(
      "[data-synth-detail-scroll]",
    );
    if (selected) {
      const heading = document.getElementById(
        `synth-settings-heading-${selected}`,
      );
      if (heading && !heading.closest("[hidden]")) {
        heading.focus({ preventScroll: true });
        if (narrow && container) container.scrollTop = 0;
      }
    } else if (previous && narrow) {
      const remembered = restoreList.current;
      if (container) container.scrollTop = remembered?.top ?? 0;
      root.current
        ?.querySelector<HTMLElement>(
          `[data-synth-settings-row="${remembered?.section ?? previous}"]`,
        )
        ?.focus({ preventScroll: true });
      restoreList.current = null;
    }
  }, [narrow, selected]);

  function beforeOpen(id: SettingsSection) {
    if (!narrow) return;
    restoreList.current = {
      section: id,
      top: root.current?.closest("[data-synth-detail-scroll]")?.scrollTop ?? 0,
    };
  }

  function action(
    label: string,
    value: string,
    unavailable: boolean,
    activate: () => void,
    danger = false,
  ) {
    return (
      <button
        type="button"
        aria-disabled={unavailable || undefined}
        aria-describedby={
          unavailable
            ? block
              ? blockId
              : busy
                ? "synth-lifecycle-state"
                : undefined
            : undefined
        }
        className={cn(rowClass, danger && "text-destructive")}
        onClick={(event) => {
          if (unavailable) return;
          actionRow.current = event.currentTarget;
          activate();
        }}
      >
        <RowWords label={label} value={value} />
      </button>
    );
  }

  const sectionProps = (id: SettingsSection) => ({
    instanceId: instance.id,
    selected: current === id,
    beforeOpen,
  });
  const briefName = t.synths.create.brief;
  const memoryName = t.agentInstances.memory(instance.name);
  const peopleName = t.synths.people.heading;
  const companyName = t.agentInstances.connections.heading;
  const personalName = t.connections.synth.heading;
  const telegramName = t.telegramBots.page.label;

  return (
    <div ref={root} className="mx-auto w-full max-w-[720px] lg:px-6">
      {feature.start && cardUploads && (
        <div className={cn("mb-6 empty:hidden", selected && "max-lg:hidden")}>
          <SettingsJobCard
            key={instance.id}
            synth={instance}
            uploads={cardUploads}
            refresh={() => void actions.refresh()}
          />
        </div>
      )}
      {/* 260 px, and a little more with larger text: the longest word stays clear of its arrow. */}
      <div className="grid min-w-0 items-start gap-7 lg:grid-cols-[calc(240px+1.25rem)_minmax(0,1fr)]">
        <div className={cn("min-w-0 space-y-4", selected && "max-lg:hidden")}>
          {owner && block && (
            <div id={blockId}>
              <AgentAvailabilityNotice instance={instance} block={block} />
            </div>
          )}
          <div className="border-t">
            {owner &&
              action(t.agentInstances.name, instance.name, disabled, () =>
                setQuestion("name"),
              )}
            <SectionLink
              {...sectionProps("brief")}
              id="brief"
              label={briefName}
              value={
                brief === undefined ? undefined : brief.trim() || copy.empty
              }
            />
            {shared && (
              <SectionLink
                {...sectionProps("people")}
                id="people"
                label={peopleName}
                value={copy.people(instance.shared_count)}
              />
            )}
            {company && (
              <CompanyConnectionsLink
                {...sectionProps("connections")}
                label={companyName}
              />
            )}
            <PersonalConnectionsLink
              {...sectionProps("my-connections")}
              label={personalName}
            />
            {owner && (
              <SectionLink
                {...sectionProps("memory")}
                id="memory"
                label={copy.memory}
                value={
                  instance.memory_enabled === undefined
                    ? undefined
                    : instance.memory_enabled
                      ? copy.on
                      : copy.off
                }
              />
            )}
            {hasTelegram && (
              <SectionLink
                {...sectionProps("telegram")}
                id="telegram"
                label={telegramName}
              />
            )}
          </div>
          {owner && !shared && (
            <p className="text-muted-foreground text-sm">
              {t.synths.private.note}
            </p>
          )}
          {(status === "renamed" || (status === "paused" && paused)) && (
            <p role="status">
              {status === "paused"
                ? copy.paused(instance.name)
                : t.agentInstances.settings.renamed}
            </p>
          )}
          {owner && (
            <div className="mt-5 border-t">
              {(instance.status === "active" || paused) &&
                action(
                  paused ? t.synths.pause.resume : copy.pauseRow,
                  paused ? copy.resumeHint : copy.pauseHint,
                  disabled || !actions.canApply(pauseAction),
                  () => {
                    if (paused)
                      void actions
                        .change({ action: "restore" })
                        .then(() =>
                          actionRow.current?.focus({ preventScroll: true }),
                        );
                    else setQuestion("pause");
                  },
                )}
              {shared &&
                action(copy.handOverRow, copy.handOverHint, disabled, () =>
                  setQuestion("hand-over"),
                )}
              {action(
                copy.deleteRow,
                copy.deleteHint,
                disabled || !actions.canApply("delete"),
                () => setQuestion("delete"),
                true,
              )}
            </div>
          )}
          <p className="text-muted-foreground text-sm">
            {synthTasks
              ? taskListsTranslations(locale).worksWhen(instance.name)
              : copy.automatic(instance.name)}
          </p>
        </div>
        <div className={cn("min-w-0", !selected && "max-lg:hidden")}>
          <Section id="brief" title={copy.briefHeading} current={current}>
            {owner && instance.status === "active" ? (
              <BriefSettings
                disabled={!actions.canManage || actions.busy || !!block}
                onBusy={setBriefBusy}
                visible={current === "brief"}
              />
            ) : (
              <BriefReadOnly
                brief={brief}
                failed={briefFailed}
                refresh={refreshBrief}
              />
            )}
          </Section>
          {shared && (
            <Section id="people" title={peopleName} current={current}>
              <PeopleSection
                instance={instance}
                changed={() => void actions.refresh()}
                withinSettings
              />
            </Section>
          )}
          {company && (
            <Section id="connections" title={companyName} current={current}>
              {owner ? (
                <>
                  <SettingsConnectionDisclosure />
                  <OwnerConnections
                    instance={instance}
                    disabled={actions.busy}
                  />
                </>
              ) : (
                <>
                  <ConnectionsReadOnly instance={instance} />
                  <SettingsConnectionDisclosure />
                </>
              )}
            </Section>
          )}
          <Section id="my-connections" title={personalName} current={current}>
            <PersonalConnections instance={instance} />
          </Section>
          {owner && (
            <Section id="memory" title={memoryName} current={current}>
              <MemorySection
                instance={instance}
                lifecyclePending={actions.pending}
                switchDisabled={disabled || !!block}
              />
            </Section>
          )}
          {hasTelegram && (
            <Section id="telegram" title={telegramName} current={current}>
              {telegramConnect && (
                <>
                  <TelegramInstanceState instance={instance} />
                  <TelegramInstanceConnect instance={instance} />
                </>
              )}
              {owner && <TelegramPolicySection instance={instance} />}
            </Section>
          )}
        </div>
      </div>
      {owner && question === "name" && (
        <RenameQuestion
          returnFocus={actionRow}
          onClose={() => setQuestion(null)}
          onRenamed={() => {
            setStatus("renamed");
            setQuestion(null);
          }}
        />
      )}
      {owner && question === "pause" && (
        <PauseConfirmation
          open
          close={() => setQuestion(null)}
          onPaused={() => setStatus("paused")}
          returnFocus={actionRow}
        />
      )}
      {owner && question === "delete" && (
        <DeleteAgentDialog
          open
          onOpenChange={(open) => setQuestion(open ? "delete" : null)}
          returnFocus={actionRow}
        />
      )}
      {owner && question === "hand-over" && (
        <HandOverDialog
          synth={instance}
          returnFocus={actionRow}
          onClose={() => setQuestion(null)}
          changed={() => {
            void actions.refresh();
            onHandedOver?.();
          }}
        />
      )}
    </div>
  );
}

function SettingsConnectionDisclosure() {
  const { instance } = useLifecycleActions();
  const feature = useAgentInstances();
  return feature.connections && instance.status === "active" ? (
    <ConnectionDisclosure instance={instance} />
  ) : null;
}
