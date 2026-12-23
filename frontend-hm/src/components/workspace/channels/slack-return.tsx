"use client";
import { useQueryClient } from "@tanstack/react-query";
import { usePathname, useSearchParams } from "next/navigation";
import { useEffect, useRef } from "react";
import { toast } from "sonner";

import { useAuth } from "@/core/auth/AuthProvider";
import { useStartingApps } from "@/core/channels/hooks";
import { slackReturnQuery } from "@/core/channels/slack-app";
import { useI18n } from "@/core/i18n/hooks";

import { rebuildSettingsHistory } from "../settings/settings-dialog-store";

/** Takes somebody who comes back from Slack to the page they left. */
export function SlackReturn() {
  const { user } = useAuth();
  const marker = useSearchParams().get("channel_return");
  if (!user || marker !== "1") return null;
  return (
    <TakeBack
      key={user.id}
      account={user.id}
      admin={user.system_role === "admin"}
    />
  );
}

function TakeBack({ account, admin }: { account: string; admin: boolean }) {
  const client = useQueryClient();
  const { begin } = useStartingApps();
  const { t } = useI18n();
  const pathname = usePathname();
  const search = useSearchParams().toString();
  const taken = useRef(false);
  useEffect(() => {
    // React can replay effects; the address is gone by the second time.
    if (taken.current) return;
    taken.current = true;
    if (admin)
      // The page shows it. This component is gone before the answer comes.
      void client
        .fetchQuery(slackReturnQuery(client, account))
        .then(({ returned }) => {
          if (returned?.outcome === "added") begin("slack");
        })
        .catch(() => undefined);
    else toast(t.connections.refusals["not-administrator"]);
    const query = new URLSearchParams(search);
    query.delete("channel_return");
    // The router marks each entry as its own only once its effects have run,
    // after this one. Back to an entry without the mark loads the page anew.
    queueMicrotask(() =>
      rebuildSettingsHistory(`${pathname}?${query.toString()}`),
    );
  }, [account, admin, begin, client, pathname, search, t]);
  return null;
}
