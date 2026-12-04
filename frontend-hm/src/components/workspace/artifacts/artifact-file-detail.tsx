import { useQueryClient } from "@tanstack/react-query";
import {
  Code2Icon,
  CopyIcon,
  DownloadIcon,
  EyeIcon,
  FolderPlusIcon,
  LoaderIcon,
  PackageIcon,
  PencilIcon,
  PencilOffIcon,
  RotateCcwIcon,
  SaveIcon,
  SquareArrowOutUpRightIcon,
  XIcon,
  UsersIcon,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import {
  Artifact,
  ArtifactAction,
  ArtifactActions,
  ArtifactContent,
  ArtifactHeader,
  ArtifactTitle,
} from "@/components/ai-elements/artifact";
import { Button } from "@/components/ui/button";
import { Select, SelectItem } from "@/components/ui/select";
import {
  SelectContent,
  SelectGroup,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { CodeEditor } from "@/components/workspace/code-editor";
import { hasCeiling } from "@/core/agent-instances/presentation";
import {
  isArtifactViewPath,
  isArtifactViewRevision,
  parseArtifactView,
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
import { getArtifactViewState } from "@/core/artifacts/preview";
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
import { canKeepInMyFiles, useSaveToMyFiles } from "@/core/files";
import { useI18n } from "@/core/i18n/hooks";
import { findToolCallResult } from "@/core/messages/utils";
import { canPublishToShared, useShareWithEveryone } from "@/core/shared";
import { installSkill, SkillRequestError } from "@/core/skills/api";
import {
  canBrowserPreviewFile,
  checkCodeFile,
  getFileName,
} from "@/core/utils/files";
import { env } from "@/env";
import { cn } from "@/lib/utils";

import { useThread } from "../messages/context";
import { Tooltip } from "../tooltip";

import {
  ArtifactDownloadFallback,
  ArtifactFilePreview,
  ArtifactPreviewError,
  formatArtifactBytes,
} from "./artifact-file-preview";
import { ArtifactView } from "./artifact-view";
import { useArtifacts } from "./context";
import { PluginArtifactPresentation } from "./plugin-artifact-presentation";
import { useArtifactSelection } from "./use-artifact-selection";

const WRITE_FILE_PREVIEW_REFRESH_INTERVAL_MS = 3000;

export function ArtifactFileDetail({
  className,
  filepath: filepathFromProps,
  threadId,
}: {
  className?: string;
  filepath: string;
  threadId: string;
}) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const { localSkillManagement: canInstallSkill } = useCustomerAdministration();
  const {
    artifacts,
    setOpen,
    select,
    drafts,
    setDrafts,
    editingPath,
    setEditingPath,
  } = useArtifacts();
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
  const isViewFile = !isWriteFile && isArtifactViewPath(filepath);
  const presentedPaths = useMemo(
    () => recordedPresentedPaths(thread.messages ?? []),
    [thread.messages],
  );
  const { sourceView } = useSourceView({
    filepath,
    presented: presentedPaths,
    threadId,
    enabled: !isWriteFile && !isViewFile && !thread.isThreadLoading,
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
  const view = useMemo(
    () =>
      isViewFile &&
      !truncated &&
      content !== undefined &&
      isArtifactViewRevision(sha256)
        ? parseArtifactView(content)
        : null,
    [isViewFile, truncated, content, sha256],
  );
  const isViewPreview =
    isViewFile && !truncated && (content === undefined || view !== null);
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
    (content === undefined || isArtifactViewRevision(sha256)),
  );
  const isSupportPreview =
    language === "html" ||
    language === "markdown" ||
    isViewPreview ||
    isPluginPreview ||
    Boolean(sourceView);
  const artifactViewState = getArtifactViewState({
    filepath: filepathFromProps,
    isSupportPreview,
    toolResult,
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
    // Inactive view documents are query data, not an accumulating draft cache.
    if ((isViewFile || installation) && !isEditing && !isDirty) return;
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
    isViewFile,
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

  // Keeping is for what the conversation was given and what it made; the
  // demo thread has nowhere to keep them.
  const myFiles = useSaveToMyFiles(threadId);
  const canKeep = !isWriteFile && !isMock && canKeepInMyFiles(filepath);
  // Sharing reaches one place further than keeping: a file already in the
  // person's own files can be handed to everyone from here too.
  const everyone = useShareWithEveryone(threadId);
  const canShare = !isWriteFile && !isMock && canPublishToShared(filepath);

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
        toast.error(t.settings.skills.installAdminRequired);
      } else {
        toast.error("Failed to install skill");
      }
    } finally {
      setIsInstalling(false);
    }
  }, [threadId, filepath, isInstalling, t]);
  return (
    <Artifact className={cn("@container/artifact", className)}>
      <ArtifactHeader className="shrink-0 flex-wrap gap-x-2 gap-y-1 px-2 @lg/artifact:grid @lg/artifact:grid-cols-[minmax(0,1fr)_auto_auto]">
        <div className="flex max-w-full min-w-0 basis-full items-center gap-2">
          <ArtifactTitle className="max-w-full min-w-0">
            {isWriteFile ? (
              <div className="px-2 wrap-anywhere" title={getFileName(filepath)}>
                {getFileName(filepath)}
              </div>
            ) : (
              <Select
                value={filepath}
                onValueChange={(nextFilepath) => {
                  if (confirmDiscard()) {
                    if (isDirty) {
                      discardDraft();
                    }
                    select(nextFilepath);
                  }
                }}
              >
                <SelectTrigger
                  title={getFileName(filepath)}
                  className="max-w-full border-none bg-transparent! shadow-none select-none focus:outline-0 active:outline-0 *:data-[slot=select-value]:block *:data-[slot=select-value]:truncate"
                >
                  <SelectValue placeholder="Select a file" />
                </SelectTrigger>
                <SelectContent className="max-w-[calc(100vw-2rem)] wrap-anywhere select-none">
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
          </ArtifactTitle>
        </div>
        <div className="flex max-w-full flex-wrap items-center gap-2 empty:hidden">
          {isCodeFile &&
            artifactViewState.canPreview &&
            (!truncated || sourceView) && (
              <ToggleGroup
                type="single"
                variant="outline"
                size="sm"
                value={viewMode}
                onValueChange={(value) => {
                  if (value) {
                    if (value === "code" && projected) loadFullContent();
                    setViewMode(value as "code" | "preview");
                    setManualViewMode({
                      filepath,
                      threadId,
                      mode: value as "code" | "preview",
                    });
                  }
                }}
              >
                <ToggleGroupItem
                  value="code"
                  aria-label={t.artifactPreview.viewSource}
                >
                  <Code2Icon />
                </ToggleGroupItem>
                <ToggleGroupItem value="preview" aria-label={t.common.preview}>
                  <EyeIcon />
                </ToggleGroupItem>
              </ToggleGroup>
            )}
          {(isSaving || isDirty || activeDraft.conflict) && (
            <span
              className={cn(
                "text-muted-foreground max-w-32 truncate text-xs",
                activeDraft.conflict && "text-destructive",
              )}
              aria-live="polite"
            >
              {isSaving
                ? t.artifactEditing.saving
                : activeDraft.conflict
                  ? t.artifactEditing.conflictShort
                  : t.artifactEditing.unsaved}
            </span>
          )}
        </div>
        <div className="ml-auto min-w-0 @lg/artifact:col-start-3">
          <ArtifactActions className="flex-wrap justify-end">
            {canEdit && !isEditing && (
              <ArtifactAction
                icon={PencilIcon}
                label={t.common.edit}
                tooltip={t.common.edit}
                disabled={thread.isLoading}
                onClick={() => {
                  if (projected) loadFullContent();
                  setViewMode("code");
                  setEditingPath(filepath);
                }}
              />
            )}
            {canEdit && isEditing && (
              <>
                <ArtifactAction
                  className={cn(
                    isDirty && !activeDraft.conflict && "text-primary",
                  )}
                  icon={isSaving ? LoaderIcon : SaveIcon}
                  label={t.common.save}
                  tooltip={
                    thread.isLoading
                      ? t.artifactEditing.runInProgress
                      : activeDraft.conflict
                        ? t.artifactEditing.conflict
                        : t.common.save
                  }
                  disabled={
                    !isDirty ||
                    isSaving ||
                    thread.isLoading ||
                    activeDraft.conflict
                  }
                  onClick={() => void handleSave()}
                />
                <ArtifactAction
                  icon={PencilOffIcon}
                  label={t.artifactEditing.exit}
                  tooltip={t.artifactEditing.exit}
                  disabled={isSaving}
                  onClick={() => setEditingPath(null)}
                />
                <ArtifactAction
                  icon={RotateCcwIcon}
                  label={t.artifactEditing.discard}
                  tooltip={t.artifactEditing.discard}
                  disabled={isSaving}
                  onClick={() => {
                    if (confirmDiscard()) {
                      discardDraft();
                    }
                  }}
                />
              </>
            )}
            {!isEditing &&
              !isWriteFile &&
              filepath.endsWith(".skill") &&
              canInstallSkill && (
                <Tooltip content={t.toolCalls.skillInstallTooltip}>
                  <ArtifactAction
                    icon={isInstalling ? LoaderIcon : PackageIcon}
                    label={t.common.install}
                    tooltip={t.common.install}
                    disabled={
                      isInstalling ||
                      env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true"
                    }
                    onClick={handleInstallSkill}
                  />
                </Tooltip>
              )}
            {!isEditing && !isWriteFile && (
              <ArtifactAction
                icon={SquareArrowOutUpRightIcon}
                label={t.common.openInNewWindow}
                tooltip={t.common.openInNewWindow}
                onClick={() => {
                  const w = window.open(
                    resolveArtifactOpenURL({ filepath, threadId, isMock }),
                    "_blank",
                    "noopener,noreferrer",
                  );
                  if (w) w.opener = null;
                }}
              />
            )}
            {!isEditing && isCodeFile && (
              <ArtifactAction
                icon={CopyIcon}
                label={t.clipboard.copyToClipboard}
                disabled={!content || truncated}
                onClick={() => {
                  void (async () => {
                    const copyContent = projected
                      ? (
                          await loadArtifactContent({
                            filepath,
                            threadId,
                            isMock,
                            full: true,
                          })
                        ).content
                      : (editorContent ?? "");
                    const didCopy = await writeTextToClipboard(copyContent);
                    if (!didCopy) {
                      toast.error(t.clipboard.failedToCopyToClipboard);
                      return;
                    }

                    toast.success(t.clipboard.copiedToClipboard);
                  })().catch(() => {
                    toast.error(t.clipboard.failedToCopyToClipboard);
                  });
                }}
                tooltip={t.clipboard.copyToClipboard}
              />
            )}
            {!isEditing && canKeep && (
              <ArtifactAction
                icon={myFiles.isPending ? LoaderIcon : FolderPlusIcon}
                label={t.files.saveToMyFiles}
                tooltip={
                  myFiles.available === false
                    ? myFiles.unavailableTooltip
                    : t.files.saveToMyFiles
                }
                disabled={
                  myFiles.isPending ||
                  myFiles.available === false ||
                  !isFileFilingReady(pluginQuery)
                }
                onClick={() =>
                  void myFiles.save(
                    [filepath],
                    installedFileCollection(pluginQuery.data ?? [], {
                      filepath,
                      destination: "my-files",
                      presented: presentedPaths,
                    }),
                  )
                }
              />
            )}
            {!isEditing && canShare && (
              <ArtifactAction
                icon={everyone.isPending ? LoaderIcon : UsersIcon}
                label={t.shared.shareWithEveryone}
                // The tooltip answers what the label cannot: who "everyone" is.
                tooltip={
                  everyone.available === false
                    ? everyone.unavailableTooltip
                    : t.shared.description
                }
                disabled={
                  everyone.isPending ||
                  everyone.available === false ||
                  !isFileFilingReady(pluginQuery)
                }
                onClick={() =>
                  void everyone.share(
                    [filepath],
                    installedFileCollection(pluginQuery.data ?? [], {
                      filepath,
                      destination: "shared",
                      presented: presentedPaths,
                    }),
                  )
                }
              />
            )}
            {!isEditing && !isWriteFile && (
              <ArtifactAction
                icon={DownloadIcon}
                label={t.common.download}
                tooltip={t.common.download}
                onClick={() => {
                  const w = window.open(
                    urlOfArtifact({
                      filepath,
                      threadId,
                      download: true,
                      isMock,
                    }),
                    "_blank",
                    "noopener,noreferrer",
                  );
                  if (w) w.opener = null;
                }}
              />
            )}
            <ArtifactAction
              icon={XIcon}
              label={t.common.close}
              onClick={() => {
                if (
                  !hasUnsavedDrafts ||
                  window.confirm(t.artifactEditing.discardChanges)
                ) {
                  setDrafts({});
                  setEditingPath(null);
                  setOpen(false);
                }
              }}
              tooltip={t.common.close}
            />
          </ArtifactActions>
        </div>
      </ArtifactHeader>
      <ArtifactContent className="flex flex-col p-0">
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
          {isViewFile &&
            !error &&
            !isLoading &&
            (truncated || view === null) && (
              <p
                role="status"
                className="border-border text-muted-foreground border-b px-4 py-2 text-sm"
              >
                {t.artifactViews.unsupported}
              </p>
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
          {view !== null &&
            !error &&
            effectiveViewMode === "preview" &&
            !isLoading && (
              <ArtifactView
                view={view}
                filepath={filepath}
                threadId={threadId}
                revision={sha256}
                viewerId={user?.id}
                artifacts={presentedPaths}
                presentedKnown={!thread.isThreadLoading}
                runSettled={!thread.isLoading}
                isMock={isMock}
              />
            )}
          {sourceView && !error && effectiveViewMode === "preview" && (
            <ArtifactView
              view={sourceView.view}
              filepath={sourceView.filepath}
              threadId={threadId}
              revision={sourceView.revision}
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
          {isCodeFile &&
            !error &&
            truncated &&
            effectiveViewMode === "code" && (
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
