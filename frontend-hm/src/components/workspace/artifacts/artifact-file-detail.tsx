import { useQueryClient } from "@tanstack/react-query";
import {
  ChevronLeftIcon,
  Code2Icon,
  CopyIcon,
  EyeIcon,
  LoaderIcon,
  PackageIcon,
  PencilIcon,
  PencilOffIcon,
  RotateCcwIcon,
  SaveIcon,
  SquareArrowOutUpRightIcon,
  XIcon,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { toast } from "sonner";

import {
  Artifact,
  ArtifactAction,
  ArtifactActions,
  ArtifactContent,
  ArtifactHeader,
} from "@/components/ai-elements/artifact";
import { Button } from "@/components/ui/button";
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import { Select, SelectItem } from "@/components/ui/select";
import {
  SelectContent,
  SelectGroup,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { StatusBlock } from "@/components/ui/status-block";
import { CodeEditor } from "@/components/workspace/code-editor";
import { hasCeiling } from "@/core/agent-instances/presentation";
import {
  isArtifactViewPath,
  isArtifactViewContentHash,
  recordedPresentedPaths,
} from "@/core/artifact-views/contract";
import { useSourceView } from "@/core/artifact-views/source-view";
import {
  ArtifactRequestError,
  updateArtifactContent,
} from "@/core/artifacts/api";
import {
  canEditOpenedArtifact,
  createArtifactDraft,
  reconcileArtifactDraft,
} from "@/core/artifacts/editing";
import { useArtifactContent } from "@/core/artifacts/hooks";
import { loadArtifactContent, PreviewBusyError } from "@/core/artifacts/loader";
import {
  getArtifactViewState,
  isDroppedWriteFileArtifact,
} from "@/core/artifacts/preview";
import { urlOfArtifact } from "@/core/artifacts/utils";
import {
  resolveArtifactOpenURL,
  resolveStoredArtifactLanguage,
} from "@/core/artifacts/viewer";
import { useAuth } from "@/core/auth/AuthProvider";
import { writeTextToClipboard } from "@/core/clipboard";
import { artifactPresentationFor } from "@/core/extensions/artifacts";
import {
  installedFileCollection,
  isFileFilingReady,
} from "@/core/extensions/filing";
import { useFrontendExtensions } from "@/core/extensions/hooks";
import { useCustomerAdministration } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { findToolCallResult } from "@/core/messages/utils";
import { usePublicProvider } from "@/core/product/provider-presentation";
import { installSkill, SkillRequestError } from "@/core/skills/api";
import {
  canBrowserPreviewFile,
  checkCodeFile,
  getFileExtensionDisplayName,
  getFileName,
} from "@/core/utils/files";
import { env } from "@/env";
import { cn } from "@/lib/utils";

import { useThread } from "../messages/context";

import {
  ArtifactDownloadFallback,
  ArtifactFilePreview,
  ArtifactPreviewError,
  formatArtifactBytes,
} from "./artifact-file-preview";
import { ArtifactView } from "./artifact-view";
import { useArtifacts } from "./context";
import { PluginArtifactPresentation } from "./plugin-artifact-presentation";
import { ReportFileDetail } from "./report-file-detail";
import { ReturnedFileActions } from "./returned-file-actions";
import { useArtifactSelection } from "./use-artifact-selection";

const WRITE_FILE_PREVIEW_REFRESH_INTERVAL_MS = 3000;

type FileDetailProps = {
  className?: string;
  filepath: string;
  threadId: string;
  overlay?: boolean;
};

export function ArtifactFileDetail(props: FileDetailProps) {
  return isArtifactViewPath(props.filepath) &&
    !props.filepath.startsWith("write-file:") ? (
    <ReportFileDetail key={props.filepath} {...props} />
  ) : (
    <OrdinaryFileDetail {...props} />
  );
}

function OrdinaryFileDetail({
  className,
  filepath: filepathFromProps,
  threadId,
  overlay = false,
}: FileDetailProps) {
  const { t } = useI18n();
  const { administrator: providerDetailsVisible } = usePublicProvider();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const { localSkillManagement: canInstallSkill } = useCustomerAdministration();
  const {
    artifacts,
    dockedFocusRequest,
    focusDockedPreview,
    open,
    setOpen,
    select,
    drafts,
    setDrafts,
    editingPath,
    setEditingPath,
  } = useArtifacts();
  const closeButton = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (
      open &&
      !overlay &&
      dockedFocusRequest?.artifact === filepathFromProps &&
      closeButton.current
    ) {
      focusDockedPreview(closeButton.current);
    }
  }, [
    dockedFocusRequest,
    filepathFromProps,
    focusDockedPreview,
    open,
    overlay,
  ]);
  const { thread, isMock } = useThread();
  const isWriteFile = useMemo(() => {
    return filepathFromProps.startsWith("write-file:");
  }, [filepathFromProps]);
  const filepath = useMemo(() => {
    if (isWriteFile) {
      const url = new URL(filepathFromProps);
      return decodeURIComponent(url.pathname);
    }
    return filepathFromProps;
  }, [filepathFromProps, isWriteFile]);
  // Keep these local because ChatBox replaces context artifacts with thread state.
  const [openedPresentedFilepaths, setOpenedPresentedFilepaths] = useState<
    string[]
  >(() => {
    if (isWriteFile || artifacts.includes(filepath)) {
      return [];
    }
    return [filepath];
  });
  useEffect(() => {
    if (isWriteFile || artifacts.includes(filepath)) {
      return;
    }
    setOpenedPresentedFilepaths((current) => {
      if (current.includes(filepath)) {
        return current;
      }
      return [...current, filepath];
    });
  }, [artifacts, filepath, isWriteFile]);
  const artifactOptions = useMemo(() => {
    if (isWriteFile) {
      return artifacts;
    }
    const currentIsPresented = !artifacts.includes(filepath);
    const presentedFilepaths =
      currentIsPresented && !openedPresentedFilepaths.includes(filepath)
        ? [...openedPresentedFilepaths, filepath]
        : openedPresentedFilepaths;
    const presentedSet = new Set(presentedFilepaths);
    return [
      ...presentedFilepaths,
      ...artifacts.filter((artifact) => !presentedSet.has(artifact)),
    ];
  }, [artifacts, filepath, isWriteFile, openedPresentedFilepaths]);
  const isSkillFile = useMemo(() => {
    return filepath.endsWith(".skill");
  }, [filepath]);
  const { isCodeFile, language } = useMemo(() => {
    if (isWriteFile) {
      const codeResult = checkCodeFile(filepath);
      // Non-code browser-previewable files (PDF, images, audio, video)
      // should render in the sandboxed iframe, not the code editor.
      if (!codeResult.isCodeFile && canBrowserPreviewFile(filepath)) {
        return codeResult;
      }
      let language = codeResult.language;
      language ??= "text";
      return { isCodeFile: true, language };
    }
    // Shared with the standalone viewer route so both agree on which stored
    // artifacts are markdown (notably .skill archives, which hold a SKILL.md).
    const language = resolveStoredArtifactLanguage(filepath);
    return language === null
      ? { isCodeFile: false as const, language }
      : { isCodeFile: true as const, language };
  }, [filepath, isWriteFile]);
  const canPreviewInBrowser = useMemo(() => {
    return canBrowserPreviewFile(filepath);
  }, [filepath]);
  const pluginQuery = useFrontendExtensions();
  const installation = useMemo(
    () =>
      isWriteFile || isMock
        ? undefined
        : artifactPresentationFor(pluginQuery.data ?? [], filepath),
    [isWriteFile, isMock, pluginQuery.data, filepath],
  );
  const presentation = useMemo(
    () =>
      installation
        ? {
            namespace: installation.contribution.namespace,
            id: installation.descriptor.id,
            sourceMaxBytes: installation.descriptor.source_max_bytes,
            previewMaxBytes: installation.descriptor.preview_max_bytes,
            marker: installation.descriptor.projection_marker ?? undefined,
          }
        : undefined,
    [installation],
  );
  const presentedPaths = useMemo(
    () => recordedPresentedPaths(thread.messages ?? []),
    [thread.messages],
  );
  const { sourceView } = useSourceView({
    filepath,
    presented: presentedPaths,
    threadId,
    enabled: !isWriteFile && !thread.isThreadLoading,
    isMock,
    runSettled: !thread.isLoading,
  });
  const toolResult = (() => {
    if (!isWriteFile) {
      return undefined;
    }
    const url = new URL(filepathFromProps);
    const toolCallId = url.searchParams.get("tool_call_id");
    if (!toolCallId) {
      return undefined;
    }
    return findToolCallResult(toolCallId, thread.messages);
  })();
  const {
    content,
    url,
    sha256,
    projected,
    queryKey: contentQueryKey,
    truncated,
    previewBytes,
    totalBytes,
    fullContentRequested,
    loadFullContent,
    loadSourcePreview,
    retryPreview,
    isLoading,
    error,
  } = useArtifactContent({
    threadId,
    filepath: filepathFromProps,
    viewerId: user?.id,
    enabled: (isCodeFile || Boolean(installation)) && !isWriteFile,
    ...(presentation ? { presentation } : {}),
  });
  const nativeIdentity = JSON.stringify([
    installation?.contribution.entry,
    filepath,
    threadId,
    sha256,
  ]);
  const [failedPresentation, setFailedPresentation] = useState<string | null>(
    null,
  );
  const binaryPresentationFailed = Boolean(
    installation && !isCodeFile && failedPresentation === nativeIdentity,
  );
  const isPluginPreview = Boolean(
    installation &&
    !sourceView &&
    !truncated &&
    failedPresentation !== nativeIdentity &&
    (content === undefined || isArtifactViewContentHash(sha256)),
  );
  const isSupportPreview =
    language === "html" ||
    language === "markdown" ||
    isPluginPreview ||
    Boolean(sourceView);
  const artifactViewState = getArtifactViewState({
    filepath: filepathFromProps,
    isSupportPreview,
    toolResult,
  });

  const writeDropped = isDroppedWriteFileArtifact({
    filepath: filepathFromProps,
    messages: thread.messages ?? [],
    settled: !thread.isLoading && !thread.isThreadLoading,
  });

  const displayContent = content ?? "";
  const isWritingFile = isWriteFile && toolResult === undefined;
  const visibleContent = useThrottledValue(
    displayContent,
    isWritingFile ? WRITE_FILE_PREVIEW_REFRESH_INTERVAL_MS : 0,
    filepathFromProps,
  );

  const [isSaving, setIsSaving] = useState(false);
  const activeDraft = drafts[filepath] ?? createArtifactDraft(filepath);
  const isDirty = activeDraft.draftContent !== activeDraft.baselineContent;
  const hasUnsavedDrafts = Object.values(drafts).some(
    (draft) => draft.draftContent !== draft.baselineContent,
  );
  const isEditing = editingPath === filepath;
  useEffect(() => {
    // The side panel can unmount while its draft/editing state survives.
    // Resuming that edit must restore canonical source without another click.
    if (
      (installation || truncated) &&
      (isEditing || isDirty) &&
      !fullContentRequested
    )
      loadFullContent();
  }, [
    installation,
    truncated,
    isEditing,
    isDirty,
    fullContentRequested,
    loadFullContent,
  ]);
  const canEdit =
    !!user &&
    hasCeiling(user.permissions, "threads:write") &&
    canEditOpenedArtifact({
      filepath,
      isCodeFile,
      isWriteFile,
      isSkillFile,
      isMock: Boolean(isMock),
      hasRevision: typeof sha256 === "string" && sha256.length === 64,
      isStaticWebsite: env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true",
    });
  const editorContent = isDirty ? activeDraft.draftContent : visibleContent;

  useEffect(() => {
    if (
      content === undefined ||
      sha256 === undefined ||
      truncated ||
      isWriteFile ||
      projected
    ) {
      return;
    }
    // Plugin preview data is not an accumulating draft cache.
    if (installation && !isEditing && !isDirty) return;
    setDrafts((current) => {
      const existing = current[filepath] ?? createArtifactDraft(filepath);
      const next = reconcileArtifactDraft(existing, { content, sha256 });
      if (next === existing) {
        return current;
      }
      return { ...current, [filepath]: next };
    });
  }, [
    content,
    filepath,
    isWriteFile,
    truncated,
    projected,
    setDrafts,
    sha256,
    installation,
    isEditing,
    isDirty,
  ]);

  const [manualViewMode, setManualViewMode] = useState<{
    filepath: string;
    threadId: string;
    mode: "code" | "preview";
  } | null>(null);
  const [viewMode, setViewMode] = useState<"code" | "preview">(
    isEditing ? "code" : artifactViewState.initialViewMode,
  );
  const [isInstalling, setIsInstalling] = useState(false);
  const isLoadingFullContent = fullContentRequested && isLoading;
  const effectiveViewMode =
    truncated && language === "html" && !sourceView ? "code" : viewMode;
  // Whether this file is previewable now depends on its content, so saving a
  // repair to a broken report would otherwise eject its editor mid-edit.
  const restoredViewMode =
    editingPath === filepath
      ? null
      : isSupportPreview &&
          manualViewMode?.filepath === filepath &&
          manualViewMode.threadId === threadId
        ? manualViewMode.mode
        : artifactViewState.initialViewMode;
  const selection = useArtifactSelection({
    filepath,
    threadId,
    ownerId: user?.id,
    source: editorContent,
    revision: activeDraft.baselineSha256,
    enabled:
      !!user &&
      !projected &&
      isCodeFile &&
      !isWriteFile &&
      !isSkillFile &&
      !isMock &&
      !isLoading &&
      !error &&
      !thread.isLoading &&
      !isSaving &&
      env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !== "true",
    editable:
      canEdit &&
      !truncated &&
      !thread.isLoading &&
      !isSaving &&
      !activeDraft.conflict &&
      activeDraft.draftContent === editorContent &&
      activeDraft.baselineSha256 === sha256,
  });
  useEffect(() => {
    if (restoredViewMode) {
      setViewMode(restoredViewMode);
    }
  }, [restoredViewMode]);

  const confirmDiscard = useCallback(() => {
    return !isDirty || window.confirm(t.artifactEditing.discardChanges);
  }, [isDirty, t.artifactEditing.discardChanges]);

  const discardDraft = useCallback(() => {
    const latestContent =
      !projected && content !== undefined
        ? content
        : activeDraft.baselineContent;
    const latestSha256 =
      !projected && sha256 !== undefined ? sha256 : activeDraft.baselineSha256;
    setDrafts((current) => ({
      ...current,
      [filepath]: {
        ...activeDraft,
        baselineContent: latestContent,
        baselineSha256: latestSha256,
        draftContent: latestContent,
        conflict: false,
      },
    }));
    setEditingPath(null);
  }, [
    activeDraft,
    content,
    filepath,
    projected,
    setDrafts,
    setEditingPath,
    sha256,
  ]);

  const handleSave = useCallback(async () => {
    if (
      !canEdit ||
      projected ||
      !isDirty ||
      isSaving ||
      thread.isLoading ||
      activeDraft.conflict ||
      activeDraft.baselineSha256 === null
    ) {
      return;
    }

    setIsSaving(true);
    try {
      const result = await updateArtifactContent({
        threadId,
        filepath,
        content: activeDraft.draftContent,
        expectedSha256: activeDraft.baselineSha256,
      });
      const savedContent = activeDraft.draftContent;
      setDrafts((current) => ({
        ...current,
        [filepath]: {
          filepath,
          baselineContent: savedContent,
          baselineSha256: result.sha256,
          draftContent: savedContent,
          conflict: false,
        },
      }));
      queryClient.setQueryData(
        contentQueryKey,
        (
          current:
            | { content?: string; url?: string; sha256?: string }
            | undefined,
        ) => ({
          ...current,
          content: savedContent,
          sha256: result.sha256,
        }),
      );
      toast.success(t.artifactEditing.saved);
    } catch (error) {
      if (error instanceof ArtifactRequestError && error.status === 412) {
        setDrafts((current) => ({
          ...current,
          [filepath]: { ...(current[filepath] ?? activeDraft), conflict: true },
        }));
        void queryClient.invalidateQueries({
          queryKey: ["artifact", filepathFromProps, threadId, isMock],
        });
        toast.error(t.artifactEditing.conflict);
      } else if (
        error instanceof ArtifactRequestError &&
        error.status === 409
      ) {
        toast.error(t.artifactEditing.runInProgress);
      } else {
        toast.error(
          error instanceof Error ? error.message : t.artifactEditing.saveFailed,
        );
      }
    } finally {
      setIsSaving(false);
    }
  }, [
    activeDraft,
    canEdit,
    filepath,
    filepathFromProps,
    contentQueryKey,
    isDirty,
    isMock,
    isSaving,
    queryClient,
    projected,
    setDrafts,
    t.artifactEditing,
    thread.isLoading,
    threadId,
  ]);

  const copy = t.returnedFile;
  const filename = getFileName(filepath);
  const fileType = getFileExtensionDisplayName(filepath);
  const fileKind =
    language === "markdown" || fileType === "Text"
      ? copy.document
      : fileType === "Excel"
        ? copy.spreadsheet(fileType)
        : fileType === "PowerPoint"
          ? copy.slides
          : copy.fileKind(fileType);

  const close = useCallback(() => {
    if (hasUnsavedDrafts && !window.confirm(t.artifactEditing.discardChanges)) {
      return;
    }
    setDrafts({});
    setEditingPath(null);
    setOpen(false);
  }, [
    hasUnsavedDrafts,
    setDrafts,
    setEditingPath,
    setOpen,
    t.artifactEditing.discardChanges,
  ]);

  useEffect(() => {
    if (!open || overlay) return;
    const onEscape = (event: KeyboardEvent) => {
      if (
        event.key !== "Escape" ||
        event.defaultPrevented ||
        document.querySelector('[role="dialog"][data-state="open"]')
      )
        return;
      event.preventDefault();
      setOpen(false);
    };
    window.addEventListener("keydown", onEscape);
    return () => window.removeEventListener("keydown", onEscape);
  }, [open, overlay, setOpen]);

  const copyText = useCallback(async () => {
    try {
      const text = projected
        ? (
            await loadArtifactContent({
              filepath,
              threadId,
              isMock,
              full: true,
            })
          ).content
        : (editorContent ?? "");
      if (await writeTextToClipboard(text)) {
        toast.success(t.clipboard.copiedToClipboard);
        return;
      }
    } catch {
      // The document may be unavailable by the time a full read completes.
    }
    toast.error(t.clipboard.failedToCopyToClipboard);
  }, [editorContent, filepath, isMock, projected, t.clipboard, threadId]);

  const edit = () => {
    if (projected) loadFullContent();
    setViewMode("code");
    setEditingPath(filepath);
  };

  const changeView = (mode: "code" | "preview") => {
    if (mode === "code" && projected) loadFullContent();
    setViewMode(mode);
    setManualViewMode({ filepath, threadId, mode });
  };

  const handleInstallSkill = useCallback(async () => {
    if (isInstalling) return;

    setIsInstalling(true);
    try {
      const result = await installSkill({
        thread_id: threadId,
        path: filepath,
      });
      if (result.success) {
        toast.success(result.message);
      } else {
        toast.error(result.message ?? "Failed to install skill");
      }
    } catch (error) {
      console.error("Failed to install skill:", error);
      if (error instanceof SkillRequestError && error.isAdminRequired) {
        toast.error(
          providerDetailsVisible
            ? t.settings.skills.installAdminRequired
            : t.settings.skills.installUnavailable,
        );
      } else {
        toast.error("Failed to install skill");
      }
    } finally {
      setIsInstalling(false);
    }
  }, [threadId, filepath, isInstalling, providerDetailsVisible, t]);
  const contentPanel = (
    <ArtifactContent
      className="flex flex-col p-0"
      role="region"
      aria-label={copy.contents}
      tabIndex={!overlay && !isWriteFile && !isEditing ? 0 : undefined}
    >
      {isEditing && (
        <ArtifactActions className="border-b px-4 py-2">
          <ArtifactAction
            icon={isSaving ? LoaderIcon : SaveIcon}
            label={t.common.save}
            disabled={
              !isDirty || isSaving || thread.isLoading || activeDraft.conflict
            }
            onClick={() => void handleSave()}
          />
          <ArtifactAction
            icon={PencilOffIcon}
            label={t.artifactEditing.exit}
            disabled={isSaving}
            onClick={() => setEditingPath(null)}
          />
          <ArtifactAction
            icon={RotateCcwIcon}
            label={t.artifactEditing.discard}
            disabled={isSaving}
            onClick={() => {
              if (confirmDiscard()) discardDraft();
            }}
          />
          <span className="text-muted-foreground text-xs" aria-live="polite">
            {isSaving
              ? t.artifactEditing.saving
              : activeDraft.conflict
                ? t.artifactEditing.conflictShort
                : isDirty
                  ? t.artifactEditing.unsaved
                  : ""}
          </span>
        </ArtifactActions>
      )}
      {selection.toolbar}
      {truncated && !(sourceView && effectiveViewMode === "preview") && (
        <div className="border-border bg-muted/40 flex shrink-0 items-center justify-between gap-3 border-b px-4 py-2 text-sm">
          <span className="text-muted-foreground">
            {t.artifactPreview.limited(
              formatArtifactBytes(previewBytes) ?? "1 MiB",
              formatArtifactBytes(totalBytes),
            )}
          </span>
          <Button size="sm" variant="outline" onClick={loadFullContent}>
            {t.artifactPreview.loadFullFile}
          </Button>
        </div>
      )}
      {isLoadingFullContent && (
        <div className="border-border text-muted-foreground flex shrink-0 items-center gap-2 border-b px-4 py-2 text-sm">
          <LoaderIcon className="size-4 animate-spin" />
          {t.artifactPreview.loadingFullFile}
        </div>
      )}
      <div className="min-h-0 flex-1">
        {!isMock &&
          !pluginQuery.isPending &&
          !isFileFilingReady(pluginQuery) && (
            <p
              role="status"
              className="text-muted-foreground px-4 py-2 text-sm"
            >
              {t.extensions.fileDestinationsUnavailable}
            </p>
          )}
        {sourceView && (
          <div className="border-border flex items-center justify-end border-b px-4 py-2">
            {isCodeFile ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  loadFullContent();
                  setViewMode("code");
                  setManualViewMode({ filepath, threadId, mode: "code" });
                }}
              >
                {t.artifactPreview.viewSource}
              </Button>
            ) : (
              <Button size="sm" variant="outline" asChild>
                <a
                  href={urlOfArtifact({ filepath, threadId, isMock })}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {t.artifactPreview.viewSource}
                </a>
              </Button>
            )}
          </div>
        )}
        {(Boolean(error) || binaryPresentationFailed) && (
          <ArtifactPreviewError
            filepath={filepath}
            threadId={threadId}
            isMock={isMock}
            message={
              error instanceof PreviewBusyError
                ? t.artifactPreview.busy
                : t.artifactPreview.previewFailed
            }
            retry={
              error instanceof PreviewBusyError
                ? {
                    label: t.artifactPreview.retry,
                    onClick: () => void retryPreview(),
                  }
                : undefined
            }
            downloadLabel={t.common.download}
          />
        )}
        {sourceView && !error && effectiveViewMode === "preview" && (
          <ArtifactView
            view={sourceView.view}
            filepath={sourceView.filepath}
            threadId={threadId}
            contentHash={sourceView.contentHash}
            viewerId={user?.id}
            artifacts={presentedPaths}
            presentedKnown={!thread.isThreadLoading}
            runSettled={!thread.isLoading}
            isMock={isMock}
          />
        )}
        {installation &&
          isPluginPreview &&
          !error &&
          effectiveViewMode === "preview" &&
          !isLoading &&
          content !== undefined &&
          sha256 && (
            <PluginArtifactPresentation
              installation={installation}
              filepath={filepath}
              threadId={threadId}
              content={content}
              revision={sha256}
              viewerId={user?.id ?? ""}
              projected={projected}
              artifacts={presentedPaths}
              presentedKnown={!thread.isThreadLoading}
              runSettled={!thread.isLoading}
              isMock={isMock}
              onUnavailable={() => {
                setFailedPresentation(nativeIdentity);
                if (isCodeFile) {
                  loadSourcePreview();
                  setViewMode("code");
                }
              }}
            />
          )}
        {artifactViewState.canPreview &&
          !isPluginPreview &&
          !sourceView &&
          !error &&
          effectiveViewMode === "preview" &&
          !isLoading &&
          (!truncated || language === "markdown") &&
          (language === "markdown" || language === "html") && (
            <ArtifactFilePreview
              inPanel
              inConversation
              content={editorContent}
              language={language}
              scrollKey={filepathFromProps}
              url={url}
              onTextSelection={selection.onTextSelection}
            />
          )}
        {isCodeFile &&
          !error &&
          effectiveViewMode === "code" &&
          !projected &&
          !truncated &&
          !isLoading && (
            <CodeEditor
              className="size-full resize-none rounded-none border-none"
              value={editorContent ?? ""}
              readonly={!isEditing}
              disabled={thread.isLoading || isSaving}
              autoFocus={isEditing}
              onChange={(nextContent) => {
                setDrafts((current) => ({
                  ...current,
                  [filepath]: {
                    ...(current[filepath] ?? activeDraft),
                    draftContent: nextContent,
                  },
                }));
              }}
              onSave={() => void handleSave()}
              onSelectionChange={selection.onSourceSelection}
              language={language}
            />
          )}
        {isCodeFile && !error && truncated && effectiveViewMode === "code" && (
          <pre className="size-full overflow-auto p-4 font-mono text-sm whitespace-pre-wrap">
            {visibleContent}
          </pre>
        )}
        {!isCodeFile &&
          !binaryPresentationFailed &&
          !error &&
          !isPluginPreview &&
          !sourceView &&
          canPreviewInBrowser && (
            <iframe
              className="size-full"
              sandbox=""
              src={urlOfArtifact({ filepath, threadId, isMock })}
            />
          )}
        {!isCodeFile &&
          !binaryPresentationFailed &&
          !error &&
          !isPluginPreview &&
          !sourceView &&
          !canPreviewInBrowser && (
            <ArtifactDownloadFallback
              filepath={filepath}
              threadId={threadId}
              isMock={isMock}
            />
          )}
      </div>
    </ArtifactContent>
  );

  const actionPath = filepath;
  const filingFolder = (destination: "my-files" | "shared") =>
    installedFileCollection(pluginQuery.data ?? [], {
      filepath: actionPath,
      destination,
      presented: presentedPaths,
    });
  const menuItem =
    "h-auto w-full justify-start p-2 text-left whitespace-normal";

  return (
    <Artifact
      className={cn("rounded-none border-0 shadow-none", className)}
      data-testid="returned-file-view"
    >
      <ArtifactHeader className="bg-background min-h-14 shrink-0 justify-start gap-2 px-2 py-1">
        <Button
          ref={closeButton}
          size="icon"
          variant="ghost"
          onClick={close}
          aria-label={overlay ? copy.back : t.common.close}
        >
          {overlay ? <ChevronLeftIcon /> : <XIcon />}
        </Button>
        <div className="min-w-0 [overflow-wrap:anywhere]">
          <h2 className="font-semibold">{filename}</h2>
          <p className="text-muted-foreground text-xs">{fileKind}</p>
        </div>
      </ArtifactHeader>
      {writeDropped ? (
        <ArtifactContent>
          <StatusBlock
            kind="incomplete"
            role="status"
            title={copy.writeDropped}
          >
            <p>{copy.writeDroppedDetail}</p>
          </StatusBlock>
        </ArtifactContent>
      ) : isWriteFile || isEditing ? (
        contentPanel
      ) : (
        <ReturnedFileActions
          controlsFirst={!overlay}
          key={JSON.stringify([open, actionPath])}
          path={actionPath}
          threadId={threadId}
          isMock={isMock}
          canFile={isFileFilingReady(pluginQuery)}
          folders={{
            personal: filingFolder("my-files"),
            shared: filingFolder("shared"),
          }}
          menu={(closeMenu) => (
            <>
              {isCodeFile && (
                <Button
                  variant="ghost"
                  className={menuItem}
                  disabled={!content || truncated}
                  onClick={() => {
                    closeMenu();
                    void copyText();
                  }}
                >
                  <CopyIcon /> {copy.copyText}
                </Button>
              )}
              {canEdit && (
                <Button
                  variant="ghost"
                  className={menuItem}
                  disabled={thread.isLoading}
                  onClick={() => {
                    closeMenu();
                    edit();
                  }}
                >
                  <PencilIcon /> {t.common.edit}
                </Button>
              )}
              {isCodeFile &&
                artifactViewState.canPreview &&
                (!truncated || sourceView) && (
                  <Button
                    variant="ghost"
                    className={menuItem}
                    onClick={() => {
                      closeMenu();
                      changeView(viewMode === "code" ? "preview" : "code");
                    }}
                  >
                    {viewMode === "code" ? <EyeIcon /> : <Code2Icon />}
                    {viewMode === "code"
                      ? t.common.preview
                      : t.artifactPreview.viewSource}
                  </Button>
                )}
              <Button
                variant="ghost"
                className={menuItem}
                onClick={() => {
                  closeMenu();
                  window.open(
                    resolveArtifactOpenURL({
                      filepath: actionPath,
                      threadId,
                      isMock,
                    }),
                    "_blank",
                    "noopener,noreferrer",
                  );
                }}
              >
                <SquareArrowOutUpRightIcon /> {t.common.openInNewWindow}
              </Button>
              {isSkillFile && canInstallSkill && (
                <Button
                  variant="ghost"
                  className={menuItem}
                  disabled={
                    isInstalling ||
                    env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true"
                  }
                  onClick={() => {
                    closeMenu();
                    void handleInstallSkill();
                  }}
                >
                  {isInstalling ? <LoaderIcon /> : <PackageIcon />}{" "}
                  {t.common.install}
                </Button>
              )}
              {artifactOptions.length > 0 && (
                <Select
                  value={filepath}
                  onValueChange={(nextFilepath) => {
                    if (!confirmDiscard()) return;
                    if (isDirty) discardDraft();
                    closeWorkspaceDialogThen(closeMenu, () =>
                      select(nextFilepath),
                    );
                  }}
                >
                  <SelectTrigger
                    aria-label={copy.selectFile}
                    className="w-full min-w-0"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent className="max-w-[calc(100vw-2rem)] wrap-anywhere">
                    <SelectGroup>
                      {artifactOptions.map((option) => (
                        <SelectItem key={option} value={option}>
                          {getFileName(option)}
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  </SelectContent>
                </Select>
              )}
            </>
          )}
        >
          {contentPanel}
        </ReturnedFileActions>
      )}
    </Artifact>
  );
}

function useThrottledValue(
  value: string,
  intervalMs: number,
  resetKey: string,
) {
  const [throttledValue, setThrottledValue] = useState(value);
  const latestValueRef = useRef(value);
  const lastFlushAtRef = useRef(0);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const resetKeyRef = useRef(resetKey);

  useEffect(() => {
    latestValueRef.current = value;

    if (resetKeyRef.current !== resetKey) {
      resetKeyRef.current = resetKey;
      if (timeoutRef.current) {
        clearTimeout(timeoutRef.current);
        timeoutRef.current = null;
      }
      lastFlushAtRef.current = Date.now();
      setThrottledValue(value);
      return;
    }

    if (intervalMs <= 0) {
      if (timeoutRef.current) {
        clearTimeout(timeoutRef.current);
        timeoutRef.current = null;
      }
      lastFlushAtRef.current = Date.now();
      setThrottledValue(value);
      return;
    }

    const now = Date.now();
    const elapsed = now - lastFlushAtRef.current;
    if (lastFlushAtRef.current === 0 || elapsed >= intervalMs) {
      if (timeoutRef.current) {
        clearTimeout(timeoutRef.current);
        timeoutRef.current = null;
      }
      lastFlushAtRef.current = now;
      setThrottledValue(value);
      return;
    }

    if (timeoutRef.current) {
      return;
    }

    timeoutRef.current = setTimeout(() => {
      timeoutRef.current = null;
      lastFlushAtRef.current = Date.now();
      setThrottledValue(latestValueRef.current);
    }, intervalMs - elapsed);
  }, [intervalMs, resetKey, value]);

  useEffect(() => {
    return () => {
      if (timeoutRef.current) {
        clearTimeout(timeoutRef.current);
      }
    };
  }, []);

  return intervalMs <= 0 || resetKeyRef.current !== resetKey
    ? value
    : throttledValue;
}
