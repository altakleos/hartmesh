"use client";
import { useQuery } from "@tanstack/react-query";
import { CheckIcon, SearchIcon } from "lucide-react";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import { Input } from "@/components/ui/input";
import { write } from "@/core/agent-instances/api";
import { useAuth } from "@/core/auth/AuthProvider";
import { getBackendBaseURL } from "@/core/config";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { zonePlace, scheduleDay } from "@/core/scheduled-tasks/task-overview";
import { shouldShowInPrimaryThreadLists } from "@/core/sidecar/thread";

type Row = { id: string; name: string; date?: string; alias?: string };
type Conversation = {
  thread_id: string;
  owner_user_id?: string;
  metadata?: Record<string, unknown>;
  agent_instance?: unknown;
  values?: { title?: string };
  updated_at?: string;
};
function useConversations(enabled: boolean) {
  const { user } = useAuth();
  const { t } = useI18n();
  return useQuery({
    queryKey: ["schedule-conversations", user?.id],
    enabled: enabled && !!user,
    retry: false,
    queryFn: async ({ signal }) => {
      const rows: Row[] = [];
      for (let offset = 0; ; offset += 25) {
        const items = await write<Conversation[]>(
          getBackendBaseURL() + "/api/threads/search",
          "POST",
          { offset, limit: 25, archived: false },
          signal,
        );
        for (const item of items) {
          if (
            item.owner_user_id !== user?.id ||
            item.agent_instance ||
            !shouldShowInPrimaryThreadLists(item)
          )
            continue;
          rows.push({
            id: item.thread_id,
            name: item.values?.title?.trim()
              ? item.values.title
              : t.agentInstances.conversations.untitled,
            date: item.updated_at,
          });
        }
        if (items.length < 25) return rows;
      }
    },
  });
}

type PickerProps = {
  returnFocus: React.RefObject<HTMLButtonElement | null>;
  selected: string;
  close: () => void;
  choose: (id: string, name: string) => void;
} & ({ kind: "zone"; device: string; options: string[] } | { kind: "chat" });
export function TaskPicker(props: PickerProps) {
  const { t, locale } = useI18n();
  const copy = t.scheduledTasks.editor;
  const overview = scheduledTaskOverviewTranslations(locale);
  const chat = props.kind === "chat";
  const chats = useConversations(chat);
  const [filter, setFilter] = useState("");
  const [count, setCount] = useState(20);
  const field = useRef<HTMLInputElement>(null);
  const label = chat ? copy.find : copy.city;
  const rows: Row[] =
    props.kind === "zone"
      ? [...new Set([props.device, ...props.options, "UTC"])]
          .filter(Boolean)
          .map((id) => ({ id, ...zonePlace(id) }))
      : (chats.data ?? []);
  const query = filter.trim().toLocaleLowerCase(locale);
  const visible = rows.filter((row) =>
    [row.name, row.alias].some((value) =>
      value?.toLocaleLowerCase(locale).includes(query),
    ),
  );
  const page = chat ? visible.slice(0, count) : visible;
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) props.close();
      }}
    >
      <DialogContent
        returnFocus={props.returnFocus}
        className={
          chat
            ? "grid min-h-0 grid-rows-[auto_auto_minmax(0,1fr)_auto] gap-3"
            : "grid min-h-0 grid-rows-[auto_auto_auto_minmax(0,1fr)] gap-3"
        }
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          field.current?.focus();
        }}
      >
        <DialogHeader>
          <DialogTitle>{chat ? copy.choose : copy.zone}</DialogTitle>
        </DialogHeader>
        <DialogDescription className={chat ? "order-last text-sm" : "text-sm"}>
          {chat ? copy.listHelp(t.pages.appName) : copy.zoneHelp}
        </DialogDescription>
        <div className="relative">
          <SearchIcon
            aria-hidden
            className="pointer-events-none absolute top-1/2 left-3 z-10 size-4 -translate-y-1/2"
          />
          <Input
            className="pl-9"
            ref={field}
            type="search"
            aria-label={label}
            placeholder={label}
            value={filter}
            onChange={(e) => {
              setFilter(e.target.value);
              setCount(20);
            }}
          />
        </div>
        {chat && chats.isPending ? (
          <p role="status">{t.common.loading}</p>
        ) : chat && chats.error ? (
          <div role="alert">
            {copy.loadFailed}{" "}
            <Button type="button" onClick={() => void chats.refetch()}>
              {copy.retry}
            </Button>
          </div>
        ) : !page.length ? (
          <p role="status" className="wrap-anywhere">
            {chat
              ? rows.length
                ? copy.noMatch(filter)
                : copy.empty
              : copy.noCity(filter)}
          </p>
        ) : (
          <div className="min-h-0 divide-y overflow-y-auto">
            {page.map((row) => (
              <button
                key={row.id}
                type="button"
                className="control-target hover:bg-muted flex w-full items-center gap-2 px-2 py-2 text-left wrap-anywhere"
                onClick={() => {
                  closeWorkspaceDialogThen(props.close, () =>
                    props.choose(row.id, row.name),
                  );
                }}
              >
                {!chat && (
                  <CheckIcon
                    aria-hidden
                    className={
                      props.selected === row.id ? "size-4" : "invisible size-4"
                    }
                  />
                )}
                <span
                  className={
                    chat || row.id === props.selected
                      ? "min-w-0 font-semibold"
                      : "min-w-0"
                  }
                >
                  {props.kind === "zone" && props.device === row.id
                    ? copy.device(row.name)
                    : row.name}
                  {row.date && (
                    <span className="text-muted-foreground block text-sm font-normal first-letter:uppercase">
                      {scheduleDay(
                        row.date,
                        locale,
                        Intl.DateTimeFormat().resolvedOptions().timeZone,
                        (d) =>
                          [
                            overview.yesterday,
                            overview.today,
                            overview.tomorrow,
                          ][d + 1]!,
                      )}
                    </span>
                  )}
                </span>
              </button>
            ))}
            {visible.length > page.length && (
              <Button
                type="button"
                variant="ghost"
                onClick={(e) => {
                  const parent = e.currentTarget.parentElement;
                  setCount(count + 20);
                  requestAnimationFrame(() =>
                    parent?.querySelectorAll("button")[count]?.focus(),
                  );
                }}
              >
                {copy.more}
              </Button>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
