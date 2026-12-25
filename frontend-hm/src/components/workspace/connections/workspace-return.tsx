"use client";
import { useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef } from "react";
import { toast } from "sonner";

import { tellCard } from "@/core/agent-instances/needed-services";
import { useAuth } from "@/core/auth/AuthProvider";
import { loadConnections } from "@/core/connections/api";
import {
  connectionKey,
  refusal,
  useConnectionCopy,
} from "@/core/connections/hooks";
import {
  choiceName,
  signInReturnPath,
  vendorOf,
} from "@/core/connections/presentation";
import type { Connections } from "@/core/connections/types";

import { useJobServicesCopy } from "../instances/use-job-services-copy";
import {
  getSettingsDialogSnapshot,
  rebuildSettingsHistory,
} from "../settings/settings-dialog-store";

export type ConnectionNotice = {
  text: string;
  service?: string;
  connected?: boolean;
  /** Told in the list of the company's connections. */
  company?: boolean;
};

/** With the provider's app: the row is there as before, and gets the focus. */
const LEFT_AS_IT_WAS = new Set([
  "private-account",
  "sign-in-stopped",
  "sign-in-unreachable",
]);

export const returnNoticeKey = (id: string, role: string) => [
  "connection-return-notice",
  id,
  role,
];
export function WorkspaceConnectionReturn() {
  const search = useSearchParams();
  const { user } = useAuth();
  const marker = search.get("connection_return");
  if (!user || (marker !== "invalid" && marker !== "1")) return null;
  return (
    <ConsumeReturn
      key={JSON.stringify([user.id, user.system_role, marker])}
      id={user.id}
      role={user.system_role}
      marker={marker}
    />
  );
}
function ConsumeReturn({
  id,
  role,
  marker,
}: {
  id: string;
  role: string;
  marker: string;
}) {
  const client = useQueryClient();
  const pathname = usePathname(),
    search = useSearchParams().toString(),
    router = useRouter();
  const { copy, fmt, language, t } = useConnectionCopy();
  const card = useJobServicesCopy().back;
  const pending = useRef<Promise<Connections> | null>(null);
  const handled = useRef(false);
  useEffect(() => {
    let active = true;
    // React can replay effects or re-render while this single-use read is pending.
    // A replay attaches to the original read. Only the current identity can display it.
    async function consume() {
      let notice = "",
        success = false;
      let service: string | undefined;
      let company = false;
      // The synth whose card began the sign-in, and still shows the service.
      let synth: string | undefined;
      let fromCard = false;
      let returnedService = "";
      if (marker === "invalid") notice = refusal(copy, "state-invalid", false);
      else {
        pending.current ??= loadConnections(undefined, true);
        try {
          const data = await pending.current;
          if (!active || handled.current) return;
          const returned = data.returned;
          if (returned) {
            const row = data.services.find(
              (s) => s.service_id === returned.service_id,
            );
            const c = row?.[returned.scope];
            const account = c && "account_label" in c ? c.account_label : null;
            const name = row?.name ?? returned.service_id;
            // Somebody signed in again, and what was there goes on.
            const works = c?.state === "connected";
            const refused = returned.outcome === "private-account";
            const args = {
              service: name,
              name,
              product: t.pages.appName,
              vendor: row ? vendorOf(row) : name,
              account: refused
                ? (returned.account ?? copy.signIn.account)
                : (account ?? ""),
              detail: returned.detail ?? "",
            };
            const admin = role === "admin" && data.administrator;
            success =
              returned.outcome === "connected" ||
              returned.outcome === "reconnected";
            company = admin && returned.scope === "company";
            if (
              company ||
              (returned.scope === "personal" &&
                (success || works || LEFT_AS_IT_WAS.has(returned.outcome)))
            )
              service = returned.service_id;
            // Whether the account was switched on is said only once it is connected.
            const decided = typeof returned.switched_on === "boolean";
            fromCard = decided || (!success && returned.synth !== undefined);
            if (fromCard) synth = returned.synth?.id;
            returnedService = returned.service_id;
            // Also where the account was there before: it was the synth's turn now.
            if (fromCard && success) {
              const on = returned.switched_on && returned.synth;
              notice = fmt(
                on
                  ? account
                    ? card.on
                    : card.onNameless
                  : account
                    ? card.notOn
                    : card.notOnNameless,
                { ...args, name: on ? on.name : name },
              );
            } else if (fromCard && returned.outcome === "declined" && !works)
              notice = fmt(card.nothing, args);
            else if (success) {
              notice = fmt(
                returned.outcome === "reconnected"
                  ? copy.return.reconnected
                  : account
                    ? copy.return.connectedAs
                    : copy.return.connected,
                args,
              );
              const set =
                company &&
                returned.outcome === "connected" &&
                choiceName(row?.choices, row?.company?.choice, language, args);
              if (set)
                notice +=
                  (language === "zh" ? "" : " ") +
                  fmt(copy.company.choice.set, { choice: set });
            } else if (works && returned.outcome === "declined")
              notice = fmt(copy.return.still, args);
            else {
              const words = works
                ? {
                    ...copy,
                    refusals: { ...copy.refusals, ...copy.againRefusals },
                  }
                : copy;
              const begins = works
                ? copy.return.still
                : // The refusal of a private account begins with this itself.
                  refused
                  ? ""
                  : copy.return.failed;
              notice = [
                begins,
                refusal(words, returned.outcome, admin, { cause: data.reason }),
              ]
                .filter(Boolean)
                .map((sentence) => fmt(sentence, args))
                .join(" ");
              if (admin && returned.detail)
                notice += " " + fmt(copy.return.serviceSaid, args);
            }
          }
          client.setQueryData(connectionKey(id, role), {
            ...data,
            returned: null,
          });
          void client.invalidateQueries({ queryKey: ["features", id, role] });
        } catch {
          if (!active) return;
        }
      }
      if (!active || handled.current) return;
      handled.current = true;
      const settings = new URLSearchParams(search).get("settings");
      const dialog = getSettingsDialogSnapshot();
      const address = signInReturnPath(pathname, search, false);
      if (notice) {
        if (
          settings === "connections" ||
          settings === "tools" ||
          (dialog.open && dialog.section === "connections")
        ) {
          client.setQueryData<ConnectionNotice>(returnNoticeKey(id, role), {
            text: notice,
            service,
            connected: success || undefined,
            company,
          });
          if (company) {
            rebuildSettingsHistory(address);
            return;
          }
        } else if (synth)
          tellCard(
            client,
            id,
            synth,
            { service: returnedService, text: notice, connected: success },
            () => toast(notice),
          );
        else
          toast(
            notice +
              (success &&
              !fromCard &&
              /\/(?:chats|conversations)\/(?!new(?:\/|$))[^/]+/.test(pathname)
                ? " " + copy.return.askAgain
                : ""),
          );
      }
      router.replace(address, { scroll: false });
    }
    void consume();
    return () => {
      active = false;
    };
  }, [
    id,
    role,
    marker,
    pathname,
    search,
    router,
    client,
    fmt,
    copy,
    card,
    language,
    t,
  ]);
  return null;
}
