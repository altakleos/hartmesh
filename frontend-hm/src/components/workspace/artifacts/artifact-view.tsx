"use client";

import {
  CheckIcon,
  CircleAlertIcon,
  InfoIcon,
  LoaderIcon,
  TriangleAlertIcon,
} from "lucide-react";
import { useEffect, useState, type Ref } from "react";

import {
  type ArtifactViewBlock,
  type ArtifactViewDocument,
  resolveViewReference,
} from "@/core/artifact-views/contract";
import { ArtifactImageSession } from "@/core/artifact-views/images";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

import { ReplyTable } from "../messages/reply-table";

import { ArtifactFileControls } from "./artifact-file-controls";

type ArtifactViewProps = {
  view: ArtifactViewDocument;
  filepath: string;
  threadId: string;
  contentHash?: string;
  artifacts: readonly string[];
  presentedKnown: boolean;
  runSettled: boolean;
  isMock?: boolean;
  viewerId?: string;
  showFileControls?: boolean;
  readingRef?: Ref<HTMLElement>;
  beforeContents?: React.ReactNode;
};

export function ArtifactView(props: ArtifactViewProps) {
  const identity = JSON.stringify([
    props.viewerId ?? "",
    props.threadId,
    props.filepath,
    props.contentHash ?? "",
    Boolean(props.isMock),
  ]);
  return <ArtifactViewSession key={identity} {...props} />;
}

function ArtifactViewSession({
  view,
  filepath,
  threadId,
  contentHash = "",
  artifacts,
  presentedKnown,
  runSettled,
  isMock,
  viewerId = "",
  showFileControls = true,
  readingRef,
  beforeContents,
}: ArtifactViewProps) {
  const [session, setSession] = useState<ArtifactImageSession | null>(null);
  // Effect-owned sessions survive StrictMode's effect replay correctly.
  useEffect(() => {
    const current = new ArtifactImageSession();
    setSession(current);
    return () => current.dispose();
  }, [filepath, threadId, contentHash, viewerId, isMock]);

  return (
    <article
      ref={readingRef}
      className="text-foreground @container size-full min-w-0 overflow-y-auto p-4 pb-[calc(1rem+var(--view-scroll-tail,0px))]"
      data-testid="artifact-view"
    >
      {beforeContents}
      <header
        className="mb-5 min-w-0 border-b-2 pb-3"
        style={{ borderBottomColor: view.accent }}
      >
        <h2
          tabIndex={-1}
          data-view-section="top"
          className="text-xl font-semibold wrap-anywhere whitespace-pre-wrap"
        >
          {view.title}
        </h2>
        {view.subtitle && (
          <p className="text-muted-foreground mt-1 text-sm break-words whitespace-pre-wrap">
            {view.subtitle}
          </p>
        )}
      </header>
      <div className="space-y-5">
        {groupViewBlocks(view.blocks).map(({ block, notices, index }) =>
          notices ? (
            <ViewNotices
              key={index}
              notices={notices}
              section={index}
              withheld={view.outcome === "withheld"}
            />
          ) : (
            <ViewBlock
              key={index}
              block={block}
              section={index}
              session={session}
              filepath={filepath}
              threadId={threadId}
              contentHash={contentHash}
              isMock={isMock}
            />
          ),
        )}
      </div>
      {showFileControls && (
        <ArtifactFileControls
          view={view}
          filepath={filepath}
          threadId={threadId}
          contentHash={contentHash}
          viewerId={viewerId}
          artifacts={artifacts}
          presentedKnown={presentedKnown}
          runSettled={runSettled}
          isMock={isMock}
        />
      )}
    </article>
  );
}

type Notice = Extract<ArtifactViewBlock, { type: "notice" }>;

function groupViewBlocks(blocks: ArtifactViewDocument["blocks"]) {
  const groups: {
    block: ArtifactViewBlock;
    index: number;
    notices?: Notice[];
  }[] = [];
  for (const [index, block] of blocks.entries()) {
    const previous = groups.at(-1);
    if (
      block.type === "notice" &&
      !block.heading &&
      previous?.block.heading &&
      previous.notices
    ) {
      previous.notices.push(block);
    } else {
      groups.push({
        block,
        index,
        ...(block.type === "notice" ? { notices: [block] } : {}),
      });
    }
  }
  return groups;
}

const noticeIcons = {
  neutral: { Icon: InfoIcon, className: "text-muted-foreground" },
  positive: { Icon: CheckIcon, className: "text-ok" },
  warning: { Icon: TriangleAlertIcon, className: "text-warn" },
  negative: { Icon: CircleAlertIcon, className: "text-bad" },
};

function ViewHeading({
  section,
  children,
}: {
  section: number;
  children: string;
}) {
  return (
    <h3
      tabIndex={-1}
      data-view-section={section}
      className="mb-2 font-semibold wrap-anywhere whitespace-pre-wrap"
    >
      {children}
    </h3>
  );
}

function ViewNotices({
  notices,
  section,
  withheld,
}: {
  notices: Notice[];
  section: number;
  withheld: boolean;
}) {
  const { t } = useI18n();
  const first = notices[0]!;
  const common = notices.every(
    ({ attribution }) => attribution === first.attribution,
  )
    ? first.attribution
    : undefined;
  return (
    <aside
      role="note"
      className={cn(
        "border-border rounded-lg border p-3 text-sm",
        withheld &&
          notices.some(({ tone }) => tone === "negative") &&
          "bg-bad-bg border-transparent",
      )}
    >
      {first.heading && (
        <ViewHeading section={section}>{first.heading}</ViewHeading>
      )}
      <div className="space-y-2">
        {notices.map((notice, index) => {
          const { Icon, className } = noticeIcons[notice.tone];
          return (
            <div key={index} className="flex min-w-0 items-start gap-2">
              {(index > 0 || !first.heading) && (
                <Icon
                  className={cn("mt-0.5 size-4 shrink-0", className)}
                  aria-hidden="true"
                />
              )}
              <div className="min-w-0 wrap-anywhere whitespace-pre-wrap">
                <p>
                  <span className="sr-only">
                    {t.artifactViews.noticeTone[notice.tone]}{" "}
                  </span>
                  {notice.text}
                </p>
                {!common && notice.attribution && (
                  <p className="text-muted-foreground mt-1 text-xs">
                    {notice.attribution}
                  </p>
                )}
              </div>
            </div>
          );
        })}
      </div>
      {common && (
        <p className="text-muted-foreground mt-2 text-xs wrap-anywhere">
          {common}
        </p>
      )}
    </aside>
  );
}

function ViewBlock({
  block,
  section,
  session,
  filepath,
  threadId,
  contentHash,
  isMock,
}: {
  block: ArtifactViewBlock;
  section: number;
  session: ArtifactImageSession | null;
  filepath: string;
  threadId: string;
  contentHash: string;
  isMock?: boolean;
}) {
  const { t } = useI18n();
  const heading = block.heading && (
    <ViewHeading section={section}>{block.heading}</ViewHeading>
  );
  switch (block.type) {
    case "facts":
      return (
        <section>
          {heading}
          <dl className="border-border grid overflow-hidden rounded-lg border @min-[600px]:grid-cols-[repeat(auto-fit,minmax(10rem,1fr))] @min-[600px]:gap-3 @min-[600px]:border-0">
            {block.items.map((item, index) => (
              <div
                key={index}
                className="border-border grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,1fr)] items-baseline gap-x-2 border-b px-3 py-2 last:border-b-0 @min-[600px]:block @min-[600px]:rounded-lg @min-[600px]:border @min-[600px]:p-3 @min-[600px]:last:border-b"
              >
                <dt className="text-muted-foreground text-sm wrap-anywhere">
                  {item.label}
                </dt>
                <dd className="min-w-0 text-right @min-[600px]:mt-1 @min-[600px]:text-left">
                  <div className="font-semibold wrap-anywhere tabular-nums @min-[600px]:text-2xl">
                    {item.value}
                  </div>
                  {item.detail && (
                    <p className="text-muted-foreground mt-0.5 text-xs wrap-anywhere whitespace-pre-wrap @min-[600px]:text-sm">
                      {item.detail}
                    </p>
                  )}
                </dd>
              </div>
            ))}
          </dl>
        </section>
      );
    case "text":
      return (
        <section>
          {heading}
          <div className="space-y-2">
            {block.paragraphs.map((paragraph, index) => (
              <p
                key={index}
                className="text-sm break-words whitespace-pre-wrap"
              >
                {paragraph}
              </p>
            ))}
          </div>
        </section>
      );
    case "list": {
      const Tag = block.ordered ? "ol" : "ul";
      return (
        <section>
          {heading}
          <Tag
            className={cn(
              "space-y-1 pl-6 text-sm",
              block.ordered ? "list-decimal" : "list-disc",
            )}
          >
            {block.items.map((item, index) => (
              <li key={index} className="break-words whitespace-pre-wrap">
                {item}
              </li>
            ))}
          </Tag>
        </section>
      );
    }
    case "table":
      return (
        <section>
          {heading}
          <ReplyTable
            focusable
            className="[&_tfoot_td]:border-t-2 [&_tfoot_td]:font-semibold [&_thead_th]:font-medium [&_tr>*:first-child]:max-w-[9.375rem] [&_tr>*:first-child]:min-w-[7rem]"
          >
            <caption className="sr-only">
              {block.heading ?? t.artifactViews.table}
            </caption>
            <thead className="bg-muted/50">
              <tr>
                {block.columns.map((column, index) => (
                  <th
                    key={index}
                    scope="col"
                    className={cn(
                      "min-w-[7rem] px-3 py-2 align-top font-medium break-words",
                      column.align === "end" ? "text-right" : "text-left",
                    )}
                  >
                    {column.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.map((row, rowIndex) => (
                <tr key={rowIndex} className="border-border border-t">
                  {row.map((cell, columnIndex) => (
                    <td
                      key={columnIndex}
                      className={cn(
                        "max-w-[20rem] px-3 py-2 align-top break-words whitespace-pre-wrap",
                        block.columns[columnIndex]?.align === "end"
                          ? "text-right tabular-nums"
                          : "text-left",
                      )}
                    >
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
            {block.footer && (
              <tfoot>
                <tr>
                  {block.footer.map((cell, index) => (
                    <td
                      key={index}
                      className={cn(
                        "px-3 py-2 break-words whitespace-pre-wrap",
                        block.columns[index]?.align === "end"
                          ? "text-right tabular-nums"
                          : "text-left",
                      )}
                    >
                      {cell}
                    </td>
                  ))}
                </tr>
              </tfoot>
            )}
          </ReplyTable>
        </section>
      );
    case "image":
      return (
        <section>
          {heading}
          <ViewImage
            block={block}
            session={session}
            filepath={filepath}
            threadId={threadId}
            contentHash={contentHash}
            isMock={isMock}
          />
        </section>
      );
    case "notice":
      return null;
  }
}

function ViewImage({
  block,
  session,
  filepath,
  threadId,
  contentHash,
  isMock,
}: {
  block: Extract<ArtifactViewBlock, { type: "image" }>;
  session: ArtifactImageSession | null;
  filepath: string;
  threadId: string;
  contentHash: string;
  isMock?: boolean;
}) {
  const { t } = useI18n();
  const [url, setURL] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const resource = resolveViewReference(filepath, block.path);
  useEffect(() => {
    setURL(null);
    setFailed(false);
    if (!session || !resource) return;
    const controller = new AbortController();
    let active = true;
    let loaded: string | undefined;
    void session
      .load({
        filepath: resource,
        threadId,
        revision: contentHash,
        isMock,
        signal: controller.signal,
      })
      .then((next) => {
        if (!active) {
          session.releaseURL(next);
          return;
        }
        loaded = next;
        setURL(next);
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    return () => {
      active = false;
      controller.abort();
      if (loaded) session.releaseURL(loaded);
    };
  }, [session, resource, threadId, contentHash, isMock]);
  return (
    <figure className="min-w-0">
      {failed || !resource ? (
        <p
          className="bg-muted/40 text-muted-foreground rounded-md p-4 text-sm"
          role="status"
        >
          {t.artifactViews.imageUnavailable}
        </p>
      ) : url ? (
        // An authenticated, bounded and decoded raster Blob cannot use Next's remote optimizer.
        <img
          src={url}
          alt={block.alt}
          className="h-auto max-w-[min(100%,440px)] rounded-md"
          onError={() => {
            session?.releaseURL(url);
            setURL(null);
            setFailed(true);
          }}
        />
      ) : (
        <div
          className="bg-muted/30 flex min-h-16 items-center justify-center rounded-md"
          role="status"
          aria-label={block.alt}
        >
          <LoaderIcon
            className="text-muted-foreground size-5 animate-spin"
            aria-hidden
          />
        </div>
      )}
      {block.caption && (
        <figcaption className="text-muted-foreground mt-2 text-sm break-words whitespace-pre-wrap">
          {block.caption}
        </figcaption>
      )}
    </figure>
  );
}
