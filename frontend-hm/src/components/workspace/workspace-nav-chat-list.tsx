"use client";

import {
  BotIcon,
  CalendarClock,
  FolderIcon,
  MessagesSquare,
  TriangleAlertIcon,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useId } from "react";

import {
  SidebarGroup,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
} from "@/components/ui/sidebar";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { AttentionNav } from "@/components/workspace/attention/nav";
import { useSynthNotices } from "@/core/agent-instances/notices";
import { useAgentInstances, useSpacesPageVisible } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { useScheduledTaskNotices } from "@/core/scheduled-tasks/hooks";
import { scheduledTaskNoticeMark } from "@/core/scheduled-tasks/presentation";

function Entry({
  href,
  label,
  icon: Icon,
  inert = false,
  explanation,
  warning = false,
  mark,
}: {
  href: string;
  label: string;
  icon: LucideIcon;
  inert?: boolean;
  explanation?: string;
  warning?: boolean;
  mark?: { count: number; label: string; alert?: boolean };
}) {
  const pathname = usePathname();
  const id = useId();
  const current =
    pathname === href ||
    (href !== "/workspace/chats" && pathname.startsWith(`${href}/`));
  const content = (
    <>
      <Icon />
      <span>{label}</span>
      {warning && (
        <TriangleAlertIcon className="text-warn ml-auto size-4" aria-hidden />
      )}
      {mark && (
        <span
          role="img"
          aria-label={mark.label}
          title={mark.label}
          aria-hidden={mark.alert ? true : undefined}
          className={
            mark.alert
              ? "text-destructive ml-auto flex items-center gap-1 text-xs font-semibold"
              : warning
                ? undefined
                : "ml-auto"
          }
        >
          {mark.alert && <TriangleAlertIcon className="size-3.5" aria-hidden />}
          {mark.count}
        </span>
      )}
    </>
  );
  const button = inert ? (
    <SidebarMenuButton
      className="text-muted-foreground/50"
      aria-disabled
      aria-describedby={explanation ? id : undefined}
    >
      {content}
    </SidebarMenuButton>
  ) : (
    <SidebarMenuButton isActive={current} asChild>
      <Link
        className="text-foreground"
        href={href}
        aria-current={current ? "page" : undefined}
        aria-label={mark?.alert ? mark.label : undefined}
        aria-describedby={explanation ? id : undefined}
      >
        {content}
      </Link>
    </SidebarMenuButton>
  );
  return (
    <SidebarMenuItem>
      {explanation ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <span
              className={
                inert ? "block w-full cursor-not-allowed" : "block w-full"
              }
            >
              {button}
              <span id={id} className="sr-only">
                {explanation}
              </span>
            </span>
          </TooltipTrigger>
          <TooltipContent side="right">{explanation}</TooltipContent>
        </Tooltip>
      ) : (
        button
      )}
    </SidebarMenuItem>
  );
}

export function WorkspaceNavChatList() {
  const { t } = useI18n();
  const agents = useAgentInstances();
  const spacesVisible = useSpacesPageVisible();
  const available = agents.known && agents.enabled && !agents.isLoading;
  const waiting = available && agents.execution === "unavailable";
  const { newForMe, ownerless } = useSynthNotices();
  const { data: taskNotices } = useScheduledTaskNotices();
  const notOffered =
    available &&
    ((agents.execution === "ready" && agents.synths.allowed === 0) ||
      agents.reason === "agents-none");
  const marked = newForMe + ownerless;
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
          inert={!available || notOffered}
          warning={waiting && !notOffered}
          explanation={
            agents.isLoading
              ? undefined
              : notOffered
                ? t.sidebar.synthsOff
                : !available || waiting
                  ? t.sidebar.synthsUnavailable
                  : undefined
          }
          mark={
            available && !notOffered && marked > 0
              ? {
                  count: marked,
                  label: ownerless
                    ? t.sidebar.synthsMarkOwnerless(newForMe, ownerless)
                    : t.sidebar.synthsMark(newForMe),
                }
              : undefined
          }
        />
        {spacesVisible && (
          <Entry
            href="/workspace/spaces"
            label={t.storageSpaces.title}
            icon={FolderIcon}
          />
        )}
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
      </SidebarMenu>
    </SidebarGroup>
  );
}
