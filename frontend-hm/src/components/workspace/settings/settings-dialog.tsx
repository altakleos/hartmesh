"use client";

import {
  BellIcon,
  BotIcon,
  CableIcon,
  InfoIcon,
  BrainIcon,
  PaletteIcon,
  PlugZapIcon,
  SparklesIcon,
  UsersRoundIcon,
  UserIcon,
  PlugIcon,
} from "lucide-react";
import dynamic from "next/dynamic";
import { useEffect, useMemo, useState } from "react";

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useChannelProviders } from "@/core/channels/hooks";
import {
  useAgentInstances,
  useDeveloperSurfacesVisible,
  useWorkspacePresentation,
} from "@/core/features";
import { useBranding } from "@/core/features";
import { useCustomerAdministration, useTelegram } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

import { ConnectionAttention } from "../connections/attention";

import {
  resolveActiveSection,
  visibleSettingsSections,
  type SettingsSectionId,
} from "./settings-sections";

function SettingsPageLoading() {
  return (
    <p role="status" className="text-muted-foreground py-8 text-center text-sm">
      Loading…
    </p>
  );
}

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
const IntegrationsSettingsPage = dynamic(
  () =>
    import("./integrations-settings-page").then(
      (module) => module.IntegrationsSettingsPage,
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

type SettingsDialogProps = React.ComponentProps<typeof Dialog> & {
  defaultSection?: SettingsSectionId;
};

export function SettingsDialog(props: SettingsDialogProps) {
  const { defaultSection = "appearance", ...dialogProps } = props;
  const { t } = useI18n();
  const { companyName } = useBranding();
  const developerSurfacesVisible = useDeveloperSurfacesVisible();
  const { localSkillManagement } = useCustomerAdministration();
  // The screens stay offered while the deployment's answer is unknown, so a
  // deep link to a hidden one would otherwise mount it — and fire its
  // fetches — for the moment before the answer lands.
  const { isLoading: presentationLoading } = useWorkspacePresentation();
  const [activeSection, setActiveSection] =
    useState<SettingsSectionId>(defaultSection);

  useEffect(() => {
    // When opening the dialog, ensure the active section follows the caller's intent.
    // This allows triggers like "About" to open the dialog directly on that page.
    if (dialogProps.open) {
      setActiveSection(defaultSection);
    }
  }, [defaultSection, dialogProps.open]);

  const telegram = useTelegram();
  const { providers: channelProviders } = useChannelProviders();
  // The gate of the custom-agent pages themselves.
  const agents = useAgentInstances();
  const customAgents = agents.known && agents.enabled;

  const sections = useMemo(
    () => [
      {
        id: "account",
        label: t.settings.sections.account,
        icon: UserIcon,
      },
      {
        id: "appearance",
        label: t.settings.sections.appearance,
        icon: PaletteIcon,
      },
      {
        id: "notification",
        label: t.settings.sections.notification,
        icon: BellIcon,
      },
      ...(customAgents
        ? [
            {
              id: "customAgents",
              label: t.settings.sections.customAgents,
              icon: BotIcon,
            },
          ]
        : []),
      {
        id: "channels",
        label:
          telegram.known && !channelProviders.some(({ enabled }) => enabled)
            ? t.telegramBots.sectionLabel
            : t.settings.sections.channels,
        icon: CableIcon,
      },
      {
        id: "integrations",
        label: t.settings.sections.integrations,
        icon: PlugZapIcon,
      },
      {
        id: "memory",
        label: t.settings.sections.memory,
        icon: BrainIcon,
      },
      { id: "connections", label: t.connections.section, icon: PlugIcon },
      {
        id: "subagents",
        label: t.settings.sections.subagents,
        icon: UsersRoundIcon,
      },
      { id: "skills", label: t.settings.sections.skills, icon: SparklesIcon },
      { id: "about", label: t.settings.sections.about, icon: InfoIcon },
    ],
    [
      channelProviders,
      customAgents,
      t.settings.sections.customAgents,
      t.telegramBots.sectionLabel,
      telegram.known,
      t.settings.sections.account,
      t.settings.sections.appearance,
      t.settings.sections.channels,
      t.settings.sections.integrations,
      t.settings.sections.memory,
      t.connections.section,
      t.settings.sections.subagents,
      t.settings.sections.skills,
      t.settings.sections.notification,
      t.settings.sections.about,
    ],
  );
  const visibleSections = useMemo(
    () =>
      visibleSettingsSections(
        sections,
        developerSurfacesVisible,
        localSkillManagement,
      ),
    [developerSurfacesVisible, localSkillManagement, sections],
  );
  const activeVisibleSection = resolveActiveSection(
    visibleSections,
    activeSection,
  );
  return (
    <Dialog
      {...dialogProps}
      onOpenChange={(open) => props.onOpenChange?.(open)}
    >
      <DialogContent
        className="flex h-[75vh] max-h-[calc(100vh-2rem)] flex-col sm:max-w-5xl md:max-w-6xl"
        aria-describedby={undefined}
      >
        <DialogHeader className="gap-1">
          <DialogTitle>{t.settings.title}</DialogTitle>
          <p className="text-muted-foreground text-sm">
            {companyName === null
              ? t.settings.description
              : t.settings.descriptionForCompany}
          </p>
        </DialogHeader>
        <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] gap-4 md:grid-cols-[220px_minmax(0,1fr)]">
          <nav className="bg-sidebar min-h-0 overflow-y-auto rounded-lg border p-2">
            <ul className="space-y-1 pr-1">
              {visibleSections.map(({ id, label, icon: Icon }) => {
                const active = activeVisibleSection === id;
                return (
                  <li key={id}>
                    <button
                      type="button"
                      onClick={() => setActiveSection(id as SettingsSectionId)}
                      className={cn(
                        "flex w-full items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors",
                        active
                          ? "bg-primary text-primary-foreground shadow-sm"
                          : "text-muted-foreground hover:bg-muted hover:text-foreground",
                      )}
                    >
                      <Icon className="size-4" />
                      <span>{label}</span>
                      {id === "connections" && <ConnectionAttention />}
                    </button>
                  </li>
                );
              })}
            </ul>
          </nav>
          {/* Radix wraps this in a table, which an unbreakable row would widen past the phone. */}
          <ScrollArea className="h-full min-h-0 rounded-lg border [&>[data-radix-scroll-area-viewport]>div]:!block">
            <div className="space-y-8 p-6">
              {presentationLoading && <SettingsPageLoading />}
              {!presentationLoading && (
                <>
                  {activeVisibleSection === "account" && (
                    <AccountSettingsPage />
                  )}
                  {activeVisibleSection === "appearance" && (
                    <AppearanceSettingsPage />
                  )}
                  {activeVisibleSection === "memory" && <MemorySettingsPage />}
                  {activeVisibleSection === "connections" && (
                    <ConnectionsSettingsPage />
                  )}
                  {activeVisibleSection === "subagents" && (
                    <SubagentSettingsPage />
                  )}
                  {activeVisibleSection === "skills" && (
                    <SkillSettingsPage
                      onClose={() => props.onOpenChange?.(false)}
                    />
                  )}
                  {activeVisibleSection === "notification" && (
                    <NotificationSettingsPage />
                  )}
                  {activeVisibleSection === "customAgents" && (
                    <CustomAgentsSettingsPage
                      onClose={() => props.onOpenChange?.(false)}
                    />
                  )}
                  {activeVisibleSection === "channels" && (
                    <ChannelsSettingsPage />
                  )}
                  {activeVisibleSection === "integrations" && (
                    <IntegrationsSettingsPage />
                  )}
                  {activeVisibleSection === "about" && <AboutSettingsPage />}
                </>
              )}
            </div>
          </ScrollArea>
        </div>
      </DialogContent>
    </Dialog>
  );
}
