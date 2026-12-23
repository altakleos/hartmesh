import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { switchSharedApp } from "@/core/channels/api";
import {
  channelProviderQueryKey,
  reconcileChannels,
  withDeadline,
} from "@/core/channels/hooks";
import type {
  ChannelProvidersResponse,
  ChannelProvider,
} from "@/core/channels/types";
import { useBranding } from "@/core/features/hooks";

import { openChatApp } from "../settings/settings-dialog-store";

import { CompanyRow } from "./company-row";
import { useAppText } from "./copy";
import { PackText } from "./guide-parts";
import { RemoveDialog } from "./remove-link";
import { useSlackWords } from "./slack-words";

/** One app of the company: its row, its switch and the way to its pages. */
export function CompanyApp({
  p,
  focusTitle,
  forget,
  removed,
}: {
  p: ChannelProvider;
  focusTitle?: () => void;
  /** The codes handed out for this app no longer work. */
  forget: () => void;
  removed: () => void;
}) {
  const client = useQueryClient();
  const { providerName } = useBranding();
  const { say } = useAppText();
  const name = p.display_name;
  const opener = useRef<HTMLButtonElement>(null);
  const [asking, setAsking] = useState(false);
  const on = !p.withdrawn && p.configured && p.switched_on !== false;
  const support =
    providerName ?? say("your service provider", "你的服务提供方");
  const closed =
    p.reason === "link-disabled"
      ? p.guide?.refusals["link-disabled"]
      : undefined;
  const words = useSlackWords();
  const app = p.shared_app;
  const theirs = p.configured && app?.in_use === "provider";
  // The provider's app has its own reasons, and no keys to check. A line that
  // was lost a moment ago is not told.
  const trouble =
    !theirs || p.running
      ? undefined
      : app.state === "ended"
        ? "ended"
        : app.removed
          ? "removed"
          : p.reason === "line-down"
            ? "down"
            : undefined;
  async function change(next: boolean) {
    let accepted = false;
    try {
      await withDeadline(
        (signal) => switchSharedApp(p.provider, next, signal),
        20_000,
      );
      accepted = true;
    } catch {
      /* A lost answer can follow a stored change, so the read below decides. */
    }
    const { directory } = await reconcileChannels(client);
    const row = directory?.providers.find((x) => x.provider === p.provider);
    if (directory)
      accepted =
        ((row?.configured && row.switched_on !== false) ?? false) === next;
    else if (accepted)
      client.setQueryData<ChannelProvidersResponse>(
        channelProviderQueryKey,
        (old) =>
          old && {
            ...old,
            providers: old.providers.map((x) =>
              x.provider === p.provider
                ? { ...x, switched_on: next, running: next }
                : x,
            ),
          },
      );
    if (accepted && !next) forget();
    return accepted;
  }
  return (
    <>
      <CompanyRow
        id={p.provider}
        name={name}
        picture={p.picture_url}
        count={p.connected_count ?? 0}
        configured={p.configured}
        withdrawn={p.withdrawn}
        // Of the app that is in use, or that the row leads to.
        unverified={
          theirs || (!p.configured && app?.state === "open")
            ? !app.tested && app.state !== "ended"
            : p.unverified
        }
        keyless={theirs}
        on={on}
        change={change}
        open={(button) => {
          opener.current = button;
          if (p.withdrawn) setAsking(true);
          else openChatApp(`company/${p.provider}/setup`);
        }}
        tell={
          on && p.running
            ? () => openChatApp(`company/${p.provider}/ready`)
            : undefined
        }
        warning={
          !on || p.running ? undefined : theirs ? (
            trouble &&
            words.row(trouble, p.connected_count ?? 0, app.state === "open")
          ) : closed ? (
            <span className="[&_strong]:font-bold">
              <PackText text={closed} />
            </span>
          ) : (
            say(
              `Not running. Check the keys. If they are right, ask ${support}.`,
              `未运行。请检查密钥。如果密钥正确，请咨询${support}。`,
            )
          )
        }
      />
      <RemoveDialog
        p={p}
        focusTitle={focusTitle}
        done={() => {
          forget();
          removed();
        }}
        open={asking}
        setOpen={setAsking}
        opener={opener}
      />
    </>
  );
}
