"use client";

import {
  ArrowLeftIcon,
  BellIcon,
  ChevronRightIcon,
  BotIcon,
  CableIcon,
  InfoIcon,
  CpuIcon,
  EyeIcon,
  XIcon,
  BrainIcon,
  PaletteIcon,
  SparklesIcon,
  UsersRoundIcon,
  UserIcon,
  PlugIcon,
} from "lucide-react";
import dynamic from "next/dynamic";
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogClose,
  DialogTitle,
} from "@/components/ui/dialog";
import { DialogHistory } from "@/components/ui/dialog-history";
import { useAIModelsAttention } from "@/core/ai-models/hooks";
import { useAuth } from "@/core/auth/AuthProvider";
import { useStartingApps } from "@/core/channels/hooks";
import { fill } from "@/core/connections/presentation";
import {
  useAgentInstances,
  useBranding,
  useWorkspacePresentation,
} from "@/core/features";
import { selectPeoplePage } from "@/core/features/api";
import { useGate } from "@/core/features/gates";
import {
  useCustomerAdministration,
  useFeatures,
  useTelegram,
} from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { useNotification } from "@/core/notification/hooks";
import { useTelegramBots } from "@/core/telegram-bots/hooks";
import { telegramPaused } from "@/core/telegram-bots/rows";
import { cn } from "@/lib/utils";

import { accountSummary, channelHeading } from "../channels/labels";
import { ChannelMark } from "../channels/parts";
import { useCompanySetupCopy } from "../company-setup/copy";
import { CompanyPageRow } from "../company-setup/settings-row";
import { useAttention } from "../use-attention";

import {
  closeAIModelsLayer,
  isSearchLayer,
  useAIModelsLayer,
} from "./ai-models/layer";
import { LostRole, wasRefused } from "./ai-models/lost-role";
import {
  backFromChatApp,
  useSettingsDialog,
  activeSettingsLayer,
  backToSettingsList,
  isSettingsLayerActive,
  LINK_PAGE,
  pushSettingsLayer,
  selectSettingsSection,
  type ConnectionsPage,
  type SettingsLocation,
} from "./settings-dialog-store";
import { SettingsPageLoading, SettingsPageUnread } from "./settings-page-state";
import { useSettingsRowValues } from "./settings-row-values";
import { offeredSections, type SettingsSectionId } from "./settings-sections";
import { useSettingsChannels } from "./use-settings-channels";
import { WhoCanSeePage } from "./who-can-see-page";

const AccountSettingsPage = dynamic(
  () =>
    import("./account-settings-page").then(
      (module) => module.AccountSettingsPage,
    ),
  { loading: SettingsPageLoading },
);
const AppearanceSettingsPage = dynamic(
  () =>
    import("./appearance-settings-page").then(
      (module) => module.AppearanceSettingsPage,
    ),
  { loading: SettingsPageLoading },
);
const ChannelsSettingsPage = dynamic(
  () =>
    import("./channels-settings-page").then(
      (module) => module.ChannelsSettingsPage,
    ),
  { loading: SettingsPageLoading },
);
const MemorySettingsPage = dynamic(
  () =>
    import("./memory-settings-page").then(
      (module) => module.MemorySettingsPage,
    ),
  { loading: SettingsPageLoading },
);
const NotificationSettingsPage = dynamic(
  () =>
    import("./notification-settings-page").then(
      (module) => module.NotificationSettingsPage,
    ),
  { loading: SettingsPageLoading },
);
const SkillSettingsPage = dynamic(
  () =>
    import("./skill-settings-page").then((module) => module.SkillSettingsPage),
  { loading: SettingsPageLoading },
);
const ConnectionsSettingsPage = dynamic(
  () =>
    import("../connections/settings-page").then(
      (module) => module.ConnectionsSettingsPage,
    ),
  { loading: SettingsPageLoading },
);
const SubagentSettingsPage = dynamic(
  () =>
    import("./subagent-settings-page").then(
      (module) => module.SubagentSettingsPage,
    ),
  { loading: SettingsPageLoading },
);
const CustomAgentsSettingsPage = dynamic(
  () =>
    import("./custom-agents-settings-page").then(
      (module) => module.CustomAgentsSettingsPage,
    ),
  { loading: SettingsPageLoading },
);
const AboutSettingsPage = dynamic(
  () =>
    import("./about-settings-page").then((module) => module.AboutSettingsPage),
  { loading: SettingsPageLoading },
);

const PeopleSettingsPage = dynamic(
  () =>
    import("./add-person-section").then((module) => module.AddPersonSection),
  { loading: SettingsPageLoading },
);
const PeopleListPage = dynamic(
  () => import("./people/people-page").then((module) => module.PeoplePage),
  { loading: SettingsPageLoading },
);
const AIModelsPage = dynamic(
  () =>
    import("./ai-models/ai-models-section").then(
      (module) => module.AIModelsSection,
    ),
  { loading: SettingsPageLoading },
);

/**
 * The accounts that were shown the list on this page. The server says the same
 * to somebody who lost the role as one without a People page says to everybody.
 */
const listedPeopleTo = new Set<string>();

const SCREEN = "(width >= 768px)";
const historyScope = {
  open: pushSettingsLayer,
  top: activeSettingsLayer,
  contains: isSettingsLayerActive,
};

function subscribeScreen(callback: () => void) {
  const screen = window.matchMedia(SCREEN);
  screen.addEventListener("change", callback);
  return () => screen.removeEventListener("change", callback);
}

type SettingsDialogProps = React.ComponentProps<typeof Dialog> & {
  defaultSection?: SettingsLocation;
  opener?: HTMLElement | null;
};

export function SettingsDialog({
  defaultSection = "list",
  opener,
  ...dialogProps
}: SettingsDialogProps) {
  const desktop = useSyncExternalStore(
    subscribeScreen,
    () => window.matchMedia(SCREEN).matches,
    () => true,
  );
  const { t, locale } = useI18n();
  const { app } = useSettingsDialog();
  const { user, refreshUser } = useAuth();
  const administrator = user?.system_role === "admin";
  const { localSkillManagement } = useCustomerAdministration();
  const {
    technicalScreens,
    isLoading: presentationLoading,
    unread: presentationUnread,
  } = useWorkspacePresentation();
  const { providerName } = useBranding();
  const { data: peopleListed } = useFeatures(selectPeoplePage);
  const firstPage = useGate("first_page");
  const listsPeople = peopleListed === true && administrator;
  const olderPeople = peopleListed === false && administrator;
  // The list was there and is gone: the role ended, and this browser does not
  // know it yet.
  const peopleTaken = olderPeople && listedPeopleTo.has(user?.id ?? "");
  const channels = useSettingsChannels(
    defaultSection === "channels",
    defaultSection === "channels" ? app : undefined,
  );
  const agents = useAgentInstances();
  const notification = useNotification();
  const needs = useAttention();
  const telegram = useTelegram();
  const bots = useTelegramBots();
  const { isStarting } = useStartingApps();
  const rowValues = useSettingsRowValues(
    notification,
    needs.bots,
    needs.connections,
  );
  const copy = t.settings.navigation;
  const labels = t.settings.sections;
  const { telegramOnly } = channels;
  const channelLabel = telegramOnly
    ? t.telegramBots.sectionLabel
    : labels.channels;
  const ownBots = channels.telegramKnown ? (bots.data?.bots ?? []) : [];
  const botsReady =
    telegram.enabled && telegram.bots === "ready" && !telegramPaused(telegram);
  // A bot count or status says nothing about other personal channel bindings.
  const { copy: setup } = useCompanySetupCopy();
  const values = telegramOnly
    ? { ...rowValues, who: setup.whoSecond }
    : {
        ...rowValues,
        who: setup.whoSecond,
        channels:
          needs.channels ??
          (channels.shared && !channels.loading && !channels.error
            ? accountSummary(channels.groups, locale, isStarting, {
                managed: channels.telegramKnown,
                ready: botsReady,
                connected: ownBots.filter((bot) => bot.state === "connected")
                  .length,
                waiting:
                  botsReady &&
                  ownBots.some((bot) => bot.state === "waiting_connect")
                    ? copy.telegramWaiting
                    : undefined,
                unread:
                  telegram.unread || (channels.telegramKnown && !bots.data),
              })
            : undefined),
      };
  const titleRef = useRef<HTMLHeadingElement>(null);
  const listRef = useRef<HTMLElement>(null);
  const contentRef = useRef<HTMLElement>(null);
  const rowRefs = useRef(new Map<SettingsSectionId, HTMLButtonElement>());
  const previousLocation = useRef<SettingsLocation>(defaultSection);
  const scrollTop = useRef(0);

  const primary = [
    { id: "account", label: labels.account, icon: UserIcon },
    { id: "appearance", label: labels.appearance, icon: PaletteIcon },
    { id: "notification", label: labels.notification, icon: BellIcon },
    { id: "channels", label: channelLabel, icon: CableIcon },
    { id: "memory", label: labels.memory, icon: BrainIcon },
    { id: "connections", label: t.connections.section, icon: PlugIcon },
    { id: "who", label: setup.whoTitle, icon: EyeIcon },
    { id: "about", label: labels.about, icon: InfoIcon },
  ] as const;
  const additional = [
    {
      id: "people",
      // Seats are the administrators' business, also in what others read at this address.
      label: olderPeople && !peopleTaken ? labels.people : labels.peopleList,
      icon: UsersRoundIcon,
    },
    { id: "aiModels", label: t.aiModels.section, icon: CpuIcon },
    { id: "skills", label: labels.skills, icon: SparklesIcon },
    { id: "subagents", label: labels.subagents, icon: UsersRoundIcon },
    { id: "customAgents", label: labels.customAgents, icon: BotIcon },
  ] as const;
  const offered = offeredSections({
    administrator,
    technicalScreens,
    privateSkills: localSkillManagement,
    customAgents: agents.known && agents.enabled,
  });
  const more = additional.filter(({ id }) => offered.more.includes(id));
  const administration = additional.filter(
    ({ id }) =>
      offered.administration.includes(id) && !(id === "people" && peopleTaken),
  );
  // Until the server offers it, Settings is as it was.
  const own = primary.filter(({ id }) => id !== "who" || firstPage);
  const allRows = [...own, ...more, ...administration];
  // An unoffered "who" is an unknown address, and those open Account.
  const active =
    defaultSection === "list" || (defaultSection === "who" && !firstPage)
      ? "account"
      : defaultSection;
  // The address of a page that this person isn't offered says so.
  const notOffered = !allRows.some(({ id }) => id === active);
  // Which of its two pages People is, only the server's answer says.
  const waits =
    notOffered || (active === "people" && peopleListed === undefined);
  // The lists of the company's connections, which are pages of Connections.
  const list =
    active === "connections" && administrator
      ? (app as ConnectionsPage | undefined)
      : undefined;
  const peoplePage = active === "people" && listsPeople ? app : undefined;
  const sub =
    active === "channels" &&
    (channels.shared ||
      (telegramOnly && administrator && app?.startsWith("company")))
      ? app
      : (peoplePage ?? list);
  const aiModels = active === "aiModels" && administrator;
  const aiLayer = useAIModelsLayer(aiModels);
  const [keyTitle, setKeyTitle] = useState<string>();
  const [peopleTitle, setPeopleTitle] = useState<string>();
  const [searchStep, setSearchStep] = useState("");
  const step =
    aiLayer === "add"
      ? 1
      : aiLayer === "check"
        ? 2
        : aiLayer === "choose"
          ? 3
          : 0;
  const positionText = isSearchLayer(aiLayer)
    ? searchStep
    : step
      ? fill(t.aiModels.company.step, { n: step })
      : "";
  const position = positionText ? (
    <span className="text-muted-foreground text-xs">{positionText}</span>
  ) : null;
  const attention = useAIModelsAttention();
  const innerTitle = peoplePage
    ? (peopleTitle ??
      (peoplePage === "message"
        ? labels.peopleMessage
        : peoplePage === LINK_PAGE
          ? labels.people
          : t.settings.account.addPersonTitle))
    : list
      ? t.connections[list === "address" ? "byAddress" : list].heading
      : sub
        ? channelHeading(
            sub,
            channels.groups,
            locale === "zh-CN",
            administrator,
            t.pages.appName,
          )
        : aiLayer
          ? isSearchLayer(aiLayer)
            ? (keyTitle ?? t.aiModels.lead.search)
            : aiLayer === "detail"
              ? (keyTitle ?? t.aiModels.lead.keys)
              : aiLayer === "models" || aiLayer === "replace"
                ? t.aiModels.company[aiLayer]
                : aiLayer === "add" ||
                    aiLayer === "check" ||
                    aiLayer === "choose"
                  ? t.aiModels.noModel.button
                  : t.aiModels.lead[aiLayer]
          : undefined;
  // A page of one of the company's apps carries that app's picture.
  const path = sub?.split("/");
  const channel =
    (path?.[2] ? path[1] : path?.[0]) ??
    (active === "channels" && telegramOnly ? "telegram" : undefined);
  const channelProvider = channel
    ? channels.groups.get(channel)?.provider
    : undefined;
  const channelMark =
    channel && (channelProvider ?? channel === "telegram") ? (
      <ChannelMark id={channel} provider={channelProvider} />
    ) : null;
  const back = sub ? backFromChatApp : aiLayer ? closeAIModelsLayer : null;
  const activeLabel =
    innerTitle ??
    [...primary, ...additional].find(({ id }) => id === active)?.label ??
    labels.account;
  const showList = desktop || defaultSection === "list";
  const showSection = desktop || !showList;
  const SectionHeading = aiModels ? "h1" : "h2";

  const innerRef = useRef<HTMLHeadingElement>(null);
  const focusTitle = () =>
    (desktop ? innerRef : titleRef).current?.focus({ preventScroll: true });
  // For where the whole group of rows can disappear when a page is left.
  const focusSection = (section: SettingsSectionId) =>
    (desktop ? rowRefs.current.get(section) : titleRef.current)?.focus({
      preventScroll: true,
    });
  useLayoutEffect(() => {
    if (sub || aiLayer) {
      // A page that opens with a result has put the focus on it already.
      if (!contentRef.current?.querySelector("[role=status]:focus"))
        (desktop ? innerRef : titleRef).current?.focus({ preventScroll: true });
      if (contentRef.current) contentRef.current.scrollTop = 0;
    }
  }, [sub, aiLayer, desktop]);
  useEffect(() => {
    if (listsPeople && user) listedPeopleTo.add(user.id);
  }, [listsPeople, user]);
  // Whether the role is still theirs, only the server knows.
  const asksWho = active === "people" && olderPeople;
  useEffect(() => {
    if (asksWho) void refreshUser();
  }, [asksWho, refreshUser]);
  // The row and the list go together, and would take the focus along.
  useLayoutEffect(() => {
    if (
      peopleTaken &&
      active === "people" &&
      !document.activeElement?.closest("nav")
    )
      (desktop ? innerRef : titleRef).current?.focus({ preventScroll: true });
  }, [peopleTaken, active, desktop]);
  // Back can leave a list before the page that would return the focus to its
  // row is loaded. Settings keeps the list for it, with the focus on the title.
  const leftList = useRef<ConnectionsPage>(undefined);
  const shownList = useRef(list);
  useLayoutEffect(() => {
    const left = shownList.current;
    shownList.current = list;
    if (list || active !== "connections") leftList.current = undefined;
    // Not where a section was pressed to leave: the focus stays on it.
    else if (left && !document.activeElement?.closest("nav")) {
      leftList.current = left;
      (desktop ? innerRef : titleRef).current?.focus({ preventScroll: true });
    }
  }, [list, active, desktop]);
  useLayoutEffect(() => {
    if (defaultSection === previousLocation.current) return;
    const previous = previousLocation.current;
    previousLocation.current = defaultSection;
    if (desktop) {
      if (contentRef.current) contentRef.current.scrollTop = 0;
      // Led here from another section, whose pressed button is gone.
      if (defaultSection === "who" || previous === "who")
        if (!document.activeElement?.closest("nav"))
          innerRef.current?.focus({ preventScroll: true });
      return;
    }
    if (defaultSection === "list") {
      if (listRef.current) listRef.current.scrollTop = scrollTop.current;
      if (previous !== "list" && rowRefs.current.has(previous)) {
        rowRefs.current.get(previous)?.focus({ preventScroll: true });
        return;
      }
    }
    titleRef.current?.focus({ preventScroll: true });
  }, [defaultSection, desktop]);

  function renderRows(rows: Readonly<typeof allRows>, heading?: string) {
    if (!rows.length) return null;
    return (
      <>
        {heading && (
          <h3 className="text-muted-foreground px-2 pt-4 pb-1 text-sm font-semibold [overflow-wrap:anywhere]">
            {heading}
          </h3>
        )}
        <ul className="max-md:divide-border max-md:divide-y max-md:border-b">
          {rows.map(({ id, label, icon: Icon }) => (
            <li key={id}>
              <button
                type="button"
                ref={(element) => {
                  if (element) rowRefs.current.set(id, element);
                  else rowRefs.current.delete(id);
                }}
                aria-label={label}
                aria-describedby={
                  values[id] ? `settings-value-${id}` : undefined
                }
                aria-current={desktop && active === id ? "page" : undefined}
                onClick={() => {
                  scrollTop.current = listRef.current?.scrollTop ?? 0;
                  selectSettingsSection(id);
                }}
                className={cn(
                  "control-target hover:bg-muted focus-visible:outline-ring flex min-h-11 w-full min-w-0 items-center gap-2 px-2 py-2.5 text-left md:rounded-lg md:py-2",
                  desktop && active === id && "bg-muted",
                )}
              >
                <Icon
                  aria-hidden="true"
                  className="text-muted-foreground size-4 shrink-0"
                />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-semibold">
                    {label}
                  </span>
                  {values[id] && (
                    <span
                      className={cn(
                        "block text-xs",
                        id === "who" && "whitespace-normal",
                        // The names of what to check are read whole.
                        (id === "channels" && needs.channels) ||
                          (id === "connections" && needs.connections)
                          ? "text-warn [overflow-wrap:anywhere]"
                          : id === "aiModels" && attention
                            ? "text-warn truncate"
                            : "text-muted-foreground truncate",
                      )}
                      id={`settings-value-${id}`}
                      title={values[id]}
                    >
                      {id === "aiModels" && attention && (
                        <span
                          data-mark="attention"
                          aria-hidden="true"
                          className="bg-bad mr-1.5 inline-block size-2 rounded-full align-middle"
                        />
                      )}
                      {values[id]}
                    </span>
                  )}
                </span>
                <ChevronRightIcon
                  aria-hidden="true"
                  className="text-muted-foreground size-4 shrink-0 md:hidden"
                />
              </button>
            </li>
          ))}
        </ul>
      </>
    );
  }

  return (
    <Dialog {...dialogProps} historyEntry={false}>
      <DialogContent
        showCloseButton={false}
        aria-describedby={undefined}
        className="settings-navigation flex w-full max-w-[880px]! flex-col gap-0! p-0! md:w-[calc(100%_-_24px)]"
        onEscapeKeyDown={(event) => {
          if (back) {
            event.preventDefault();
            back();
            return;
          }
          if (!desktop && showSection) {
            event.preventDefault();
            backToSettingsList();
          }
        }}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          // What was just refused is read first.
          if (contentRef.current?.querySelector("[data-lost-role]:focus"))
            return;
          // A list or an app's page opened by its address can be there at once:
          // its title has the focus, not the section at the left. So has a page
          // without a row, and "Who can see what", which is led to for itself.
          const row =
            sub || active === "who" ? undefined : rowRefs.current.get(active);
          const focus = desktop ? (row ?? innerRef.current) : titleRef.current;
          focus?.focus({ preventScroll: true });
        }}
        onCloseAutoFocus={(event) => {
          if (opener?.isConnected) {
            event.preventDefault();
            opener.focus({ preventScroll: true });
          }
        }}
      >
        <div className="border-border flex shrink-0 items-center gap-2 border-b py-2 pr-1.5 pl-4">
          {!desktop && showSection && (
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label={copy.back}
              className="-ml-3"
              onClick={back ?? backToSettingsList}
            >
              <ArrowLeftIcon />
            </Button>
          )}
          {!desktop && !showList && !path?.[1] && channelMark}
          {/* The step moves under a title that needs the whole line. */}
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2">
            {/* An app's long title takes the line under its picture rather than
                break inside a word. */}
            {!desktop && path?.[1] && channelMark}
            {/* On phones, the active model view takes over the dialog heading. */}
            <DialogTitle
              ref={titleRef}
              tabIndex={-1}
              asChild={aiModels && !desktop && !showList}
              className={cn(
                "min-w-0 flex-auto focus:outline-none",
                aiLayer && !desktop ? "[overflow-wrap:anywhere]" : "truncate",
                // The name of a page is read whole: it breaks between words.
                !desktop &&
                  !showList &&
                  !aiLayer &&
                  "basis-[7em] [overflow-wrap:break-word] break-keep whitespace-normal",
              )}
            >
              {aiModels && !desktop && !showList ? (
                <h1>{activeLabel}</h1>
              ) : desktop || showList ? (
                t.settings.title
              ) : (
                activeLabel
              )}
            </DialogTitle>
            {!desktop && position}
          </div>
          <DialogClose asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label={t.common.close}
            >
              <XIcon />
            </Button>
          </DialogClose>
        </div>
        <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] md:grid-cols-[256px_minmax(0,1fr)]">
          {showList && (
            <nav
              ref={listRef}
              aria-label={copy.sectionsLabel}
              className="min-h-0 overflow-y-auto overscroll-contain px-4 pt-2 pb-4 md:border-r md:px-2"
            >
              {renderRows(own)}
              {renderRows(more, copy.more)}
              {renderRows(administration, copy.administrators)}
              {firstPage && <CompanyPageRow />}
            </nav>
          )}
          {showSection && (
            <section
              ref={contentRef}
              aria-label={activeLabel}
              tabIndex={active === "about" ? 0 : undefined}
              className={cn(
                "min-h-0 min-w-0 overflow-x-hidden overflow-y-auto overscroll-contain p-4 [overflow-wrap:anywhere] md:px-6",
                (peoplePage !== undefined ||
                  step > 1 ||
                  aiLayer === "models" ||
                  aiLayer === "replace" ||
                  aiLayer === "searchReplace" ||
                  aiLayer === "searchAdd") &&
                  "flex flex-col",
              )}
            >
              {desktop && (
                <div className="mb-4 flex items-center gap-2">
                  {back && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={copy.back}
                      onClick={back}
                    >
                      <ArrowLeftIcon />
                    </Button>
                  )}
                  {channelMark}
                  <SectionHeading
                    ref={innerRef}
                    tabIndex={-1}
                    className="text-lg font-semibold"
                  >
                    {activeLabel}
                  </SectionHeading>
                  {position}
                </div>
              )}
              <DialogHistory.Provider value={historyScope}>
                {/* A page that is offered anyway doesn't wait: it would ask again
                    as it opens, and wait again, for as long as reads fail. */}
                {waits && presentationLoading ? (
                  <SettingsPageLoading />
                ) : waits && presentationUnread ? (
                  <SettingsPageUnread focusTitle={focusTitle} />
                ) : notOffered &&
                  active === "aiModels" &&
                  wasRefused(user?.id) ? (
                  <LostRole>{copy.notAvailable}</LostRole>
                ) : notOffered ? (
                  <p role="status" className="text-sm">
                    {administrator && !(active === "people" && peopleTaken)
                      ? copy.notSwitchedOn(providerName)
                      : copy.notAvailable}
                  </p>
                ) : (
                  <>
                    {active === "account" && <AccountSettingsPage />}
                    {active === "appearance" && <AppearanceSettingsPage />}
                    {active === "memory" && <MemorySettingsPage />}
                    {active === "connections" && (
                      <ConnectionsSettingsPage
                        title={desktop ? innerRef : titleRef}
                        leftList={leftList}
                        focusSection={() => focusSection("connections")}
                      />
                    )}
                    {active === "subagents" && <SubagentSettingsPage />}
                    {active === "skills" && <SkillSettingsPage />}
                    {active === "notification" && (
                      <NotificationSettingsPage notification={notification} />
                    )}
                    {active === "customAgents" && <CustomAgentsSettingsPage />}
                    {active === "channels" && (
                      <ChannelsSettingsPage
                        {...channels}
                        app={sub}
                        telegramSummary={rowValues.channels}
                        telegramWarns={
                          needs.bots > 0 && !telegramPaused(telegram)
                        }
                        focusTitle={focusTitle}
                        focusSection={() => focusSection("channels")}
                      />
                    )}
                    {active === "who" && <WhoCanSeePage />}
                    {active === "about" && (
                      <AboutSettingsPage focusTitle={focusTitle} />
                    )}
                    {active === "people" &&
                      (listsPeople ? (
                        <PeopleListPage
                          page={peoplePage}
                          title={desktop ? innerRef : titleRef}
                          focusSection={focusSection}
                          onTitle={setPeopleTitle}
                        />
                      ) : (
                        <PeopleSettingsPage />
                      ))}
                    {aiModels && (
                      <AIModelsPage
                        onTitle={setKeyTitle}
                        onPosition={setSearchStep}
                      />
                    )}
                  </>
                )}
              </DialogHistory.Provider>
            </section>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
