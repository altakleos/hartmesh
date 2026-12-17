"use client";

import {
  ChevronRightIcon,
  FolderIcon,
  LockKeyholeIcon,
  SearchIcon,
  TriangleAlertIcon,
  UsersIcon,
} from "lucide-react";
import Link from "next/link";
import { useLayoutEffect, useMemo, useRef, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StatusBlock } from "@/components/ui/status-block";
import { usePersonNames } from "@/components/workspace/person-name";
import {
  boundedBrowserRows,
  browserHref,
  parentFolder,
  type BrowserRow,
} from "@/core/file-areas/browser";
import { useBrowserHistory } from "@/core/file-areas/browser-history";
import { displayFileDay, displayFileSize } from "@/core/file-areas/display";
import type { FileListOrder } from "@/core/file-areas/selection";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import { getFileExtension, getFileIcon } from "@/core/utils/files";
import { cn } from "@/lib/utils";

export { displayFileDay, displayFileSize } from "@/core/file-areas/display";

export type FilesPlace = "personal" | "shared" | "synths";
export type WorkspaceFileRow = BrowserRow & { published_by?: string | null };

export type FileKind =
  | "folder"
  | "text"
  | "pdf"
  | "picture"
  | "audio"
  | "video"
  | "word"
  | "excel"
  | "slides"
  | "csv"
  | "other";

export function fileKind(name: string): FileKind {
  const extension = getFileExtension(name).toLowerCase().replace(/^\./, "");
  if (extension === "pdf") return "pdf";
  if (extension === "csv") return "csv";
  if (
    ["txt", "md", "markdown", "log", "html", "htm", "xml"].includes(extension)
  )
    return "text";
  if (
    ["png", "jpg", "jpeg", "gif", "webp", "avif", "bmp", "svg"].includes(
      extension,
    )
  )
    return "picture";
  if (["mp3", "wav", "ogg", "m4a", "aac", "flac"].includes(extension))
    return "audio";
  if (["mp4", "webm", "mov", "ogv"].includes(extension)) return "video";
  if (["doc", "docx", "odt"].includes(extension)) return "word";
  if (["xls", "xlsx", "ods"].includes(extension)) return "excel";
  if (["ppt", "pptx", "odp"].includes(extension)) return "slides";
  return "other";
}

export function workspaceFileHref(
  area: Exclude<FilesPlace, "synths">,
  folder: string,
  file: string,
) {
  const url = browserHref(area, folder);
  return (
    url +
    (url.includes("?") ? "&" : "?") +
    new URLSearchParams({ file }).toString()
  );
}

export function FilesTabs({
  place,
  navigateFromList,
}: {
  place: FilesPlace;
  navigateFromList?: (href: string) => void;
}) {
  const { t, locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const tabs = [
    {
      place: "personal",
      name: copy.personal,
      href: "/workspace/files",
    },
    {
      place: "shared",
      name: copy.company,
      href: "/workspace/files?tab=shared",
    },
    {
      place: "synths",
      name: copy.synths,
      href: "/workspace/files?tab=synths",
    },
  ] as const;
  const active = tabs.findIndex((tab) => tab.place === place);
  useLayoutEffect(() => {
    if (history.state?.workspaceFilesTabFocus !== place) return;
    document.getElementById(`files-tab-${place}`)?.focus();
    const state = { ...history.state };
    delete state.workspaceFilesTabFocus;
    history.replaceState(state, "");
  }, [place]);
  return (
    <div
      role="tablist"
      aria-label={t.files.pageTitle}
      className="flex min-w-0 border-b px-2 sm:px-0"
    >
      {tabs.map((tab, index) => (
        <Link
          key={tab.place}
          id={`files-tab-${tab.place}`}
          role="tab"
          aria-selected={index === active}
          aria-controls="files-place"
          tabIndex={index === active ? 0 : -1}
          href={tab.href}
          scroll={false}
          className={cn(
            "control-target flex min-w-0 items-center justify-center border-b-[3px] border-transparent px-2 text-center text-sm leading-4 [overflow-wrap:anywhere] sm:px-3",
            index === active
              ? "border-primary font-semibold"
              : "text-muted-foreground",
          )}
          onKeyDown={(event) => {
            const next =
              event.key === "ArrowRight"
                ? (index + 1) % tabs.length
                : event.key === "ArrowLeft"
                  ? (index + tabs.length - 1) % tabs.length
                  : null;
            if (next === null) return;
            event.preventDefault();
            const target = tabs[next]!;
            if (navigateFromList) {
              navigateFromList(target.href);
              return;
            }
            history.pushState(
              { workspaceFilesTabFocus: target.place },
              "",
              target.href,
            );
          }}
        >
          {tab.name}
        </Link>
      ))}
    </div>
  );
}

function FolderPath({
  library,
  place,
  folder,
}: {
  place: Exclude<FilesPlace, "synths">;
  folder: string;
  library?: LibraryList;
}) {
  const { locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const parts = folder.split("/");
  const root =
    library?.title ?? (place === "personal" ? copy.personal : copy.company);
  return (
    <nav aria-label={copy.folderPath}>
      <ol className="flex flex-wrap items-center gap-x-2 text-sm">
        {[root, ...parts].map((part, index) => (
          <li key={index} className="flex min-w-0 items-center gap-1">
            {index > 0 && (
              <ChevronRightIcon
                aria-hidden
                className="text-muted-foreground size-3 shrink-0"
              />
            )}
            <Link
              href={browserHref(
                library ? "agent" : place,
                parts.slice(0, index).join("/"),
                { instance: library?.id },
              )}
              aria-current={index === parts.length ? "location" : undefined}
              scroll={false}
              className="control-target flex items-center px-0.5 wrap-anywhere underline aria-[current=location]:font-semibold aria-[current=location]:no-underline"
            >
              {part}
            </Link>
          </li>
        ))}
      </ol>
    </nav>
  );
}

type LibraryList = {
  add: ReactNode;
  id: string;
  title: string;
  empty: ReactNode;
  describe: (row: BrowserRow, day?: string) => ReactNode;
  folderActions: (row: BrowserRow) => ReactNode;
};
type FileListProps = {
  library?: LibraryList;
  place: Exclude<FilesPlace, "synths">;
  folder: string;
  folderIsPageHeading?: boolean;
  scope: string;
  files: readonly WorkspaceFileRow[];
  filePath: string | null;
  limit: number | null;
  loading: boolean;
  missing: boolean;
  failure?: string;
  denied?: boolean;
  notice?: ReactNode;
  searchMode?: boolean;
  setSearchMode?: (searching: boolean) => void;
  retry: () => void;
  openFile: (path: string, scroll: number, count: number) => void;
  relatedPending?: boolean;
  related?: (query: string) =>
    | {
        content: ReactNode;
        empty?: ReactNode;
        hasMatches?: boolean;
        hideTools?: boolean;
      }
    | undefined;
  publisher?: (path: string) => string | undefined;
  focusAfterRemove?: string;
  onRemovalFocus?: () => void;
};

export function WorkspaceFilesList({
  library,
  place,
  folder,
  folderIsPageHeading,
  scope,
  files,
  filePath,
  limit,
  loading,
  missing,
  failure,
  denied,
  notice,
  searchMode,
  setSearchMode,
  retry,
  openFile,
  related,
  relatedPending,
  publisher,
  focusAfterRemove,
  onRemovalFocus,
}: FileListProps) {
  const { t, locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const personal = place === "personal";
  const root = library?.title ?? (personal ? copy.personal : copy.company);
  const title = folder ? (folder.split("/").at(-1) ?? root) : root;
  const Heading = folderIsPageHeading ? "h1" : "h2";
  const ready = !loading && !failure && !notice && !missing;
  const { container, heading, view, save } = useBrowserHistory(
    library ? "agent:" + library.id : place,
    scope,
    folder,
    ready && !relatedPending,
    searchMode,
    "newest",
  );

  const input = useRef<HTMLInputElement>(null);
  const moreFocus = useRef<string | null>(null);
  const closedFile = useRef<string | null>(null);
  const beforeFileScroll = useRef<number | null>(null);
  const beforeFileCount = useRef<number | null>(null);
  const prefix = folder ? folder + "/" : "";
  const rows = useMemo(
    () =>
      boundedBrowserRows(
        files.filter((row) => row.path.startsWith(prefix)),
        {
          folder,
          query: view.query,
          order: view.order,
          locale,
          virtual: searchMode !== false,
        },
      ),
    [files, prefix, folder, view.query, view.order, locale, searchMode],
  );
  useLayoutEffect(() => {
    // Keep retry bound to the failed search until access returns.
    if (!denied) setSearchMode?.(Boolean(view.query.trim()));
  }, [denied, setSearchMode, view.query]);
  useLayoutEffect(() => {
    if (!moreFocus.current) return;
    const target = Array.from(
      container.current?.querySelectorAll<HTMLElement>("[data-file-control]") ??
        [],
    ).find((element) => element.dataset.fileControl === moreFocus.current);
    if (!target) return;
    moreFocus.current = null;
    target.focus();
  }, [container, view.count]);

  useLayoutEffect(() => {
    if (filePath) {
      closedFile.current = filePath;
      const scroll: unknown = history.state?.workspaceFileScroll;
      const count: unknown = history.state?.workspaceFileCount;
      if (typeof scroll === "number" && Number.isFinite(scroll) && scroll >= 0)
        beforeFileScroll.current = scroll;
      if (typeof count === "number" && Number.isInteger(count) && count >= 100)
        beforeFileCount.current = Math.min(count, rows.length);
      return;
    }
    if (!ready || (!closedFile.current && focusAfterRemove === undefined))
      return;
    const scroller = container.current;
    if (
      beforeFileCount.current !== null &&
      view.count < beforeFileCount.current
    ) {
      save({ count: beforeFileCount.current });
      return;
    }
    const path = focusAfterRemove ?? closedFile.current;
    const row = Array.from(
      scroller?.querySelectorAll<HTMLElement>("[data-file-control]") ?? [],
    ).find((element) => element.dataset.fileControl === path);
    const target = row ?? heading.current;
    if (scroller && beforeFileScroll.current !== null)
      scroller.scrollTop = beforeFileScroll.current;
    if (focusAfterRemove !== undefined) {
      // Let the removal question release its focus trap before returning to the list.
      const frame = requestAnimationFrame(() => {
        target?.focus({ preventScroll: true });
        onRemovalFocus?.();
      });
      beforeFileScroll.current = null;
      beforeFileCount.current = null;
      closedFile.current = null;
      return () => cancelAnimationFrame(frame);
    }
    target?.focus({ preventScroll: true });
    beforeFileScroll.current = null;
    beforeFileCount.current = null;
    closedFile.current = null;
  }, [
    container,
    filePath,
    focusAfterRemove,
    heading,
    onRemovalFocus,
    ready,
    rows.length,
    save,
    view.count,
  ]);

  const visibleRows = rows.slice(0, view.count);
  const names = usePersonNames(
    visibleRows.flatMap((row) =>
      row.published_by_id ? [row.published_by_id] : [],
    ),
    true,
  );
  const showTools = !denied && (!failure || (personal && !library));
  const companion = showTools ? related?.(view.query) : undefined;

  function changeQuery(query: string) {
    save({ query, count: 100 });
    setSearchMode?.(Boolean(query.trim()));
  }

  function showMore() {
    moreFocus.current = rows[view.count]?.path ?? null;
    save({ count: view.count + 100 });
  }

  const Audience = personal ? LockKeyholeIcon : UsersIcon;
  return (
    <div
      ref={container}
      data-file-list-scroll
      onScroll={(event) =>
        save({ scroll: event.currentTarget.scrollTop }, false)
      }
      className={cn(
        "min-h-0 flex-1 overflow-y-auto overscroll-contain pb-4",
        !library && "px-4 sm:px-6",
      )}
    >
      <Heading
        ref={heading}
        tabIndex={-1}
        className={cn(
          "wrap-anywhere outline-none focus-visible:outline-2",
          folder ? "pt-3 text-xl font-semibold" : "sr-only",
        )}
      >
        {title}
      </Heading>
      {folder && <FolderPath folder={folder} place={place} library={library} />}
      {!library && (
        <p className="text-muted-foreground flex items-center gap-2 pt-3 pb-2 text-sm">
          <Audience aria-hidden className="size-4 shrink-0" />
          {personal ? copy.personalAudience : copy.sharedAudience}
        </p>
      )}

      {notice ? (
        <div
          role="status"
          className="bg-warn-bg text-warn flex min-w-0 items-start gap-2 rounded-lg p-3"
        >
          <TriangleAlertIcon className="mt-0.5 size-5 shrink-0" aria-hidden />
          <div className="min-w-0 space-y-2 wrap-anywhere">
            {notice}
            <Button variant="outline" onClick={retry}>
              {copy.tryAgain}
            </Button>
          </div>
        </div>
      ) : missing ? (
        <section className="space-y-2 rounded-lg border p-4">
          <p className="font-semibold">{copy.folderGone}</p>
          <p>{copy.folderGoneHint}</p>
          <Button asChild>
            <Link href={browserHref(place, "")}>
              {personal ? t.files.openMyFiles : root}
            </Link>
          </Button>
        </section>
      ) : (
        <>
          {showTools && !companion?.hideTools && (
            <div
              className={cn(
                "flex min-w-0 items-center gap-2 pb-2",
                library && "pt-2",
              )}
            >
              {library?.add}
              <div className="relative min-w-0 flex-1">
                <SearchIcon
                  className={cn(
                    "text-muted-foreground pointer-events-none absolute top-1/2 left-3 z-10 size-4 -translate-y-1/2",
                    library && "max-[360px]:hidden",
                  )}
                  aria-hidden
                />
                <Input
                  ref={input}
                  type="search"
                  className={cn(
                    "control-target min-w-0 pl-9 text-base",
                    library && "max-[360px]:px-1",
                  )}
                  aria-label={copy.searchPlace(title)}
                  placeholder={copy.search}
                  value={view.query}
                  onChange={(event) => changeQuery(event.currentTarget.value)}
                />
              </div>
              <select
                data-theme-part="field"
                aria-label={copy.order}
                className="control-target bg-background border-control rounded-lg border px-2 text-base"
                value={view.order}
                onChange={(event) =>
                  save({
                    order: event.currentTarget.value as FileListOrder,
                    count: 100,
                  })
                }
              >
                <option value="newest">{copy.newest}</option>
                <option value="name">{copy.name}</option>
                {personal && <option value="largest">{copy.largest}</option>}
              </select>
            </div>
          )}
          {companion?.content}
          {failure ? (
            <StatusBlock
              kind="failed"
              role="alert"
              title={failure}
              action={
                <Button variant="outline" onClick={retry}>
                  {copy.tryAgain}
                </Button>
              }
            />
          ) : loading ? (
            <FileRowsLoading />
          ) : (
            <>
              {limit !== null && (
                <p className="text-muted-foreground py-2 text-sm">
                  {copy.limit(new Intl.NumberFormat(locale).format(limit))}
                </p>
              )}
              {view.query.trim() && (
                <p className="sr-only" role="status">
                  {copy.matches(
                    rows.filter((row) => row.kind !== "directory").length,
                  )}
                </p>
              )}
              {rows.length === 0 ? (
                companion?.hasMatches ? null : (
                  (companion?.empty ?? (
                    <div className="space-y-2 rounded-lg border p-4">
                      {view.query.trim() ? (
                        <>
                          <p>{copy.noMatch(view.query.trim())}</p>
                          <Button
                            variant="outline"
                            onClick={() => {
                              changeQuery("");
                              input.current?.focus({ preventScroll: true });
                            }}
                          >
                            {copy.clearSearch}
                          </Button>
                        </>
                      ) : library && !folder ? (
                        library.empty
                      ) : (
                        <>
                          <p className="font-semibold">
                            {personal ? copy.personalEmpty : copy.sharedEmpty}
                          </p>
                          <p>
                            {personal
                              ? copy.personalEmptyHint
                              : copy.sharedEmptyHint}
                          </p>
                          {personal && !folder && (
                            <Button asChild>
                              <Link href="/workspace/chats/new">
                                {t.sidebar.newChat}
                              </Link>
                            </Button>
                          )}
                        </>
                      )}
                    </div>
                  ))
                )
              ) : (
                <ul aria-label={title} className="divide-y border-t border-b">
                  {visibleRows.map((row) => {
                    const folderRow = row.kind === "directory";
                    const rowFolder = parentFolder(row.path);
                    const href = library
                      ? browserHref("agent", folderRow ? row.path : folder, {
                          instance: library.id,
                        }) +
                        (folderRow
                          ? ""
                          : "&file=" + encodeURIComponent(row.path))
                      : folderRow
                        ? browserHref(place, row.path)
                        : workspaceFileHref(place, rowFolder, row.path);
                    const selected = !folderRow && filePath === row.path;
                    const kind =
                      copy.kinds[folderRow ? "folder" : fileKind(row.name)];
                    const publisherName = row.published_by_id
                      ? (names.get(row.published_by_id) ?? "…")
                      : publisher?.(row.path);
                    const attribution = publisherName
                      ? copy.sharedBy(publisherName)
                      : undefined;
                    const date = row.published_at
                      ? new Date(row.published_at)
                      : new Date(row.modified * 1000);
                    const day = Number.isFinite(date.getTime())
                      ? displayFileDay(date, locale, copy)
                      : undefined;
                    const facts = folderRow
                      ? kind
                      : [
                          view.order === "largest"
                            ? displayFileSize(row.size, locale, copy.smallSize)
                            : undefined,
                          kind,
                          attribution,
                          day,
                        ]
                          .filter(Boolean)
                          .join(" · ");
                    const content = (
                      <>
                        <span
                          data-theme-part="tile"
                          aria-hidden
                          className="bg-accent text-primary flex size-9 shrink-0 items-center justify-center rounded-lg"
                        >
                          {folderRow ? (
                            <FolderIcon className="size-4" />
                          ) : (
                            getFileIcon(row.name, "size-4")
                          )}
                        </span>
                        <span className="min-w-0 grow">
                          <span className="block font-semibold wrap-anywhere">
                            {row.name}
                          </span>
                          {view.query.trim() && rowFolder && (
                            <span className="text-muted-foreground block text-sm wrap-anywhere">
                              {copy.inFolder(rowFolder.split("/").join(" › "))}
                            </span>
                          )}
                          <span className="text-muted-foreground block text-sm wrap-anywhere">
                            {library && !folderRow ? (
                              <>
                                {kind} · {library.describe(row, day)}
                              </>
                            ) : (
                              facts
                            )}
                          </span>
                          {personal && !folderRow && row.shared && (
                            <span className="text-foreground flex min-w-0 items-start gap-1.5 text-sm wrap-anywhere">
                              <UsersIcon
                                aria-hidden
                                className="mt-0.5 size-4 shrink-0"
                              />
                              <span>
                                {row.shared.current
                                  ? copy.sharedRow
                                  : copy.earlierSharedRow}
                              </span>
                            </span>
                          )}
                        </span>
                        {folderRow && (
                          <ChevronRightIcon
                            className="text-muted-foreground size-4 shrink-0"
                            aria-hidden
                          />
                        )}
                      </>
                    );
                    const style = cn(
                      "control-target flex min-w-0 items-center gap-3 px-2 py-2.5",
                      library && "py-2",
                      selected && "bg-accent border-primary border-l-2",
                    );
                    return (
                      <li
                        key={row.path}
                        className={
                          library ? "flex items-center [&>a]:grow" : undefined
                        }
                      >
                        {row.accessible === false ||
                        (!folderRow && row.kind !== "file") ? (
                          <div className={style} aria-disabled>
                            {content}
                          </div>
                        ) : (
                          <Link
                            href={href}
                            aria-label={library ? row.name : undefined}
                            scroll={false}
                            data-file-control={row.path}
                            data-folder={folderRow || undefined}
                            className={cn(
                              style,
                              "hover:bg-muted focus-visible:outline-2",
                            )}
                            aria-current={selected ? "true" : undefined}
                            onFocus={() => save({ control: row.path }, false)}
                            onClick={(event) => {
                              if (
                                folderRow ||
                                event.metaKey ||
                                event.ctrlKey ||
                                event.altKey ||
                                event.shiftKey ||
                                event.button !== 0
                              )
                                return;
                              event.preventDefault();
                              const scroll = container.current?.scrollTop ?? 0;
                              beforeFileScroll.current = scroll;
                              save({ control: row.path, scroll }, false);
                              openFile(row.path, scroll, view.count);
                            }}
                          >
                            {content}
                          </Link>
                        )}
                        {folderRow &&
                          row.accessible !== false &&
                          library?.folderActions(row)}
                      </li>
                    );
                  })}
                </ul>
              )}
              {rows.length > view.count && (
                <div className="flex flex-wrap items-center gap-2 pt-3">
                  <Button variant="outline" onClick={showMore}>
                    {copy.showMore}
                  </Button>
                  <p className="text-muted-foreground text-sm">
                    {copy.countShown(view.count, rows.length)}
                  </p>
                </div>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}

export function FileRowsLoading() {
  const { t } = useI18n();
  return (
    <div
      role="status"
      aria-label={t.common.loading}
      className="divide-y border-t"
    >
      {Array.from({ length: 6 }, (_, index) => (
        <div
          key={index}
          className="flex min-h-15 items-center gap-3 py-2"
          aria-hidden
        >
          <span className="bg-muted size-9 rounded-lg" />
          <span className="bg-muted h-4 w-3/5 rounded-sm" />
        </div>
      ))}
    </div>
  );
}
