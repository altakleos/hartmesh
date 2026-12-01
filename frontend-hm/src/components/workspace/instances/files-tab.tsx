"use client";

import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { PeopleLine } from "@/components/workspace/chats/people-line";
import { synthURL, type FilePlace } from "@/core/agent-instances/addresses";
import { dateTimeText } from "@/core/agent-instances/dates";
import { hasCeiling } from "@/core/agent-instances/presentation";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import {
  isOwner,
  type SynthConversation,
  type SynthDetail,
} from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";

import { AreaFiles } from "./area-files";
import { useSynthConversations } from "./conversations-tab";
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
    <section className="space-y-4">
      <nav
        className="flex flex-wrap gap-2"
        aria-label={t.agentInstances.tabs.files}
      >
        {(
          [
            ["library", copy.library.switch],
            ["conversations", copy.library.myConversations],
          ] as const
        ).map(([value, label]) => (
          <Link
            key={value}
            aria-current={
              (shown === "conversations") === (value === "conversations")
                ? "page"
                : undefined
            }
            className="aria-[current=page]:bg-muted rounded border px-3 py-2 text-sm aria-[current=page]:font-semibold"
            href={synthURL(instance.id, { tab: "files", place: value })}
          >
            {label}
          </Link>
        ))}
      </nav>
      {shown === "library" ? (
        <>
          {earlier && (
            <Link
              className="block rounded border p-3 font-medium underline"
              href={synthURL(instance.id, {
                tab: "files",
                place: "before-upgrade",
              })}
            >
              {copy.files.beforeUpgrade}
            </Link>
          )}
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
  const [opened, setOpened] = useState<SynthConversation>();
  const rows = list.isError
    ? []
    : (list.data?.pages.flatMap((page) => page.conversations) ?? []);
  const titleOf = (row: SynthConversation) =>
    row.title?.trim() ? row.title : copy.untitled;
  return (
    <section
      className="space-y-3"
      aria-label={t.synths.library.myConversations}
    >
      {instance.sharing === "shared" && (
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
          <h3 className="font-medium">{titleOf(opened)}</h3>
          <AreaFiles
            key={opened.thread_id}
            synth={instance}
            area={{
              kind: "conversation",
              instance: instance.id,
              thread: opened.thread_id,
            }}
            reader={reader}
            empty={t.synths.files.conversationEmpty(instance.name)}
          />
        </>
      ) : list.isPending ? (
        <p role="status">{t.agentInstances.loading}</p>
      ) : list.isError ? (
        <p role="alert">{copy.loadFailed}</p>
      ) : !rows.length ? (
        <p>{t.synths.conversations.empty(instance.name)}</p>
      ) : (
        <ul className="space-y-2">
          {rows.map((row) => (
            <li key={row.thread_id} className="rounded border p-3">
              <button
                type="button"
                className="font-medium underline"
                onClick={() => setOpened(row)}
              >
                {titleOf(row)}
              </button>
              <p className="text-muted-foreground flex flex-wrap gap-x-3 text-sm">
                <span>
                  <PeopleLine
                    ids={row.participant_ids}
                    count={row.participant_count}
                  />
                </span>
                <span>{dateTimeText(row.updated_at, locale)}</span>
              </p>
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
