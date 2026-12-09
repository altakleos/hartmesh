"use client";

import type { Message } from "@langchain/langgraph-sdk";
import {
  CheckIcon,
  GraduationCapIcon,
  LightbulbIcon,
  MessageSquareTextIcon,
  PaperclipIcon,
  RocketIcon,
  Trash2Icon,
  XIcon,
  ZapIcon,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { toast } from "sonner";

import { ConversationEmptyState } from "@/components/ai-elements/conversation";
import {
  PromptInput,
  PromptInputActionMenu,
  PromptInputActionMenuContent,
  PromptInputActionMenuItem,
  PromptInputActionMenuTrigger,
  PromptInputAttachment,
  PromptInputAttachments,
  PromptInputBody,
  PromptInputButton,
  PromptInputFooter,
  PromptInputHeader,
  PromptInputProvider,
  PromptInputSubmit,
  PromptInputTextarea,
  PromptInputTools,
  usePromptInputAttachments,
  type PromptInputMessage,
} from "@/components/ai-elements/prompt-input";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenuGroup,
  DropdownMenuLabel,
} from "@/components/ui/dropdown-menu";
import { useConversationSharing } from "@/core/artifacts/conversation-sharing";
import {
  isArtifactRewriteClarification,
  type ArtifactSelectionEdit,
} from "@/core/artifacts/selection";
import { useAuth } from "@/core/auth/AuthProvider";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import {
  buildHumanInputResponseText,
  type HumanInputRequest,
  type HumanInputResponse,
} from "@/core/messages/human-input";
import { useModels } from "@/core/models/hooks";
import { selectAvailableModel } from "@/core/models/selection";
import type { Model } from "@/core/models/types";
import { useLocalSettings } from "@/core/settings";
import {
  buildParentConversationContext,
  buildReferenceMessageMetadata,
  buildSidecarContextPrompt,
  isSameSidecarContext,
} from "@/core/sidecar";
import { createSidecarThread } from "@/core/sidecar/api";
import {
  useDeleteThread,
  useThreadStream,
  type ThreadStreamOptions,
} from "@/core/threads/hooks";
import {
  offersReasoningMode,
  reasoningEffortForMode,
  resolveChatMode,
  type ModelModeSupport,
} from "@/core/threads/run-context";
import {
  formatUploadSize,
  useUploadLimits,
  validateUploadLimits,
  type UploadLimits,
  type UploadLimitViolation,
} from "@/core/uploads";
import { env } from "@/env";
import { cn } from "@/lib/utils";

import {
  ModelSelector,
  ModelSelectorContent,
  ModelSelectorInput,
  ModelSelectorItem,
  ModelSelectorList,
  ModelSelectorName,
  ModelSelectorTrigger,
} from "../../ai-elements/model-selector";
import { MessageList, MESSAGE_LIST_DEFAULT_PADDING_BOTTOM } from "../messages";
import { useThread as useParentThread } from "../messages/context";
import { ModeHoverGuide } from "../mode-hover-guide";
import { Tooltip } from "../tooltip";

import { ArtifactRewriteReview } from "./artifact-rewrite-review";
import { type SidecarReference, useSidecar } from "./context";
import { ReferenceAttachmentSummary } from "./reference-attachments";

function buildHiddenSidecarContextMessage({
  prompt,
  parentThreadId,
}: {
  prompt: string;
  parentThreadId: string;
}): Message {
  return {
    type: "human",
    content: [{ type: "text", text: prompt }],
    additional_kwargs: {
      hide_from_ui: true,
      sidecar_context: true,
      parent_thread_id: parentThreadId,
    },
  } as Message;
}

type SidecarInputMode = NonNullable<ThreadStreamOptions["context"]["mode"]>;

function promptMessageFiles(message: PromptInputMessage) {
  return message.files.flatMap((file) =>
    file.file instanceof File ? [file.file] : [],
  );
}

export function SidecarPanel({ className }: { className?: string }) {
  const { t } = useI18n();
  const { user } = useAuth();
  const sidecar = useSidecar();
  const currentSidecar = useRef(sidecar);
  useLayoutEffect(() => {
    currentSidecar.current = sidecar;
  }, [sidecar]);
  const { thread: parentThread } = useParentThread();
  const [localSettings] = useLocalSettings();
  const {
    models,
    tokenUsageEnabled,
    hasLoadedModels,
    error: modelsError,
    isFetching: modelsFetching,
    refetch: reloadModels,
  } = useModels();
  const [modelDialogOpen, setModelDialogOpen] = useState(false);
  const [creatingThread, setCreatingThread] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const { mutateAsync: deleteThread, isPending: isDeleting } =
    useDeleteThread();
  const deleteLifetime = useFileActionLifetime();
  const deleteInFlight = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const canSend = useCallback(
    (parentId: string, edit: ArtifactSelectionEdit | null) => {
      const current = currentSidecar.current;
      return (
        mounted.current &&
        deleteLifetime.active &&
        current.parentThreadId === parentId &&
        (!edit || (current.open && current.artifactEdit?.id === edit.id))
      );
    },
    [deleteLifetime],
  );
  const [queuedSubmit, setQueuedSubmit] = useState<{
    parentId: string;
    targetId: string;
    message: PromptInputMessage;
    references: SidecarReference[];
    artifactEdit: ArtifactSelectionEdit | null;
    onSent: () => void;
  } | null>(null);
  useConversationSharing(
    sidecar.sidecarThreadId ?? "",
    sidecar.open && !!sidecar.sidecarThreadId && !sidecar.isMock,
  );
  const { data: uploadLimits } = useUploadLimits(
    sidecar.sidecarThreadId ?? sidecar.parentThreadId,
  );

  const selectedModel = useMemo(
    () => selectAvailableModel(models, sidecar.context.model_name),
    [models, sidecar.context.model_name],
  );
  const modelSubmitError = selectedModel
    ? null
    : hasLoadedModels
      ? t.inputBox.modelsUnavailable
      : modelsError
        ? t.inputBox.modelsLoadFailed
        : t.inputBox.modelsLoading;

  const {
    thread,
    sendMessage,
    isUploading,
    isHistoryLoading,
    hasMoreHistory,
    loadMoreHistory,
  } = useThreadStream({
    replyInInterface: true,
    firstReplyAccount: user?.id,
    threadId: sidecar.sidecarThreadId ?? undefined,
    displayThreadId: sidecar.sidecarThreadId ?? undefined,
    context: sidecar.context,
    isMock: sidecar.isMock,
    hiddenFromThreadLists: true,
    onStart: (createdThreadId) => {
      sidecar.setSidecarThreadId(createdThreadId);
    },
  });

  const referenceCountLabel = useMemo(() => {
    const count = sidecar.activeReferences.length;
    const template =
      count === 1
        ? t.sidecar.selectedTextFragment
        : t.sidecar.selectedTextFragments;
    return template.replace("{count}", String(count));
  }, [
    sidecar.activeReferences.length,
    t.sidecar.selectedTextFragment,
    t.sidecar.selectedTextFragments,
  ]);

  const hasPendingReferences = sidecar.activeReferences.length > 0;
  const hasSidecarThread = Boolean(sidecar.sidecarThreadId);
  const tokenUsageInlineMode = tokenUsageEnabled
    ? localSettings.tokenUsage.inlineMode
    : "off";
  const disabled =
    (!hasSidecarThread && !hasPendingReferences) ||
    thread.isLoading ||
    creatingThread ||
    Boolean(queuedSubmit) ||
    isUploading ||
    (hasSidecarThread && isHistoryLoading) ||
    (sidecar.isMock ?? false) ||
    env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true";

  useEffect(() => {
    if (models.length === 0) {
      return;
    }

    const currentModel = models.find(
      (model) => model.name === sidecar.context.model_name,
    );
    const fallbackModel = currentModel ?? models[0]!;
    const nextModelName = fallbackModel.name;
    const nextMode = resolveChatMode(sidecar.context.mode, fallbackModel);
    const modeChanged = sidecar.context.mode !== nextMode;

    if (sidecar.context.model_name === nextModelName && !modeChanged) {
      return;
    }

    sidecar.setContext({
      ...sidecar.context,
      model_name: nextModelName,
      mode: nextMode,
      reasoning_effort: modeChanged
        ? reasoningEffortForMode(nextMode)
        : sidecar.context.reasoning_effort,
    });
  }, [models, sidecar]);

  const reportUploadLimitViolations = useCallback(
    (violations: UploadLimitViolation[]) => {
      for (const violation of violations) {
        if (violation.code === "max_file_size") {
          toast.error(
            t.uploads.filesTooLarge(
              violation.files.map((file) => file.name).join(", "),
              formatUploadSize(violation.limit),
            ),
          );
        } else if (violation.code === "max_files") {
          toast.error(
            t.uploads.tooManyFiles(violation.files.length, violation.limit),
          );
        } else {
          toast.error(
            t.uploads.totalSizeTooLarge(
              violation.files.length,
              formatUploadSize(violation.limit),
            ),
          );
        }
      }
    },
    [t.uploads],
  );

  const handleModelSelect = useCallback(
    (modelName: string) => {
      const model = models.find((candidate) => candidate.name === modelName);
      if (!model) {
        return;
      }
      const nextMode = resolveChatMode(sidecar.context.mode, model);
      const modeChanged = sidecar.context.mode !== nextMode;
      sidecar.setContext({
        ...sidecar.context,
        model_name: modelName,
        mode: nextMode,
        reasoning_effort: modeChanged
          ? reasoningEffortForMode(nextMode)
          : sidecar.context.reasoning_effort,
      });
      setModelDialogOpen(false);
    },
    [models, sidecar],
  );

  const handleModeSelect = useCallback(
    (mode: SidecarInputMode) => {
      const nextMode = resolveChatMode(mode, selectedModel);
      sidecar.setContext({
        ...sidecar.context,
        mode: nextMode,
        reasoning_effort: reasoningEffortForMode(nextMode),
      });
    },
    [sidecar, selectedModel],
  );

  const ensureSidecarThread = useCallback(
    async (
      references: SidecarReference[],
      edit: ArtifactSelectionEdit | null,
    ) => {
      if (sidecar.sidecarThreadId) {
        return sidecar.sidecarThreadId;
      }
      const restoredThreadId = await sidecar.restoreSidecarThread();
      if (!canSend(sidecar.parentThreadId, edit)) return null;
      if (restoredThreadId) {
        return restoredThreadId;
      }
      if (references.length === 0) {
        throw new Error(t.sidecar.noContext);
      }
      setCreatingThread(true);
      try {
        const created = await createSidecarThread({
          parentThreadId: sidecar.parentThreadId,
          context: references.map((reference) => reference.context),
        });
        const activeId = currentSidecar.current.sidecarThreadId;
        if (
          !canSend(sidecar.parentThreadId, null) ||
          (activeId && activeId !== created.thread_id)
        )
          return null;
        sidecar.setSidecarThreadId(created.thread_id);
        return created.thread_id;
      } finally {
        setCreatingThread(false);
      }
    },
    [sidecar, canSend, t.sidecar.noContext],
  );

  const submitToSidecarThread = useCallback(
    async (
      threadId: string,
      message: PromptInputMessage,
      references: SidecarReference[],
      artifactEdit: ArtifactSelectionEdit | null,
      onSent?: () => void,
      additionalKwargs?: Record<string, unknown>,
    ) => {
      if (
        !canSend(sidecar.parentThreadId, artifactEdit) ||
        currentSidecar.current.sidecarThreadId !== threadId
      )
        return;
      if (modelSubmitError || !selectedModel)
        throw new Error(modelSubmitError ?? t.inputBox.modelsUnavailable);
      const referencedContexts = references.map(
        (reference) => reference.context,
      );
      const contexts = artifactEdit
        ? [
            artifactEdit.context,
            ...referencedContexts.filter(
              (context) => !isSameSidecarContext(context, artifactEdit.context),
            ),
          ]
        : referencedContexts;
      const parentConversation = buildParentConversationContext(
        parentThread.messages,
      );
      let hiddenContextPrompt =
        contexts.length > 0 || parentConversation.length > 0
          ? buildSidecarContextPrompt(contexts, { parentConversation })
          : null;
      if (artifactEdit) {
        hiddenContextPrompt = `${hiddenContextPrompt ?? ""}\n\nRewrite only the first referenced passage (the artifact selection) according to the user's request. Other references provide context. Return the replacement text itself, without explanations or an enclosing code fence. Preserve surrounding Markdown structure when relevant. The user will review the replacement and apply it to the original file's draft; do not write or recreate that file in this side chat.`;
      }
      await sendMessage(threadId, message, undefined, {
        modelContext: {
          model_name: selectedModel.name,
          mode: resolveChatMode(sidecar.context.mode, selectedModel),
          reasoning_effort: sidecar.context.reasoning_effort,
        },
        additionalInputMessages: hiddenContextPrompt
          ? [
              buildHiddenSidecarContextMessage({
                prompt: hiddenContextPrompt,
                parentThreadId: sidecar.parentThreadId,
              }),
            ]
          : [],
        additionalKwargs: {
          sidecar_visible_message: true,
          ...(artifactEdit ? { artifact_selection_edit: artifactEdit.id } : {}),
          ...(contexts.length > 0
            ? buildReferenceMessageMetadata(contexts)
            : {}),
          ...additionalKwargs,
        },
        onSent,
      });
    },
    [
      parentThread.messages,
      canSend,
      sendMessage,
      sidecar.parentThreadId,
      sidecar.context,
      selectedModel,
      modelSubmitError,
      t.inputBox.modelsUnavailable,
    ],
  );

  const handleSubmitHumanInput = useCallback(
    async (request: HumanInputRequest, response: HumanInputResponse) => {
      if (!sidecar.sidecarThreadId) {
        return false;
      }

      let sent = false;
      const pendingReferences = [...sidecar.activeReferences];
      const edit = sidecar.artifactEdit;
      await submitToSidecarThread(
        sidecar.sidecarThreadId,
        {
          text: buildHumanInputResponseText(request, response),
          files: [],
        },
        pendingReferences,
        edit &&
          isArtifactRewriteClarification(
            thread.messages,
            edit.id,
            request.request_id,
          )
          ? edit
          : null,
        () => {
          sent = true;
          if (pendingReferences.length > 0) {
            sidecar.clearActiveReferences();
          }
        },
        {
          hide_from_ui: true,
          human_input_response: response,
        },
      );
      return sent;
    },
    [sidecar, submitToSidecarThread, thread.messages],
  );

  useEffect(() => {
    if (!queuedSubmit) return;
    if (
      !canSend(queuedSubmit.parentId, queuedSubmit.artifactEdit) ||
      (sidecar.sidecarThreadId !== null &&
        sidecar.sidecarThreadId !== queuedSubmit.targetId)
    ) {
      setQueuedSubmit(null);
      return;
    }
    if (!sidecar.sidecarThreadId || thread.isLoading || modelSubmitError)
      return;

    const nextSubmit = queuedSubmit;
    setQueuedSubmit(null);
    void submitToSidecarThread(
      sidecar.sidecarThreadId,
      nextSubmit.message,
      nextSubmit.references,
      nextSubmit.artifactEdit,
      nextSubmit.onSent,
    ).catch((error) => {
      toast.error(
        error instanceof Error ? error.message : t.sidecar.sendFailed,
      );
    });
  }, [
    queuedSubmit,
    canSend,
    modelSubmitError,
    sidecar,
    sidecar.sidecarThreadId,
    submitToSidecarThread,
    t.sidecar.sendFailed,
    thread.isLoading,
  ]);

  const handleSubmit = useCallback(
    async (message: PromptInputMessage, event: FormEvent<HTMLFormElement>) => {
      const text = message.text.trim();
      const files = promptMessageFiles(message);
      if ((!text && message.files.length === 0) || disabled) {
        return;
      }
      if (modelSubmitError) {
        toast.error(modelSubmitError);
        return Promise.reject(new Error("No available model"));
      }
      const uploadValidation = validateUploadLimits([], files, uploadLimits);
      if (uploadValidation.violations.length > 0) {
        reportUploadLimitViolations(uploadValidation.violations);
        return Promise.reject(new Error("Attachment limits exceeded."));
      }

      const pendingReferences = [...sidecar.activeReferences];
      const edit = sidecar.artifactEdit;
      const submitter = (event.nativeEvent as SubmitEvent).submitter;
      const artifactEdit =
        submitter?.getAttribute("value") === "rewrite" ? edit : null;
      const onSent = () => {
        if (pendingReferences.length > 0) sidecar.clearActiveReferences();
        if (edit && !artifactEdit) sidecar.clearArtifactEdit(edit.id);
      };
      try {
        if (!sidecar.sidecarThreadId) {
          const targetId = await ensureSidecarThread(
            pendingReferences,
            artifactEdit,
          );
          if (!targetId || !canSend(sidecar.parentThreadId, artifactEdit))
            return;
          setQueuedSubmit({
            targetId,
            parentId: sidecar.parentThreadId,
            message,
            references: pendingReferences,
            artifactEdit,
            onSent,
          });
          return;
        }

        await submitToSidecarThread(
          sidecar.sidecarThreadId,
          message,
          pendingReferences,
          artifactEdit,
          onSent,
        );
      } catch (error) {
        toast.error(
          error instanceof Error ? error.message : t.sidecar.sendFailed,
        );
      }
    },
    [
      disabled,
      canSend,
      modelSubmitError,
      ensureSidecarThread,
      reportUploadLimitViolations,
      sidecar,
      submitToSidecarThread,
      t.sidecar.sendFailed,
      uploadLimits,
    ],
  );

  const clearSelectedReferences = useCallback(() => {
    sidecar.clearArtifactEdit();
    sidecar.clearActiveReferences();
  }, [sidecar]);

  const discardDraftAndClose = useCallback(() => {
    clearSelectedReferences();
    sidecar.setSidecarThreadId(null);
    sidecar.close();
  }, [clearSelectedReferences, sidecar]);

  const handleDelete = useCallback(async () => {
    if (deleteInFlight.current || !deleteLifetime.active) return;
    const threadId = sidecar.sidecarThreadId;
    // Guard: the trash button only opens this dialog once a thread exists, so a
    // missing id here means the draft was cleared underneath us — just close.
    if (!threadId) {
      discardDraftAndClose();
      setDeleteDialogOpen(false);
      return;
    }
    deleteInFlight.current = true;
    try {
      await deleteThread({ threadId });
      if (!mounted.current || !deleteLifetime.active) return;
      discardDraftAndClose();
      setDeleteDialogOpen(false);
      toast.success(t.sidecar.deleteSuccess);
    } catch (error) {
      if (!mounted.current || !deleteLifetime.active) return;
      toast.error(
        error instanceof Error ? error.message : t.sidecar.deleteFailed,
      );
    } finally {
      deleteInFlight.current = false;
    }
  }, [
    deleteLifetime,
    deleteThread,
    discardDraftAndClose,
    sidecar.sidecarThreadId,
    t.sidecar.deleteFailed,
    t.sidecar.deleteSuccess,
  ]);

  return (
    <div
      className={cn("flex size-full min-h-0 flex-col", className)}
      data-testid="sidecar-panel"
    >
      <header className="border-border/70 flex h-12 shrink-0 items-center gap-2 border-b px-3">
        <MessageSquareTextIcon className="text-muted-foreground size-4" />
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-medium">{t.sidecar.title}</div>
          <div className="text-muted-foreground truncate text-xs">
            {sidecar.activeReferences.length > 0
              ? referenceCountLabel
              : sidecar.sidecarThreadId
                ? t.sidecar.continuing
                : t.sidecar.noContext}
          </div>
        </div>
        {hasSidecarThread && (
          <Tooltip content={t.sidecar.delete}>
            <Button
              aria-label={t.sidecar.delete}
              className="text-muted-foreground hover:text-destructive"
              data-testid="sidecar-delete-button"
              size="icon-sm"
              variant="ghost"
              onClick={() => setDeleteDialogOpen(true)}
            >
              <Trash2Icon />
            </Button>
          </Tooltip>
        )}
        <Tooltip content={t.common.close}>
          <Button
            aria-label={t.common.close}
            className="text-muted-foreground hover:text-foreground"
            data-testid="sidecar-close-button"
            size="icon-sm"
            variant="ghost"
            onClick={() =>
              hasSidecarThread ? sidecar.close() : discardDraftAndClose()
            }
          >
            <XIcon />
          </Button>
        </Tooltip>
      </header>

      <div className="min-h-0 flex-1">
        {sidecar.sidecarThreadId ? (
          <MessageList
            className="size-full"
            testId="sidecar-message-list"
            threadId={sidecar.sidecarThreadId}
            thread={thread}
            paddingBottom={MESSAGE_LIST_DEFAULT_PADDING_BOTTOM / 2}
            hasMoreHistory={hasMoreHistory}
            loadMoreHistory={loadMoreHistory}
            isHistoryLoading={isHistoryLoading}
            tokenUsageInlineMode={tokenUsageInlineMode}
            sidecarSurface
            initialScroll="instant"
            resizeScroll="instant"
            onSubmitHumanInput={
              sidecar.isMock || env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true"
                ? undefined
                : handleSubmitHumanInput
            }
          />
        ) : (
          <ConversationEmptyState
            icon={<MessageSquareTextIcon className="size-5" />}
            title={t.sidecar.emptyTitle}
            description={t.sidecar.emptyDescription}
          />
        )}
      </div>

      {sidecar.artifactEdit && (
        <ArtifactRewriteReview
          key={sidecar.artifactEdit.id}
          edit={sidecar.artifactEdit}
          messages={thread.messages}
          disabled={disabled || !!thread.error || parentThread.isLoading}
          onCancel={() => sidecar.clearArtifactEdit()}
        />
      )}
      <div className="bg-background/95 shrink-0 px-3 pt-3 pb-4 sm:px-4">
        {modelSubmitError && (
          <div
            role="status"
            className="text-muted-foreground mb-2 text-sm"
            data-testid="sidecar-model-availability"
          >
            {modelSubmitError}
            {modelsError && (
              <button
                type="button"
                className="ml-2 underline"
                disabled={modelsFetching}
                onClick={() => void reloadModels()}
              >
                {t.inputBox.modelsRetry}
              </button>
            )}
          </div>
        )}
        <PromptInputProvider key={sidecar.parentThreadId}>
          <PromptInput
            className="bg-background/85 rounded-2xl backdrop-blur-sm *:data-[slot='input-group']:rounded-2xl"
            disabled={disabled}
            multiple
            onSubmit={handleSubmit}
          >
            <PromptInputHeader className="flex-wrap px-3 pt-3 pb-0 empty:hidden">
              <PromptInputAttachments className="contents p-0">
                {(attachment) => (
                  <div className="max-w-48">
                    <PromptInputAttachment data={attachment} />
                  </div>
                )}
              </PromptInputAttachments>
              {sidecar.activeReferences.length > 0 && (
                <ReferenceAttachmentSummary
                  references={sidecar.activeReferences}
                  testId="sidecar-reference-attachment"
                  onClear={clearSelectedReferences}
                />
              )}
            </PromptInputHeader>
            <PromptInputBody>
              <PromptInputTextarea
                className="max-h-36 min-h-16 text-sm"
                disabled={disabled}
                placeholder={t.sidecar.placeholder}
              />
            </PromptInputBody>
            <PromptInputFooter className="@container flex flex-nowrap gap-2">
              <PromptInputTools className="min-w-0 flex-1 flex-nowrap overflow-hidden">
                <SidecarAddAttachmentsButton uploadLimits={uploadLimits} />
                <SidecarModeMenu
                  context={sidecar.context}
                  model={selectedModel}
                  onModeSelect={handleModeSelect}
                />
              </PromptInputTools>
              <PromptInputTools className="min-w-0 justify-end">
                <SidecarModelSelector
                  className="max-w-40 min-w-0 sm:max-w-56 @max-[240px]:hidden"
                  context={sidecar.context}
                  models={models}
                  open={modelDialogOpen}
                  selectedModel={selectedModel}
                  onModelSelect={handleModelSelect}
                  onOpenChange={setModelDialogOpen}
                />
                <Tooltip content={t.sidecar.send}>
                  <PromptInputSubmit
                    aria-label={t.sidecar.send}
                    className="rounded-full"
                    disabled={disabled || Boolean(modelSubmitError)}
                    status={
                      thread.isLoading || creatingThread || queuedSubmit
                        ? "submitted"
                        : "ready"
                    }
                    variant="outline"
                  />
                </Tooltip>
                {sidecar.artifactEdit && (
                  <Button
                    type="submit"
                    value="rewrite"
                    size="sm"
                    disabled={disabled}
                  >
                    {t.artifactSelection.rewrite}
                  </Button>
                )}
              </PromptInputTools>
            </PromptInputFooter>
          </PromptInput>
        </PromptInputProvider>
      </div>

      <Dialog
        open={deleteDialogOpen}
        onOpenChange={(open) => {
          // While the delete is in flight the only way out is the (disabled)
          // Cancel button, so ignore overlay/Esc/close-button dismissals that
          // would otherwise hide the dialog and imply the delete was cancelled.
          if (!open && deleteInFlight.current) {
            return;
          }
          setDeleteDialogOpen(open);
        }}
      >
        <DialogContent
          showCloseButton={!isDeleting}
          onEscapeKeyDown={(event) => {
            if (deleteInFlight.current) {
              event.preventDefault();
            }
          }}
          onInteractOutside={(event) => {
            if (deleteInFlight.current) {
              event.preventDefault();
            }
          }}
        >
          <DialogHeader>
            <DialogTitle>{t.sidecar.delete}</DialogTitle>
            <DialogDescription>{t.sidecar.deleteConfirm}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => {
                if (!deleteInFlight.current) setDeleteDialogOpen(false);
              }}
              disabled={isDeleting}
            >
              {t.common.cancel}
            </Button>
            <Button
              variant="destructive"
              data-testid="sidecar-delete-confirm-button"
              onClick={() => void handleDelete()}
              disabled={isDeleting}
            >
              {isDeleting ? t.common.loading : t.common.delete}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function SidecarAddAttachmentsButton({
  uploadLimits,
}: {
  uploadLimits?: UploadLimits;
}) {
  const { t } = useI18n();
  const attachments = usePromptInputAttachments();
  const tooltipContent = uploadLimits
    ? t.uploads.limitsHint(
        uploadLimits.max_files,
        formatUploadSize(uploadLimits.max_file_size),
        formatUploadSize(uploadLimits.max_total_size),
      )
    : t.inputBox.addAttachments;

  return (
    <Tooltip content={<span className="block max-w-80">{tooltipContent}</span>}>
      <PromptInputButton
        aria-label={t.inputBox.addAttachments}
        className="px-2!"
        data-testid="sidecar-add-attachments-button"
        onClick={() => attachments.openFileDialog()}
      >
        <PaperclipIcon className="size-3" />
      </PromptInputButton>
    </Tooltip>
  );
}

function SidecarModeMenu({
  context,
  model,
  onModeSelect,
}: {
  context: ThreadStreamOptions["context"];
  model: ModelModeSupport | undefined;
  onModeSelect: (mode: SidecarInputMode) => void;
}) {
  const { t } = useI18n();
  const mode = resolveChatMode(context.mode, model);

  return (
    <PromptInputActionMenu>
      <ModeHoverGuide mode={mode}>
        <PromptInputActionMenuTrigger className="max-w-20 min-w-0 gap-1! px-2!">
          <div>
            {mode === "flash" && <ZapIcon className="size-3" />}
            {mode === "thinking" && <LightbulbIcon className="size-3" />}
            {mode === "pro" && <GraduationCapIcon className="size-3" />}
            {mode === "ultra" && (
              <RocketIcon className="size-3 text-[#dabb5e]" />
            )}
          </div>
          <div
            className={cn(
              "truncate text-xs font-normal",
              mode === "ultra" && "golden-text",
            )}
          >
            {(mode === "flash" && t.inputBox.flashMode) ||
              (mode === "thinking" && t.inputBox.reasoningMode) ||
              (mode === "pro" && t.inputBox.proMode) ||
              (mode === "ultra" && t.inputBox.ultraMode)}
          </div>
        </PromptInputActionMenuTrigger>
      </ModeHoverGuide>
      <PromptInputActionMenuContent className="w-80">
        <DropdownMenuGroup>
          <DropdownMenuLabel className="text-muted-foreground text-xs">
            {t.inputBox.mode}
          </DropdownMenuLabel>
          <PromptInputActionMenuItem
            className={cn(
              mode === "flash"
                ? "text-accent-foreground"
                : "text-muted-foreground/65",
            )}
            onSelect={() => onModeSelect("flash")}
          >
            <div className="flex flex-col gap-2">
              <div className="flex items-center gap-1 font-bold">
                <ZapIcon
                  className={cn(
                    "mr-2 size-4",
                    mode === "flash" && "text-accent-foreground",
                  )}
                />
                {t.inputBox.flashMode}
              </div>
              <div className="pl-7 text-xs">
                {t.inputBox.flashModeDescription}
              </div>
            </div>
            {mode === "flash" ? (
              <CheckIcon className="ml-auto size-4" />
            ) : (
              <div className="ml-auto size-4" />
            )}
          </PromptInputActionMenuItem>
          {offersReasoningMode(model) && (
            <PromptInputActionMenuItem
              className={cn(
                mode === "thinking"
                  ? "text-accent-foreground"
                  : "text-muted-foreground/65",
              )}
              onSelect={() => onModeSelect("thinking")}
            >
              <div className="flex flex-col gap-2">
                <div className="flex items-center gap-1 font-bold">
                  <LightbulbIcon
                    className={cn(
                      "mr-2 size-4",
                      mode === "thinking" && "text-accent-foreground",
                    )}
                  />
                  {t.inputBox.reasoningMode}
                </div>
                <div className="pl-7 text-xs">
                  {t.inputBox.reasoningModeDescription}
                </div>
              </div>
              {mode === "thinking" ? (
                <CheckIcon className="ml-auto size-4" />
              ) : (
                <div className="ml-auto size-4" />
              )}
            </PromptInputActionMenuItem>
          )}
          <PromptInputActionMenuItem
            className={cn(
              mode === "pro"
                ? "text-accent-foreground"
                : "text-muted-foreground/65",
            )}
            onSelect={() => onModeSelect("pro")}
          >
            <div className="flex flex-col gap-2">
              <div className="flex items-center gap-1 font-bold">
                <GraduationCapIcon
                  className={cn(
                    "mr-2 size-4",
                    mode === "pro" && "text-accent-foreground",
                  )}
                />
                {t.inputBox.proMode}
              </div>
              <div className="pl-7 text-xs">
                {t.inputBox.proModeDescription}
              </div>
            </div>
            {mode === "pro" ? (
              <CheckIcon className="ml-auto size-4" />
            ) : (
              <div className="ml-auto size-4" />
            )}
          </PromptInputActionMenuItem>
          <PromptInputActionMenuItem
            className={cn(
              mode === "ultra"
                ? "text-accent-foreground"
                : "text-muted-foreground/65",
            )}
            onSelect={() => onModeSelect("ultra")}
          >
            <div className="flex flex-col gap-2">
              <div className="flex items-center gap-1 font-bold">
                <RocketIcon
                  className={cn(
                    "mr-2 size-4",
                    mode === "ultra" && "text-[#dabb5e]",
                  )}
                />
                <div className={cn(mode === "ultra" && "golden-text")}>
                  {t.inputBox.ultraMode}
                </div>
              </div>
              <div className="pl-7 text-xs">
                {t.inputBox.ultraModeDescription}
              </div>
            </div>
            {mode === "ultra" ? (
              <CheckIcon className="ml-auto size-4" />
            ) : (
              <div className="ml-auto size-4" />
            )}
          </PromptInputActionMenuItem>
        </DropdownMenuGroup>
      </PromptInputActionMenuContent>
    </PromptInputActionMenu>
  );
}

function SidecarModelSelector({
  className,
  context,
  models,
  open,
  selectedModel,
  onModelSelect,
  onOpenChange,
}: {
  className?: string;
  context: ThreadStreamOptions["context"];
  models: Model[];
  open: boolean;
  selectedModel?: Model;
  onModelSelect: (modelName: string) => void;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useI18n();

  if (!selectedModel) {
    return null;
  }

  return (
    <ModelSelector open={open} onOpenChange={onOpenChange}>
      <ModelSelectorTrigger asChild>
        <PromptInputButton className={cn("min-w-0 px-2!", className)}>
          <div className="flex min-w-0 flex-col text-left">
            <ModelSelectorName className="truncate text-xs font-normal">
              {selectedModel.display_name}
            </ModelSelectorName>
          </div>
        </PromptInputButton>
      </ModelSelectorTrigger>
      <ModelSelectorContent>
        <ModelSelectorInput placeholder={t.inputBox.searchModels} />
        <ModelSelectorList>
          {models.map((model) => (
            <ModelSelectorItem
              key={model.name}
              value={model.name}
              onSelect={() => onModelSelect(model.name)}
            >
              <div className="flex min-w-0 flex-1 flex-col">
                <ModelSelectorName>{model.display_name}</ModelSelectorName>
                <span className="text-muted-foreground truncate text-[10px]">
                  {model.model}
                </span>
              </div>
              {model.name === context.model_name ? (
                <CheckIcon className="ml-auto size-4" />
              ) : (
                <div className="ml-auto size-4" />
              )}
            </ModelSelectorItem>
          ))}
        </ModelSelectorList>
      </ModelSelectorContent>
    </ModelSelector>
  );
}
