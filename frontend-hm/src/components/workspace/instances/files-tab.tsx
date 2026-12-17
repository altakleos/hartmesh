"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { displayFileDay } from "@/components/workspace/file-browser/workspace-files-list";
import { synthURL, type FilePlace } from "@/core/agent-instances/addresses";
import { hasCeiling } from "@/core/agent-instances/presentation";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import {
  isOwner,
  type SynthConversation,
  type SynthDetail,
} from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";

import { AreaFiles } from "./area-files";
import { useSynthConversations } from "./conversations-tab";
import { enterFileView } from "./file-view";
import { LibraryFiles } from "./library-files";
import { useRefusalReader } from "./refusal-reader";

export function FilesTab({
  instance,
  place,
  folder,
  changed,
}: {
  instance: SynthDetail;
  place: FilePlace;
  folder?: string;
  changed?: () => void;
}) {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.synths;
  const reader = useRefusalReader(instance);
  const earlier = isOwner(instance) && instance.before_upgrade;
  // Anyone else who arrives at the folder of earlier files is in the library.
  const shown = place === "before-upgrade" && !earlier ? "library" : place;
  if (!user || !hasCeiling(user.permissions, "agents:read")) return null;
  return (
    <section className="min-w-0 space-y-3 max-lg:min-h-[calc(100dvh-7rem)]">
      <nav
        className="bg-muted flex flex-wrap rounded-xl border p-1"
        aria-label={t.agentInstances.tabs.files}
      >
        {(
          [
            ["library", copy.library.switch],
            ["conversations", copy.library.myConversations],
            ...(earlier
              ? [["before-upgrade", copy.files.beforeUpgrade] as const]
              : []),
          ] as const
        ).map(([value, label]) => (
          <Link
            key={value}
            aria-current={shown === value ? "page" : undefined}
            className="control-target aria-[current=page]:bg-background flex grow items-center justify-center rounded-lg px-2 text-sm aria-[current=page]:font-semibold aria-[current=page]:shadow-sm"
            href={synthURL(instance.id, { tab: "files", place: value })}
          >
            {label}
          </Link>
        ))}
      </nav>
      {shown === "library" ? (
        <>
          <LibraryFiles
            key={`${user.id}:${instance.id}:${instance.access}:${folder}`}
            instance={instance}
            reader={reader}
            initialFolder={folder}
            changed={changed}
          />
        </>
      ) : shown === "before-upgrade" ? (
        <section className="space-y-3" aria-label={copy.files.beforeUpgrade}>
          <h2 className="text-lg font-semibold">{copy.files.beforeUpgrade}</h2>
          <p>
            {instance.sharing === "shared"
              ? copy.files.beforeUpgradeNote(instance.name)
              : copy.files.beforeUpgradeNotePrivate(instance.name)}
          </p>
          <AreaFiles
            key={`${user.id}:${instance.id}`}
            synth={instance}
            area={{ kind: "before-upgrade", instance: instance.id }}
            reader={reader}
            empty={t.storageSpaces.empty}
            startingFolder={folder}
            changed={changed}
          />
        </section>
      ) : (
        <MyConversations instance={instance} reader={reader} />
      )}
    </section>
  );
}

function MyConversations({
  instance,
  reader,
}: {
  instance: SynthDetail;
  reader: RefusalReader;
}) {
  const { t, locale } = useI18n();
  const copy = t.agentInstances.conversations;
  const list = useSynthConversations(instance);
  const [thread, selectThread] = useState(() =>
    new URLSearchParams(location.search).get("thread"),
  );
  useEffect(() => {
    function restore() {
      selectThread(new URLSearchParams(location.search).get("thread"));
    }
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);
  function setOpened(row?: SynthConversation) {
    const url = new URL(location.href);
    url.searchParams.delete("file");
    url.searchParams.delete("folder");
    if (row) {
      url.searchParams.set("thread", row.thread_id);
    } else {
      url.searchParams.delete("thread");
    }
    if (enterFileView(url, "thread", !!row))
      selectThread(row?.thread_id ?? null);
  }
  const rows = list.isError
    ? []
    : (list.data?.pages.flatMap((page) => page.conversations) ?? []);
  const opened = rows.find((row) => row.thread_id === thread);
  useEffect(() => {
    if (!opened) return;
    const heading = document.getElementById("conversation-files-title");
    heading?.focus({ preventScroll: true });
    if (window.innerWidth < 1024)
      document
        .querySelector('[role="tablist"]')
        ?.scrollIntoView?.({ block: "start" });
  }, [opened]);
  const titleOf = (row: SynthConversation) =>
    row.title?.trim() ? row.title : copy.untitled;
  return (
    <section
      className="space-y-3"
      aria-label={t.synths.library.myConversations}
    >
      {!opened && (
        <p className="text-muted-foreground text-sm">
          {t.synths.library.conversationsNote(instance.name)}
        </p>
      )}
      {opened ? (
        <>
          <Button
            type="button"
            variant="outline"
            onClick={() => setOpened(undefined)}
          >
            {t.synths.library.myConversations}
          </Button>
          <h3
            id="conversation-files-title"
            tabIndex={-1}
            className="font-semibold wrap-anywhere"
          >
            {titleOf(opened)}
          </h3>
          <p className="text-muted-foreground text-sm">
            {t.synths.library.conversationNote}
          </p>
          <AreaFiles
            key={opened.thread_id}
            synth={instance}
            area={{
              kind: "conversation",
              instance: instance.id,
              thread: opened.thread_id,
            }}
            reader={reader}
            empty={t.synths.library.nothing}
          />
        </>
      ) : list.isPending ? (
        <p role="status">{t.agentInstances.loading}</p>
      ) : list.isError ? (
        <>
          <p role="alert">{copy.loadFailed}</p>
          <Button variant="outline" onClick={() => void list.refetch()}>
            {workspaceFilesTranslations(locale).tryAgain}
          </Button>
        </>
      ) : !rows.length ? (
        <p>{t.synths.conversations.empty(instance.name)}</p>
      ) : (
        <ul className="space-y-2">
          {rows.map((row) => (
            <li key={row.thread_id} className="border-b">
              <button
                type="button"
                className="control-target w-full py-2 text-left font-semibold wrap-anywhere"
                aria-label={titleOf(row)}
                onClick={() => setOpened(row)}
              >
                {titleOf(row)}
                <span className="text-muted-foreground block text-sm font-normal">
                  {displayFileDay(
                    new Date(row.updated_at),
                    locale,
                    workspaceFilesTranslations(locale),
                  )}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {!opened && list.hasNextPage && (
        <Button
          type="button"
          variant="outline"
          disabled={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          {t.agentInstances.more}
        </Button>
      )}
    </section>
  );
}
