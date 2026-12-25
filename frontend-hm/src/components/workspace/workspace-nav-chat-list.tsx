"use client";

import {
  BotIcon,
  Building2Icon,
  CalendarClock,
  FolderIcon,
  MessagesSquare,
  TriangleAlertIcon,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import {
  SidebarGroup,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
} from "@/components/ui/sidebar";
import { AttentionNav } from "@/components/workspace/attention/nav";
import { useSynthNotices } from "@/core/agent-instances/notices";
import { useAgentInstances, useSpacesPageVisible } from "@/core/features";
import { useGate } from "@/core/features/gates";
import { useCompanyPage } from "@/core/first-page/company";
import { useI18n } from "@/core/i18n/hooks";
import { useScheduledTaskNotices } from "@/core/scheduled-tasks/hooks";
import { scheduledTaskNoticeMark } from "@/core/scheduled-tasks/presentation";

import { useCompanySetupCopy } from "./company-setup/copy";

function Entry({
  href,
  label,
  icon: Icon,
  mark,
}: {
  href: string;
  label: string;
  icon: LucideIcon;
  mark?: { count: number; label: string; alert?: boolean };
}) {
  const pathname = usePathname();
  const current =
    pathname === href ||
    (href !== "/workspace/chats" && pathname.startsWith(`${href}/`));
  const content = (
    <>
      <Icon />
      <span>{label}</span>
      {mark && (
        <span
          role="img"
          aria-label={mark.label}
          data-theme-name=""
          title={mark.label}
          aria-hidden={mark.alert ? true : undefined}
          className={
            mark.alert
              ? "text-destructive ml-auto flex items-center gap-1 text-xs font-semibold"
              : "ml-auto"
          }
        >
          {mark.alert && <TriangleAlertIcon className="size-3.5" aria-hidden />}
          {mark.count}
        </span>
      )}
    </>
  );
  return (
    <SidebarMenuItem>
      <SidebarMenuButton isActive={current} asChild>
        <Link
          className="text-foreground"
          href={href}
          aria-current={current ? "page" : undefined}
          aria-label={mark?.alert ? mark.label : undefined}
        >
          {content}
        </Link>
      </SidebarMenuButton>
    </SidebarMenuItem>
  );
}

function SetupEntry() {
  const setup = useCompanyPage();
  const { copy, product } = useCompanySetupCopy();
  return setup.data?.away === false ? (
    <Entry
      href="/workspace/setup"
      label={copy.entry(product)}
      icon={Building2Icon}
    />
  ) : null;
}

export function WorkspaceNavChatList() {
  const { t } = useI18n();
  const agents = useAgentInstances();
  const spacesVisible = useSpacesPageVisible();
  const available = agents.known && agents.enabled && !agents.isLoading;
  const { newForMe, ownerless } = useSynthNotices();
  const { data: taskNotices } = useScheduledTaskNotices();
  const notOffered =
    available &&
    ((agents.execution === "ready" && agents.synths.allowed === 0) ||
      agents.reason === "agents-none");
  const marked = newForMe + ownerless;
  const firstPage = useGate("first_page");
  return (
    <SidebarGroup className="px-1 pt-0">
      <SidebarMenu className="gap-0">
        <AttentionNav enabled={available} />
        <Entry
          href="/workspace/chats"
          label={t.sidebar.chats}
          icon={MessagesSquare}
        />
        <Entry
          href="/workspace/synths"
          label={t.sidebar.synths}
          icon={BotIcon}
          mark={
            available &&
            agents.execution === "ready" &&
            !notOffered &&
            marked > 0
              ? {
                  count: marked,
                  label: ownerless
                    ? t.sidebar.synthsMarkOwnerless(newForMe, ownerless)
                    : t.sidebar.synthsMark(newForMe),
                }
              : undefined
          }
        />
        <Entry
          href="/workspace/files"
          label={t.sidebar.files}
          icon={FolderIcon}
        />
        <Entry
          href="/workspace/scheduled-tasks"
          label={t.sidebar.scheduledTasks}
          icon={CalendarClock}
          mark={scheduledTaskNoticeMark(taskNotices ?? [], t)}
        />
        {firstPage && <SetupEntry />}
        {/* Last, so that its arrival with the answer moves nothing. */}
        {spacesVisible && (
          <Entry
            href="/workspace/spaces"
            label={t.storageSpaces.title}
            icon={FolderIcon}
          />
        )}
      </SidebarMenu>
    </SidebarGroup>
  );
}
