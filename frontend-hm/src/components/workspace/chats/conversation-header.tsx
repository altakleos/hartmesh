"use client";

import {
  CalendarClock,
  Download,
  Ellipsis,
  FileJson,
  FileText,
  Files,
  FolderOpen,
  Layers3,
  ListChecks,
  MessageSquareText,
  Monitor,
  Pencil,
  Pin,
  PinOff,
  Share2,
  Trash2,
  Users,
  UserRound,
} from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  closeWorkspaceDialogThen,
  takeWorkspaceDialogDepth,
} from "@/components/ui/dialog-history";
import { useSidebar } from "@/components/ui/sidebar";
import { useArtifacts } from "@/components/workspace/artifacts/context";
import { useMaybeBrowserView } from "@/components/workspace/browser-view/context";
import { useConversationExtensionActions } from "@/components/workspace/conversation-extension-actions";
import { useConversationExport } from "@/components/workspace/export-trigger";
import { ShareDialog } from "@/components/workspace/instances/share-dialog";
import { useThread } from "@/components/workspace/messages/context";
import {
  ConversationShareDialog,
  useConversationSharing,
} from "@/components/workspace/shared-conversations/share-trigger";
import { useMaybeSidecar } from "@/components/workspace/sidecar/context";
import { useSidecarAction } from "@/components/workspace/sidecar/sidecar-trigger";
import {
  ThreadBackgroundTasks,
  useConversationBackgroundTasks,
} from "@/components/workspace/thread-background-tasks";
import { useThreadDeleteDialog } from "@/components/workspace/thread-delete-dialog";
import {
  ThreadSubagentBatches,
  useConversationJobs,
} from "@/components/workspace/thread-subagent-batches";
import { synthURL } from "@/core/agent-instances/addresses";
import { hasCeiling } from "@/core/agent-instances/presentation";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import type {
  ConversationKind,
  Participant,
  SynthDetail,
} from "@/core/agent-instances/synths";
import { isArtifactViewPath } from "@/core/artifact-views/contract";
import { useAuth } from "@/core/auth/AuthProvider";
import { useDocumentTitle } from "@/core/features";
import { sharedCopyDate } from "@/core/file-areas/display";
import { useProductName } from "@/core/i18n/context";
import { useI18n } from "@/core/i18n/hooks";
import { useSubagentBatchesCopy } from "@/core/i18n/locales/subagent-batches";
import { useThreadScheduledTasks } from "@/core/scheduled-tasks/hooks";
import { startingTask, taskAddress } from "@/core/scheduled-tasks/origin";
import { snapshotHref } from "@/core/shared-conversations/api";
import { isStaticWebsiteOnly } from "@/core/static-mode";
import { usePinThread } from "@/core/threads/hooks";
import type { AgentThread } from "@/core/threads/types";
import { isThreadPinned } from "@/core/threads/utils";
import { cn } from "@/lib/utils";

import { ChatHeaderFrame, NewChatShortcut } from "./chat-header-frame";
import { ConversationActionRow } from "./conversation-action-row";
import { ConversationFileList } from "./conversation-file-list";
import { ConversationPeople } from "./conversation-people";
import { ConversationRenameDialog } from "./conversation-rename-dialog";
import {
  mayRemoveConversation,
  RemoveConversationDialog,
} from "./remove-conversation";
import { SynthSharingRow } from "./synth-sharing-row";

const ConversationFilesPanel = dynamic(() =>
  import("./conversation-files-panel").then(
    (module) => module.ConversationFilesPanel,
  ),
);

type View =
  | "menu"
  | "files"
  | "rename"
  | "download"
  | "background"
  | "jobs"
  | "people"
  | "leave"
  | "share-synth"
  | "share"
  | "unshare";

export function ConversationHeader({
  threadId,
  metadata,
  isNew,
  legacyCapabilities,
  browserEnabled,
  binding,
  synth,
  people,
  kind,
  requesterId,
  refreshPeople,
  refreshSynth,
  reader,
  refreshFiles,
  batchNoticeContainer,
  customAgent,
  newHref = "/workspace/chats/new",
  synthSettings,
  synthWorking = false,
}: {
  threadId: string;
  metadata?: AgentThread | null;
  isNew: boolean;
  legacyCapabilities: boolean;
  browserEnabled: boolean;
  binding?: AgentThread["agent_instance"];
  synth?: SynthDetail | null;
  people?: Participant[];
  kind?: ConversationKind | null;
  requesterId?: string | null;
  refreshPeople?: () => void;
  refreshSynth?: () => void;
  reader?: RefusalReader;
  refreshFiles?: () => void;
  batchNoticeContainer?: HTMLElement | null;
  customAgent?: string;
  newHref?: string;
  synthSettings?: ReactNode;
  synthWorking?: boolean;
}) {
  const { t, locale } = useI18n();
  const jobCopy = useSubagentBatchesCopy();
  const copy = t.chatHeader;
  const productName = useProductName();
  const router = useRouter();
  const { isMobile, open: sidebarOpen } = useSidebar();
  const { user } = useAuth();
  const { thread, isMock } = useThread();
  const opener = useRef<HTMLElement>(null);
  const [view, setView] = useState<View>();
  const fullscreenFeatures = !isNew && !isMock && !isStaticWebsiteOnly();
  const {
    artifacts,
    openPreviewFrom,
    setOpen: setArtifactsOpen,
  } = useArtifacts();
  const sidecar = useMaybeSidecar();
  const sidecarAction = useSidecarAction();
  const browser = useMaybeBrowserView();
  const browserOpen = !!browser?.open && !sidecar?.open;
  const background = useConversationBackgroundTasks(
    threadId,
    fullscreenFeatures,
  );
  const hideEmptyJobs = !!binding && binding.requester_id !== user?.id;
  const jobs = useConversationJobs(threadId, fullscreenFeatures, hideEmptyJobs);
  const scheduled = !isNew && !isMock && legacyCapabilities && !customAgent;
  const scheduledTasks = useThreadScheduledTasks(scheduled ? threadId : null);
  const taskId = scheduled
    ? startingTask(metadata?.metadata, thread.messages)
    : undefined;
  const runningScheduled =
    scheduledTasks.data?.filter((task) => task.status === "running").length ??
    0;
  const pluginActions = useConversationExtensionActions(
    !isMock && metadata
      ? { thread: metadata, messages: thread.messages }
      : undefined,
  );
  const { available: canDownload, download } = useConversationExport(threadId);
  const pin = usePinThread();
  const [pinFailure, setPinFailure] = useState<boolean | null>(null);
  const deleteThread = useThreadDeleteDialog();
  const canonicalTitle = metadata?.values?.title;
  const conversationTitle = canonicalTitle?.trim()
    ? canonicalTitle
    : thread.values?.title;
  const title = conversationTitle?.trim()
    ? conversationTitle
    : t.pages.untitled;
  const agentName = binding?.name ?? customAgent;
  useDocumentTitle(isNew ? t.pages.newChat : title, productName);

  const isOwner = !!user && metadata?.owner_user_id === user.id;
  const mayEdit =
    fullscreenFeatures &&
    !!user &&
    hasCeiling(user.permissions, "threads:write");
  const sharing = useConversationSharing(
    threadId,
    fullscreenFeatures &&
      isOwner &&
      metadata?.agent_instance === null &&
      !customAgent,
    view === "menu" || view === "share",
    thread.isLoading,
  );
  const sharedEntry = sharing.entry;
  const sharedDay = sharedEntry?.published_at
    ? sharedCopyDate(sharedEntry.published_at, locale, t.chats)
    : undefined;
  const publication =
    sharedEntry?.publication_id ?? sharing.draft.data?.publication_id;
  const grown = sharedEntry?.current === false && !!sharedDay;
  const sharedNotice = sharedEntry
    ? grown
      ? copy.sharedEarlierCopy(sharedDay.asOf)
      : copy.sharedCopy
    : sharing.recentAction?.publication === null
      ? copy.unshared
      : "";
  const announceShare = sharing.recentAction
    ? sharing.recentAction.publication === null
      ? sharedEntry
        ? ""
        : copy.unshared
      : sharedEntry?.publication_id === sharing.recentAction.publication
        ? copy.sharedCopy
        : ""
    : "";
  const pinned = !!metadata && isThreadPinned(metadata);
  const personCount = people?.length ?? 0;
  const sharedSynth = synth?.sharing === "shared";
  const showPeople = sharedSynth && !!people && !!kind && kind !== "assignment";
  const canLeave =
    !!synth &&
    !!kind &&
    kind !== "assignment" &&
    mayRemoveConversation(
      user?.permissions,
      kind === "telegram" ||
        !!people?.every((person) => person.user_id === user?.id),
    );
  const showFiles =
    legacyCapabilities || (!!synth && !!reader && kind !== "assignment");
  const busy =
    background.activeTasks.length > 0 ||
    jobs.activeCount > 0 ||
    jobs.activeJob ||
    runningScheduled > 0 ||
    synthWorking ||
    pluginActions.running !== null;
  const close = () => setView(undefined);

  const openFrom = (element: HTMLElement, target: View) => {
    opener.current = element;
    setView(target);
  };
  const openPanel = (action: () => void) => {
    close();
    action();
  };
  const openDestination = (destination: string) => {
    const replacesMenu = takeWorkspaceDialogDepth() > 0;
    close();
    if (replacesMenu) router.replace(destination);
    else router.push(destination);
  };

  return (
    <>
      {!isNew && <h1 className="sr-only">{title}</h1>}
      <ChatHeaderFrame isMock={isMock}>
        <div className="min-w-0 flex-1">
          {isNew ? (
            <span
              data-theme-heading=""
              className="block truncate px-2 font-semibold"
            >
              {productName}
            </span>
          ) : (
            <button
              data-theme-part="title"
              type="button"
              aria-haspopup="dialog"
              aria-expanded={view === "menu"}
              aria-label={title}
              className="hover:bg-muted flex h-11 w-full min-w-0 flex-col justify-center rounded-lg px-2 text-left text-sm font-semibold"
              onClick={(event) => openFrom(event.currentTarget, "menu")}
            >
              {agentName && (
                <span className="flex w-full items-center gap-1.5">
                  <span className="truncate">{agentName}</span>
                  {synth && (
                    <span className="bg-muted text-muted-foreground shrink-0 rounded-full px-1.5 text-[11px]">
                      {t.synths.sharing[synth.sharing]}
                    </span>
                  )}
                </span>
              )}
              <span
                className={cn(
                  "w-full truncate",
                  agentName && "text-muted-foreground text-xs font-normal",
                )}
              >
                {title}
              </span>
            </button>
          )}
        </div>
        {!binding && !isNew && showFiles && (
          <Button
            type="button"
            variant="ghost"
            data-testid="artifact-trigger"
            className="hidden shrink-0 lg:inline-flex"
            onClick={(event) => {
              if (artifacts.some(isArtifactViewPath)) {
                openFrom(event.currentTarget, "files");
                return;
              }
              sidecar?.close();
              browser?.close();
              setArtifactsOpen(true);
            }}
          >
            <Files /> {copy.files} {artifacts.length}
          </Button>
        )}
        {!binding && !isMock && (isMobile || !sidebarOpen) && (
          <NewChatShortcut href={newHref} />
        )}
        {showPeople && (
          <Button
            type="button"
            variant="ghost"
            aria-haspopup="dialog"
            aria-label={copy.peopleControl(personCount)}
            className="min-h-11 shrink-0 px-2"
            onClick={(event) => openFrom(event.currentTarget, "people")}
          >
            <Users /> {personCount}
          </Button>
        )}
        {!isNew && (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            data-testid="conversation-more"
            aria-label={copy.more}
            aria-haspopup="dialog"
            aria-expanded={view === "menu"}
            className="relative shrink-0"
            onClick={(event) => openFrom(event.currentTarget, "menu")}
          >
            <Ellipsis />
            {busy && (
              <span
                aria-hidden
                data-testid="conversation-activity"
                className="bg-action absolute top-2 right-2 size-2 rounded-full"
              />
            )}
          </Button>
        )}
      </ChatHeaderFrame>
      <span role="status" className="sr-only">
        {announceShare}
      </span>
      {sharedNotice && (
        <div className="bg-accent text-muted-foreground flex shrink-0 items-start gap-2 px-3 text-sm">
          <Users aria-hidden className="mt-3 size-4 shrink-0" />
          <p className="min-w-0 flex-1 py-2 wrap-anywhere">
            <span>{sharedNotice}</span>
            {sharedEntry && (
              <>
                {" "}
                <Link
                  href={snapshotHref(sharedEntry.publication_id)}
                  className="control-target text-primary inline-flex items-center align-middle underline"
                >
                  {copy.openSharedCopy}
                </Link>
              </>
            )}
          </p>
        </div>
      )}

      <Dialog
        open={
          view === "menu" ||
          view === "download" ||
          (view === "files" && !binding)
        }
        onOpenChange={(open) => {
          if (!open) close();
        }}
      >
        <DialogContent
          returnFocus={opener}
          aria-describedby={undefined}
          aria-label={view === "menu" ? title : undefined}
        >
          <DialogHeader>
            <DialogTitle className="text-base [overflow-wrap:anywhere]">
              {view === "download"
                ? copy.download
                : view === "files"
                  ? copy.filesTitle
                  : title}
            </DialogTitle>
          </DialogHeader>
          {view === "menu" && (
            <div className="grid gap-0.5">
              {showFiles && (
                <ConversationActionRow
                  icon={<FolderOpen />}
                  detail={
                    binding ? undefined : copy.fileCount(artifacts.length)
                  }
                  onClick={() => setView("files")}
                >
                  {binding ? copy.synthFiles : copy.filesTitle}
                </ConversationActionRow>
              )}
              {showPeople && (
                <ConversationActionRow
                  icon={<Users />}
                  detail={copy.peopleCount(personCount)}
                  onClick={() => setView("people")}
                >
                  {t.synths.people.panelTitle}
                </ConversationActionRow>
              )}
              {binding && (
                <ConversationActionRow
                  icon={<UserRound />}
                  detail={
                    synthWorking ? t.agentInstances.chat.alsoWorking : undefined
                  }
                  onClick={() => openDestination(synthURL(binding.id))}
                >
                  {copy.openSynth(binding.name)}
                </ConversationActionRow>
              )}
              {synth && (
                <SynthSharingRow
                  synth={synth}
                  share={() => setView("share-synth")}
                  go={openDestination}
                />
              )}
              {synthSettings}
              {mayEdit && metadata && (
                <>
                  <ConversationActionRow
                    icon={<Pencil />}
                    onClick={() => setView("rename")}
                  >
                    {t.common.rename}
                  </ConversationActionRow>
                  <div className={cn(pinFailure !== null && "grid")}>
                    <ConversationActionRow
                      icon={pinned ? <PinOff /> : <Pin />}
                      className={cn(
                        pinFailure !== null &&
                          "col-start-1 row-start-1 items-start pt-3",
                      )}
                      disabled={pin.isPending}
                      onClick={() =>
                        pin.mutate(
                          { threadId, pinned: !pinned },
                          {
                            onSuccess: () => setPinFailure(null),
                            onError: (_error, { pinned }) =>
                              setPinFailure(pinned),
                          },
                        )
                      }
                    >
                      {pinned ? t.chats.unpinChat : t.chats.pinChat}
                    </ConversationActionRow>
                    {/* The alert expands the same button without becoming a hit target. */}
                    {pinFailure !== null && (
                      <p
                        className="text-destructive pointer-events-none col-start-1 row-start-1 ms-9 me-2 mt-9 pb-2 text-sm [overflow-wrap:anywhere]"
                        role="alert"
                      >
                        {pinFailure ? t.chats.pinFailed : t.chats.unpinFailed}
                      </p>
                    )}
                  </div>
                </>
              )}
              {sharing.allowed && grown && (
                <ConversationActionRow
                  icon={<Share2 />}
                  detail={copy.replacesSharedCopy(sharedDay.asOf)}
                  onClick={() => setView("share")}
                >
                  {copy.shareAgain}
                </ConversationActionRow>
              )}
              {sharing.allowed && (
                <ConversationActionRow
                  icon={<Share2 />}
                  detail={
                    publication
                      ? sharedDay && copy.sharedHint(sharedDay.day)
                      : copy.shareHint
                  }
                  disabled={
                    !!publication &&
                    !(sharedEntry?.can_remove ?? sharing.canUndo)
                  }
                  onClick={() => setView(publication ? "unshare" : "share")}
                >
                  {publication ? copy.stopShare : copy.share}
                </ConversationActionRow>
              )}
              {canDownload && (
                <ConversationActionRow
                  icon={<Download />}
                  onClick={() => setView("download")}
                >
                  {copy.download}
                </ConversationActionRow>
              )}
              {scheduled && (
                <ConversationActionRow
                  icon={<CalendarClock />}
                  detail={
                    !taskId && scheduledTasks.data && !scheduledTasks.isError
                      ? copy.scheduleCount(scheduledTasks.data.length)
                      : undefined
                  }
                  onClick={() =>
                    openDestination(
                      taskId
                        ? taskAddress(taskId)
                        : `/workspace/scheduled-tasks?conversation=${encodeURIComponent(threadId)}`,
                    )
                  }
                >
                  {taskId ? copy.openTask : copy.scheduled}
                </ConversationActionRow>
              )}
              {background.enabled && (
                <ConversationActionRow
                  data-testid="background-tasks-trigger"
                  icon={<ListChecks />}
                  detail={
                    background.activeTasks.length
                      ? copy.activeCount(background.activeTasks.length)
                      : undefined
                  }
                  onClick={() => setView("background")}
                >
                  {t.backgroundTasks.label}
                </ConversationActionRow>
              )}
              {jobs.visible && (
                <ConversationActionRow
                  data-testid="subagent-batches-trigger"
                  icon={<Layers3 />}
                  detail={
                    jobs.activeCount
                      ? copy.activeCount(jobs.activeCount)
                      : jobs.activeJob
                        ? copy.active
                        : undefined
                  }
                  onClick={() => setView("jobs")}
                >
                  {jobCopy.label}
                </ConversationActionRow>
              )}
              {legacyCapabilities && sidecarAction && (
                <ConversationActionRow
                  data-testid="sidecar-header-trigger"
                  icon={<MessageSquareText />}
                  disabled={sidecarAction.isReconciling}
                  onClick={() =>
                    openPanel(() => void sidecarAction.handleClick())
                  }
                >
                  {sidecarAction.label}
                </ConversationActionRow>
              )}
              {browserEnabled && browser && (
                <ConversationActionRow
                  data-testid="browser-trigger"
                  icon={<Monitor />}
                  onClick={() =>
                    openPanel(() => {
                      if (browserOpen) browser.close();
                      else {
                        sidecar?.close();
                        browser.openPanel();
                      }
                    })
                  }
                >
                  {browserOpen ? copy.closeBrowser : t.common.showBrowser}
                </ConversationActionRow>
              )}
              {pluginActions.groups.flatMap((group) =>
                group.actions.map((action) => (
                  <ConversationActionRow
                    key={action.id}
                    icon={<action.icon />}
                    detail={
                      pluginActions.running === action.id
                        ? copy.active
                        : undefined
                    }
                    disabled={pluginActions.running !== null}
                    onClick={action.execute}
                  >
                    {action.label}
                  </ConversationActionRow>
                )),
              )}
              {binding
                ? canLeave && (
                    <ConversationActionRow
                      icon={<Trash2 />}
                      className="text-destructive border-t"
                      onClick={() => setView("leave")}
                    >
                      {copy.leave}
                    </ConversationActionRow>
                  )
                : metadata &&
                  isOwner &&
                  fullscreenFeatures &&
                  hasCeiling(user?.permissions, "threads:delete") && (
                    <ConversationActionRow
                      icon={<Trash2 />}
                      className="text-destructive mt-1 border-t"
                      onClick={() => {
                        close();
                        deleteThread({
                          thread: metadata,
                          hasSideChat: !!sidecar?.sidecarThreadId,
                          returnFocus: opener,
                        });
                      }}
                    >
                      {copy.delete}
                    </ConversationActionRow>
                  )}
            </div>
          )}
          {view === "download" && (
            <div>
              <ConversationActionRow
                icon={<FileText />}
                onClick={() => openPanel(() => void download("markdown"))}
              >
                {copy.markdown}
              </ConversationActionRow>
              <ConversationActionRow
                icon={<FileJson />}
                onClick={() => openPanel(() => void download("json"))}
              >
                {copy.json}
              </ConversationActionRow>
            </div>
          )}
          {view === "files" && !binding && (
            <ConversationFileList
              files={artifacts}
              threadId={threadId}
              preview={(file) => {
                const trigger = opener.current;
                closeWorkspaceDialogThen(close, () => {
                  sidecar?.close();
                  browser?.close();
                  if (trigger) openPreviewFrom(file, trigger);
                });
              }}
            />
          )}
        </DialogContent>
      </Dialog>

      {view === "rename" && (
        <ConversationRenameDialog
          title={title}
          threadId={threadId}
          close={close}
          returnFocus={opener}
        />
      )}
      {sharing.allowed && (
        <ConversationShareDialog
          key={JSON.stringify(sharing.queryKey)}
          thread={threadId}
          canExport={canDownload}
          open={view === "share" || view === "unshare"}
          removing={view === "unshare"}
          close={close}
          sharing={sharing}
          returnFocus={opener}
        />
      )}
      {view === "background" && (
        <ThreadBackgroundTasks
          threadId={threadId}
          panel={{ open: true, close, returnFocus: opener }}
        />
      )}
      {fullscreenFeatures && (
        <ThreadSubagentBatches
          threadId={threadId}
          accountId={user?.id}
          hideWhenEmpty={hideEmptyJobs}
          noticeContainer={batchNoticeContainer}
          panel={{
            open: view === "jobs",
            setOpen: (open) => {
              if (open && document.activeElement instanceof HTMLElement)
                openFrom(document.activeElement, "jobs");
              else close();
            },
          }}
        />
      )}
      {view === "people" && synth && kind && people && (
        <ConversationPeople
          synth={synth}
          threadId={threadId}
          kind={kind}
          requesterId={requesterId ?? null}
          people={people}
          changed={() => refreshPeople?.()}
          removed={() => router.replace(newHref)}
          close={close}
          returnFocus={opener}
        />
      )}
      {view === "share-synth" && synth && (
        <ShareDialog
          synths={[synth]}
          onClose={close}
          changed={() => refreshSynth?.()}
          returnFocus={opener}
        />
      )}
      {view === "leave" && synth && (
        <RemoveConversationDialog
          instance={synth}
          threadId={threadId}
          onClose={close}
          removed={() => router.replace(newHref)}
        />
      )}
      {view === "files" && synth && reader && (
        <ConversationFilesPanel
          synth={synth}
          threadId={threadId}
          reader={reader}
          changed={refreshFiles}
          open
          setOpen={(open) => {
            if (!open) close();
          }}
        />
      )}
    </>
  );
}
