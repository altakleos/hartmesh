"use client";
import { BanIcon } from "lucide-react";
import {
  createContext,
  useContext,
  useId,
  useMemo,
  type ReactNode,
} from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { useConnectionCopy, useConnections } from "@/core/connections/hooks";
import {
  blockNotices,
  lastSentence,
  leftOutByAnswer,
  type ServiceNotice,
} from "@/core/connections/service-notices";
import type { ServiceView } from "@/core/connections/types";
import { cn } from "@/lib/utils";

import { ServiceTile } from "./parts";

/**
 * Whether the viewer reads an administrator's last sentence: `null` until an
 * administrator's role is confirmed by the connections view, so the
 * administrator's sentence is never put in the page for anyone else.
 */
function useViewerIsAdmin(): boolean | null {
  const { user } = useAuth();
  const admin = user?.system_role === "admin";
  const q = useConnections();
  if (!user) return null;
  if (!admin) return false;
  return q.data && !q.isError ? q.data.administrator : null;
}

/** The block cards of a group of tool messages, beside its reconnect cards. */
export function ServiceBlockCards({
  messages,
}: {
  messages: readonly unknown[];
}) {
  const notices = useMemo(() => blockNotices(messages), [messages]);
  return notices.length ? (
    <>
      {notices.map((notice) => (
        <BlockCard key={notice.service_id} notice={notice} />
      ))}
    </>
  ) : null;
}

function BlockCard({ notice }: { notice: ServiceNotice }) {
  const titleId = useId();
  const { copy, fmt, language } = useConnectionCopy();
  const admin = useViewerIsAdmin();
  const row = useConnections().data?.services.find(
    (s) => s.service_id === notice.service_id,
  );
  const values = { vendor: notice.vendor };
  const last = lastSentence(
    notice,
    admin,
    language,
    copy.answers.blockedAskAdmin,
  );
  return (
    <aside
      data-theme-part="card"
      data-service-notice="blocked"
      aria-labelledby={titleId}
      className="my-2 space-y-2 rounded-lg border p-3 text-sm wrap-anywhere"
    >
      <h4 id={titleId} className="flex items-center gap-3 font-medium">
        {row ? (
          <ServiceTile
            name={row.name}
            picture={row.picture}
            glyph={row.glyph}
          />
        ) : (
          <BanIcon className="size-4 shrink-0" aria-hidden="true" />
        )}
        <span className="min-w-0">
          {fmt(copy.answers.blockedTitle, values)}
        </span>
      </h4>
      <p>{fmt(copy.answers.blockedBody, values)}</p>
      {last && <p>{last}</p>}
    </aside>
  );
}

const ListNotices = createContext<ReadonlyMap<string, ServiceNotice[]> | null>(
  null,
);

/**
 * The left-out notices of the messages a message list shows, by answer. A list
 * may show another thread than the page's own (the side panel), so the
 * notices read the list's messages, never the page thread. The value stays
 * the same while the messages carry no notice, so a list's updates do not
 * re-render its answers.
 */
export function ServiceNoticeMessages({
  messages,
  children,
}: {
  messages: readonly unknown[];
  children: ReactNode;
}) {
  const byAnswer = useMemo(() => leftOutByAnswer(messages), [messages]);
  return (
    <ListNotices.Provider value={byAnswer}>{children}</ListNotices.Provider>
  );
}

/**
 * Beneath a turn's answer, the items company services reported holding back.
 * Only inside a message list: a shared copy renders none.
 */
export function ServiceLeftOutNotice({ answerId }: { answerId?: string }) {
  const notices = useContext(ListNotices)?.get(answerId ?? "");
  return notices?.length ? <LeftOut notices={notices} /> : null;
}

function LeftOut({ notices }: { notices: ServiceNotice[] }) {
  const { copy, language } = useConnectionCopy();
  const admin = useViewerIsAdmin();
  // A turn that asked twice may hear the same line twice; it is said once.
  const lines = new Set(
    notices.flatMap((notice) => notice.lines.map((line) => line[language])),
  );
  const last = new Set(
    notices
      .map((notice) =>
        lastSentence(notice, admin, language, copy.answers.leftOutAskAdmin),
      )
      .filter((sentence): sentence is string => !!sentence),
  );
  // Each sentence is a paragraph: the reasons first, the request to ask last.
  return (
    <div
      data-service-notice="left_out"
      className="text-muted-foreground my-2 space-y-0.5 text-sm [overflow-wrap:anywhere]"
    >
      {[...lines, ...last].map((sentence) => (
        <p key={sentence}>{sentence}</p>
      ))}
    </div>
  );
}

/**
 * A sentence pointing at the vendor page that lists a person's standing
 * approvals, the page's address shown as a link. Nothing where the pack names
 * no address.
 */
export function ApprovalsSentence({
  row,
  sentence,
}: {
  row: ServiceView;
  sentence: "approvalsWindow" | "approvalsDisconnect";
}) {
  const { copy, fmt } = useConnectionCopy(row.name);
  const address = row.approvals_address;
  if (!address) return null;
  const vendor = row.shared?.vendor ?? row.name;
  const [before, after = ""] = fmt(copy.answers[sentence], { vendor }).split(
    "{address}",
  );
  return (
    <p
      className={cn(
        "[overflow-wrap:anywhere]",
        sentence === "approvalsWindow" && "text-muted-foreground text-sm",
      )}
    >
      {before}
      <a
        href={`https://${address}`}
        target="_blank"
        rel="noopener noreferrer"
        referrerPolicy="no-referrer"
        aria-label={fmt(copy.setup.linkNewTab, { address })}
        className="text-primary underline underline-offset-2"
      >
        {address}
      </a>
      {after}
    </p>
  );
}
