"use client";

import type { Message } from "@langchain/langgraph-sdk";
import { useQueryClient } from "@tanstack/react-query";
import type { ChatStatus } from "ai";
import {
  CheckIcon,
  ChevronDownIcon,
  GraduationCapIcon,
  LightbulbIcon,
  Loader2Icon,
  MicIcon,
  PaperclipIcon,
  RocketIcon,
  SparklesIcon,
  SquareIcon,
  TargetIcon,
  Undo2Icon,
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
  useSyncExternalStore,
  type ChangeEvent,
  type ComponentProps,
  type ClipboardEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { toast } from "sonner";

import {
  PromptInput,
  PromptInputActionMenu,
  PromptInputActionMenuContent,
  PromptInputActionMenuItem,
  PromptInputActionMenuTrigger,
  PromptInputAttachment,
  PromptInputAttachments,
  PromptInputButton,
  PromptInputFooter,
  PromptInputHeader,
  PromptInputSubmit,
  PromptInputTextarea,
  PromptInputTools,
  usePromptInputAttachments,
  usePromptInputController,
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
import { RetryContinuedFiles } from "@/components/workspace/shared-conversations/retry-files";
import { hasCeiling } from "@/core/agent-instances/presentation";
import type { Agent } from "@/core/agents/types";
import { fetch } from "@/core/api/fetcher";
import { useAuth } from "@/core/auth/AuthProvider";
import { getBackendBaseURL } from "@/core/config";
import {
  useFeatures,
  selectConversationReferenceLimit,
  selectVoiceInput,
} from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { polishInputDraft } from "@/core/input-polish/api";
import {
  isHiddenFromUIMessage,
  type FileInMessage,
} from "@/core/messages/utils";
import { useModels } from "@/core/models/hooks";
import { selectAvailableModel } from "@/core/models/selection";
import {
  getThreadEffortOverride,
  reconcileThreadEffort,
  rememberThreadEffortChoice,
  subscribe,
} from "@/core/settings/store";
import { useContinuedDraft } from "@/core/shared-conversations/handoff";
import {
  buildReferenceMessageMetadata,
  type SidecarContext,
} from "@/core/sidecar";
import { useSkills } from "@/core/skills/hooks";
import { isStaticWebsiteOnly } from "@/core/static-mode";
import { DEFAULT_MAX_SUGGESTIONS } from "@/core/suggestions/api";
import { useSuggestionsConfig } from "@/core/suggestions/hooks";
import type { AgentThreadContext, GoalState } from "@/core/threads";
import { compactThreadContext } from "@/core/threads/api";
import { useComposerAgentRefusal } from "@/core/threads/composer-agent";
import {
  buildComposerDraftKey,
  clearComposerDraft,
  getSessionComposerDraftStorage,
  readComposerDraft,
  resolveComposerDraft,
  type ComposerDraft,
  writeComposerDraft,
} from "@/core/threads/composer-draft";
import { useComposerImports } from "@/core/threads/composer-imports";
import { useComposerReferences } from "@/core/threads/composer-references";
import { useComposerStorageRefusal } from "@/core/threads/composer-storage";
import type { ImportDestination } from "@/core/threads/conversation-file-import";
import type {
  AgentThreadRunRefusal,
  SendMessageOptions,
  ThreadRunRefusal,
} from "@/core/threads/hooks";
import {
  offersReasoningMode,
  reasoningEffortForMode,
  resolveChatMode,
} from "@/core/threads/run-context";
import type { RunInputMode } from "@/core/threads/run-inputs";
import { threadTokenUsageQueryKey } from "@/core/threads/token-usage";
import { textOfMessage } from "@/core/threads/utils";
import {
  formatUploadSize,
  splitUnsupportedUploadFiles,
  useUploadLimits,
  validateUploadLimits,
  type UploadLimits,
  type UploadLimitViolation,
} from "@/core/uploads";
import { appendVoiceTranscript } from "@/core/voice-input/api";
import {
  appendSpeechTranscript,
  getSpeechRecognitionConstructor,
  getSpeechRecognitionLanguage,
  mapSpeechRecognitionError,
  readSpeechRecognitionTranscript,
  shouldRestartSpeechRecognition,
  type BrowserSpeechRecognition,
  type SpeechRecognitionErrorKind,
} from "@/core/voice-input/speech-recognition";
import { useVoiceInput } from "@/core/voice-input/use-voice-input";
import { isIMEComposing } from "@/lib/ime";
import { cn } from "@/lib/utils";

import {
  ModelSelector,
  ModelSelectorContent,
  ModelSelectorInput,
  ModelSelectorItem,
  ModelSelectorList,
  ModelSelectorName,
  ModelSelectorTrigger,
} from "../ai-elements/model-selector";
import { Suggestion, Suggestions } from "../ai-elements/suggestion";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../ui/dropdown-menu";

import { ConversationFilePicker } from "./chats/conversation-file-picker";
import { FilesStateNotice } from "./chats/files-state-notice";
import {
  abortGoalRequest,
  beginGoalRequest,
  canPolishInput,
  createGoalRequestState,
  findSuggestionTemplatePlaceholder,
  finishGoalRequest,
  getGoalObjectiveCounter,
  getInputSubmitAction,
  getLeadingSlashSkillQuery,
  getMatchingSkillSuggestions,
  type GoalCommand,
  isAbortError,
  isCurrentGoalRequest,
  isGoalObjectiveTooLong,
  MAX_GOAL_OBJECTIVE_CHARS,
  readGoalResponseError,
  type SlashSuggestion,
} from "./input-box-helpers";
import { useThread } from "./messages/context";
import { ModeHoverGuide } from "./mode-hover-guide";
import { ReferenceAttachmentSummary, useMaybeSidecar } from "./sidecar";
import { SlashSkillChip } from "./slash-skill-chip";
import { Tooltip } from "./tooltip";
import {
  VoiceInputButton as RecordingButton,
  VoiceInputStatus,
} from "./voice-input-controls";

type InputMode = "flash" | "thinking" | "pro" | "ultra";

const COMPOSER_DRAFT_SAVE_DELAY_MS = 300;

function focusContentEditableEnd(element: HTMLElement | null) {
  if (!element) {
    return;
  }

  element.focus();
  const selection = window.getSelection();
  if (!selection) {
    return;
  }

  const range = document.createRange();
  range.selectNodeContents(element);
  range.collapse(false);
  selection.removeAllRanges();
  selection.addRange(range);
}

function insertPlainTextAtSelection(container: HTMLElement, text: string) {
  const selection = window.getSelection();
  if (!selection || selection.rangeCount === 0) {
    return false;
  }

  const range = selection.getRangeAt(0);
  const ancestor = range.commonAncestorContainer;
  if (ancestor !== container && !container.contains(ancestor)) {
    return false;
  }

  range.deleteContents();
  const node = document.createTextNode(text);
  range.insertNode(node);
  range.setStartAfter(node);
  range.setEndAfter(node);
  selection.removeAllRanges();
  selection.addRange(range);
  return true;
}

function escapeXmlAttribute(value: string) {
  return value
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

export type InputBoxSubmitOptions = SendMessageOptions;

type VoiceRecognitionStartOptions = {
  focusAfterStart?: boolean;
};

function buildHiddenConversationQuoteMessage({
  contexts,
}: {
  contexts: SidecarContext[];
}): Message {
  return {
    type: "human",
    content: [
      {
        type: "text",
        text: [
          contexts.length === 1
            ? "The user added the following quoted context to this conversation."
            : `The user added the following ${contexts.length} quoted contexts to this conversation.`,
          "Use the referenced_message blocks as reference material for the user's next message.",
          "",
          ...contexts.flatMap((context, index) =>
            [
              `<referenced_message index="${index + 1}" label="${escapeXmlAttribute(
                context.label,
              )}">`,
              `Role: ${context.role === "user" ? "User" : "Assistant"}`,
              context.messageId ? `Message ID: ${context.messageId}` : null,
              "",
              context.content,
              "</referenced_message>",
              "",
            ].filter((line): line is string => line !== null),
          ),
        ]
          .filter((line): line is string => line !== null)
          .join("\n"),
      },
    ],
    additional_kwargs: {
      hide_from_ui: true,
      conversation_quote_context: true,
      // Keep ids/roles/count 1:1 parallel with `contexts` so consumers can zip
      // them safely; do not dedupe ids here.
      referenced_message_ids: contexts.map(
        (context) => context.messageId ?? "",
      ),
      referenced_message_roles: contexts.map((context) => context.role),
      quote_context_count: contexts.length,
    },
  } as Message;
}

export function InputBox({
  className,
  allowAttachments = true,
  allowTranscription = false,
  conversationFilePicker = false,
  attachmentsUnavailable = false,
  storageRefusal,
  agentRefusal,
  agentFiles,
  allowStop = true,
  stopDisabled = false,
  disabled,
  autoFocus,
  status = "ready",
  context,
  extraHeader,
  extraFooter,
  isWelcomeMode,
  threadId,
  draftThreadId = threadId,
  draftAgentName,
  agentReasoning,
  defaultModelName,
  defaultModelLoading = false,
  initialValue,
  onContextChange,
  onFollowupsVisibilityChange,
  onGoalChange,
  onSubmit,
  allowBusySteer = true,
  onBusySubmit,
  onStop,
  ...props
}: Omit<ComponentProps<typeof PromptInput>, "onSubmit"> & {
  assistantId?: string | null;
  allowAttachments?: boolean;
  allowTranscription?: boolean;
  conversationFilePicker?: boolean;
  attachmentsUnavailable?: boolean;
  storageRefusal?: ThreadRunRefusal | null;
  agentRefusal?: AgentThreadRunRefusal | null;
  agentFiles?: {
    id: string;
    homeScope: string;
    name: string;
    /** Only its owner can ever open anything of a private synth. */
    private?: boolean;
    /** Who is in the conversation the files go to. */
    people?: readonly string[];
    content: React.ReactNode;
    uploading: boolean;
    restoredCount: number;
    pendingPartIds: readonly string[];
    restoreFiles: (files: FileInMessage[]) => void;
  };
  allowStop?: boolean;
  stopDisabled?: boolean;
  status?: ChatStatus;
  disabled?: boolean;
  context: Omit<
    AgentThreadContext,
    "thread_id" | "is_plan_mode" | "thinking_enabled" | "subagent_enabled"
  > & {
    mode: "flash" | "thinking" | "pro" | "ultra" | undefined;
    reasoning_effort?: "minimal" | "low" | "medium" | "high";
  };
  extraHeader?: React.ReactNode;
  /**
   * Drawn out of flow under the composer. The welcome layout anchors this
   * block by its bottom, so anything added in flow pushes the greeting and the
   * starters off the top of a laptop screen. A window too short to show it
   * whole cannot scroll to the rest, so there it is left out.
   */
  extraFooter?: React.ReactNode;
  /**
   * Whether to render the input in welcome layout (vertically centered,
   * with hero + quick action suggestions).  This is purely a visual flag,
   * decoupled from "the backend has created the thread" — see issue #2746.
   */
  isWelcomeMode?: boolean;
  threadId: string;
  draftThreadId?: string;
  draftAgentName?: string | null;
  /**
   * The active custom agent's configured default model, if any. Used as the
   * auto-selection fallback so an agent chat honors the agent's own default
   * model instead of silently snapping to the first configured model
   * (issue #4336). ``null`` / undefined = no agent default → use models[0].
   */
  agentReasoning?: Pick<Agent, "thinking_enabled" | "reasoning_effort"> | null;
  defaultModelName?: string | null;
  /** Wait for the agent default before replacing an unavailable saved model. */
  defaultModelLoading?: boolean;
  initialValue?: string;
  onContextChange?: (
    context: Omit<
      AgentThreadContext,
      "thread_id" | "is_plan_mode" | "thinking_enabled" | "subagent_enabled"
    > & {
      mode: "flash" | "thinking" | "pro" | "ultra" | undefined;
      reasoning_effort?: "minimal" | "low" | "medium" | "high";
    },
  ) => void;
  onFollowupsVisibilityChange?: (visible: boolean) => void;
  onGoalChange?: (goal: GoalState | null) => void;
  onSubmit?: (
    message: PromptInputMessage,
    options?: InputBoxSubmitOptions,
  ) => void | Promise<void>;
  onStop?: () => void;
  /**
   * Queue/Steer: submit while a reply runs. Queue also accepts browser files.
   * Present only when the Gateway reports a run that accepts inputs.
   */
  onBusySubmit?: (
    text: string,
    mode: RunInputMode,
    modelContext?: InputBoxSubmitOptions["modelContext"],
    files?: readonly File[],
  ) => Promise<unknown>;
  allowBusySteer?: boolean;
}) {
  const { locale, t } = useI18n();
  const [selectedBusyMode, setRunInputMode] = useState<RunInputMode>("queue");
  const runInputMode = allowBusySteer ? selectedBusyMode : "queue";
  const [runInputSending, setRunInputSending] = useState(false);
  const runInputInFlight = useRef(false);
  const busyComposer = status === "streaming" && !!onBusySubmit;
  const steering = busyComposer && runInputMode === "steer";
  const queueing = busyComposer && runInputMode === "queue";
  useEffect(() => setRunInputMode("queue"), [threadId]);
  const queryClient = useQueryClient();
  const [modelDialogOpen, setModelDialogOpen] = useState(false);
  const {
    models,
    hasLoadedModels,
    error: modelsError,
    isFetching: modelsFetching,
    refetch: reloadModels,
  } = useModels();
  const { user } = useAuth();
  const { thread, isMock } = useThread();
  const { attachments, textInput } = usePromptInputController();
  const setTextInput = textInput.setInput;
  const latestInputText = useRef(textInput.value);
  latestInputText.current = textInput.value;
  const editRevision = useRef(0);
  const readInputText = useCallback(() => latestInputText.current, []);
  const readEditRevision = useCallback(() => editRevision.current, []);
  const refused = useComposerStorageRefusal({
    refusal: storageRefusal,
    threadId,
    getText: readInputText,
    getEditRevision: readEditRevision,
    setText: setTextInput,
  });
  const agentRefused = useComposerAgentRefusal({
    refusal: agentRefusal,
    threadId,
    getText: readInputText,
    getEditRevision: readEditRevision,
    setText: setTextInput,
    restoreFiles: agentFiles?.restoreFiles,
  });
  const sidecar = useMaybeSidecar();
  const attachmentParts = attachments.files;
  const removeAttachment = attachments.remove;
  const { skills, isLoading: skillsLoading } = useSkills();
  const { data: configuredUploadLimits } = useUploadLimits(threadId);
  const agentAttachments = !!agentFiles;
  const pickerScope = JSON.stringify([
    user?.id,
    user?.system_role,
    threadId,
    agentFiles?.id,
    agentFiles?.homeScope,
    conversationFilePicker,
  ]);
  const [openPicker, setOpenPicker] = useState<{
    owner: { scope: string };
    request: number;
  } | null>(null);
  const localImports = useComposerImports(pickerScope);
  const continued = useContinuedDraft(
    conversationFilePicker ? user?.id : undefined,
    threadId,
    agentFiles?.id,
  );
  const imports = useMemo(
    () => ({
      ...localImports,
      chips: [
        ...localImports.chips,
        ...continued.chips.filter(
          (chip) =>
            !localImports.chips.some(
              (local) => local.file.path === chip.file.path,
            ),
        ),
      ],
      remove(captured: typeof localImports.chips) {
        localImports.remove(captured);
        continued.remove(new Set(captured.map((chip) => chip.file.path)));
      },
    }),
    [localImports, continued],
  );
  const importedBytes = imports.chips.reduce(
    (sum, chip) => sum + chip.file.size,
    0,
  );
  const instanceId = agentFiles?.id;
  const referenceFeature = useFeatures(selectConversationReferenceLimit);
  const references = useComposerReferences(
    user?.id,
    threadId,
    instanceId,
    JSON.stringify([
      user?.system_role,
      user?.permissions,
      agentFiles?.homeScope,
      context.agent_name,
    ]),
    !isMock &&
      !referenceFeature.isError &&
      hasCeiling(user?.permissions, "runs:read")
      ? (referenceFeature.data ?? 0)
      : 0,
  );
  const instanceName = agentFiles?.name;
  const destination = useMemo<ImportDestination>(
    () => ({
      threadId,
      newThread: draftThreadId === "new",
      instance:
        instanceId && instanceName
          ? { id: instanceId, name: instanceName }
          : undefined,
      people: agentFiles?.people,
    }),
    [threadId, draftThreadId, instanceId, instanceName, agentFiles?.people],
  );
  const restoredFileCount =
    (agentFiles?.restoredCount ?? 0) + imports.chips.length;
  const uploadLimits = useMemo(
    () =>
      configuredUploadLimits && (agentAttachments || restoredFileCount > 0)
        ? {
            ...configuredUploadLimits,
            max_files: Math.max(
              0,
              configuredUploadLimits.max_files - restoredFileCount,
            ),
            max_file_size: agentAttachments
              ? Number.MAX_SAFE_INTEGER
              : configuredUploadLimits.max_file_size,
            max_total_size: agentAttachments
              ? Number.MAX_SAFE_INTEGER
              : Math.max(
                  0,
                  configuredUploadLimits.max_total_size - importedBytes,
                ),
          }
        : configuredUploadLimits,
    [
      configuredUploadLimits,
      agentAttachments,
      restoredFileCount,
      importedBytes,
    ],
  );
  const promptRootRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const inlineSkillTextRef = useRef<HTMLSpanElement | null>(null);
  const inlineSkillComposingRef = useRef(false);
  const goalRequestStateRef = useRef(createGoalRequestState());
  const compactRequestStateRef = useRef(createGoalRequestState());
  const inputPolishRequestRef = useRef<{
    controller: AbortController | null;
    sequence: number;
  }>({
    controller: null,
    sequence: 0,
  });
  const voiceRecognitionRef = useRef<BrowserSpeechRecognition | null>(null);
  const voiceBaseTextRef = useRef("");
  const voiceLatestTextRef = useRef("");
  const voiceLastErrorKindRef = useRef<SpeechRecognitionErrorKind | null>(null);
  const voiceStopRequestedRef = useRef(false);
  const voiceRestartTimerRef = useRef<ReturnType<typeof setTimeout> | null>(
    null,
  );
  const startVoiceRecognitionRef = useRef<
    ((options?: VoiceRecognitionStartOptions) => boolean) | null
  >(null);
  const promptHistoryIndexRef = useRef<number | null>(null);
  const promptHistoryDraftRef = useRef("");
  const pendingDraftSubmissionKeyRef = useRef<string | null>(null);
  const latestDraftRef = useRef<{
    key: string;
    draft: { text: string; skillName: string | null };
  } | null>(null);
  const draftSaveTimerRef = useRef<number | null>(null);
  const draftSaveGenerationRef = useRef(0);

  const [followups, setFollowups] = useState<string[]>([]);
  const { data: suggestionsConfig } = useSuggestionsConfig();
  const suggestionsConfigLoaded = suggestionsConfig !== undefined;
  const suggestionsEnabled = suggestionsConfig?.enabled;
  const maxFollowupSuggestions =
    suggestionsConfig?.max_suggestions ?? DEFAULT_MAX_SUGGESTIONS;
  const [followupsHidden, setFollowupsHidden] = useState(false);
  const [followupsLoading, setFollowupsLoading] = useState(false);
  const [polishingInput, setPolishingInput] = useState(false);
  const [voiceListening, setVoiceListening] = useState(false);
  const recordingBase = useRef({ text: "", revision: 0 });
  const { data: voiceCapability, isSuccess: hasVoiceCapability } =
    useFeatures(selectVoiceInput);
  const configuredRecording = !!(
    hasVoiceCapability &&
    voiceCapability &&
    user &&
    allowTranscription &&
    !isStaticWebsiteOnly() &&
    !isMock &&
    hasCeiling(user.permissions, "runs:create")
  );
  const {
    phase: recordingPhase,
    supported: recordingSupported,
    start: startRecording,
    stop: stopRecording,
    abort: abortRecording,
  } = useVoiceInput({
    enabled:
      configuredRecording &&
      !voiceListening &&
      !disabled &&
      !polishingInput &&
      !runInputSending,
    scope: JSON.stringify([
      threadId,
      draftThreadId,
      draftAgentName,
      context.agent_name,
      agentFiles?.id,
    ]),
    viewer: user?.id ?? "",
    maxBytes: voiceCapability?.max_audio_bytes ?? 0,
    maxSeconds: voiceCapability?.max_duration_seconds ?? 0,
    onTranscript(transcript) {
      const { text, revision } = recordingBase.current;
      if (latestInputText.current === text && editRevision.current === revision)
        setTextInput(appendVoiceTranscript(text, transcript));
    },
    onError(code) {
      const messages = {
        permission_denied: t.inputBox.voiceInputPermissionDenied,
        microphone_unavailable: t.inputBox.voiceInputMicrophoneUnavailable,
        unsupported: t.inputBox.voiceRecordingUnsupported,
        too_large: t.inputBox.voiceInputTooLarge,
        unavailable: t.inputBox.voiceInputUnavailable,
        no_speech: t.inputBox.voiceInputNoSpeech,
        failed: t.inputBox.voiceInputFailed,
      };
      toast.error(messages[code]);
    },
  });
  const recording = recordingPhase !== "idle";
  const showRecording =
    configuredRecording && recordingSupported && !voiceListening;
  useLayoutEffect(() => {
    if (recording && textInput.value !== recordingBase.current.text)
      abortRecording();
  }, [abortRecording, recording, textInput.value]);

  const [inputPolishUndo, setInputPolishUndo] = useState<{
    originalText: string;
    rewrittenText: string;
  } | null>(null);
  const [textareaFocused, setTextareaFocused] = useState(false);
  const [skillSuggestionIndex, setSkillSuggestionIndex] = useState(0);
  const [selectedSlashSkill, setSelectedSlashSkill] =
    useState<SlashSuggestion | null>(null);
  const [hydratedDraftKey, setHydratedDraftKey] = useState<string | null>(null);
  const [dismissedSkillSuggestionValue, setDismissedSkillSuggestionValue] =
    useState<string | null>(null);
  const lastGeneratedForAiIdRef = useRef<string | null>(null);
  const wasStreamingRef = useRef(false);
  // Set when the user stops a streaming turn. Such a turn ends on a
  // half-finished response, so we must NOT generate follow-up suggestions for it.
  const stoppedByUserRef = useRef(false);
  const messagesRef = useRef(thread.messages);

  const clearVoiceRestartTimer = useCallback(() => {
    if (voiceRestartTimerRef.current === null) {
      return;
    }
    clearTimeout(voiceRestartTimerRef.current);
    voiceRestartTimerRef.current = null;
  }, []);

  const cleanupVoiceRecognition = useCallback(
    (
      recognition: BrowserSpeechRecognition | null,
      options: { keepListening?: boolean } = {},
    ) => {
      clearVoiceRestartTimer();
      if (!recognition) {
        if (!options.keepListening) {
          voiceLastErrorKindRef.current = null;
          voiceStopRequestedRef.current = false;
          setVoiceListening(false);
        }
        return;
      }
      recognition.onend = null;
      recognition.onerror = null;
      recognition.onresult = null;
      if (voiceRecognitionRef.current === recognition) {
        voiceRecognitionRef.current = null;
      }
      if (!options.keepListening) {
        voiceLastErrorKindRef.current = null;
        voiceStopRequestedRef.current = false;
        setVoiceListening(false);
      }
    },
    [clearVoiceRestartTimer],
  );

  const abortVoiceInput = useCallback(() => {
    const recognition = voiceRecognitionRef.current;
    voiceStopRequestedRef.current = true;
    if (!recognition) {
      cleanupVoiceRecognition(null);
      return;
    }
    cleanupVoiceRecognition(recognition);
    try {
      recognition.abort();
    } catch {
      // Browser implementations can throw when the recognizer already ended.
    }
  }, [cleanupVoiceRecognition]);

  const [confirmOpen, setConfirmOpen] = useState(false);
  const [pendingSuggestion, setPendingSuggestion] = useState<string | null>(
    null,
  );
  const builtinSlashCommands = useMemo<SlashSuggestion[]>(
    () => [
      {
        name: "goal",
        description: t.inputBox.goalCommandDescription,
        kind: "builtin",
      },
      {
        name: "compact",
        description: t.inputBox.compactCommandDescription,
        kind: "builtin",
      },
    ],
    [t.inputBox.compactCommandDescription, t.inputBox.goalCommandDescription],
  );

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

  useEffect(() => {
    if (!uploadLimits) {
      return;
    }

    const attachmentEntries = attachmentParts.flatMap((attachment) =>
      attachment.file instanceof File
        ? [{ id: attachment.id, file: attachment.file }]
        : [],
    );
    const validation = validateUploadLimits(
      [],
      attachmentEntries.map(({ file }) => file),
      uploadLimits,
    );
    if (validation.rejected.length === 0) {
      return;
    }

    const rejected = new Set(validation.rejected);
    for (const entry of attachmentEntries) {
      if (rejected.has(entry.file)) {
        removeAttachment(entry.id);
      }
    }
    reportUploadLimitViolations(validation.violations);
  }, [
    attachmentParts,
    removeAttachment,
    reportUploadLimitViolations,
    uploadLimits,
  ]);

  const selectedModel = useMemo(
    () =>
      defaultModelLoading &&
      !models.some((model) => model.name === context.model_name)
        ? undefined
        : selectAvailableModel(
            models,
            typeof context.model_name === "string"
              ? context.model_name
              : undefined,
            defaultModelName,
          ),
    [models, context.model_name, defaultModelName, defaultModelLoading],
  );
  const modelSubmitError =
    isMock || selectedModel
      ? null
      : defaultModelLoading
        ? t.inputBox.modelsLoading
        : hasLoadedModels
          ? t.inputBox.modelsUnavailable
          : modelsError
            ? t.inputBox.modelsLoadFailed
            : t.inputBox.modelsLoading;

  const threadEffort = useSyncExternalStore(
    subscribe,
    () => getThreadEffortOverride(threadId),
    () => undefined,
  );
  const displayedEffort =
    threadEffort ??
    agentReasoning?.reasoning_effort ??
    reasoningEffortForMode(context.mode ?? "pro");
  useEffect(() => {
    if (!selectedModel) return;
    reconcileThreadEffort(threadId, context.model_name, selectedModel);
    const nextMode = resolveChatMode(context.mode, selectedModel);
    if (context.model_name === selectedModel.name && context.mode === nextMode)
      return;
    onContextChange?.({
      ...context,
      model_name: selectedModel.name,
      mode: nextMode,
    });
  }, [context, selectedModel, onContextChange, threadId]);

  const supportReasoningEffort = useMemo(
    () => selectedModel?.supports_reasoning_effort ?? false,
    [selectedModel],
  );

  const draftKey = useMemo(
    () =>
      buildComposerDraftKey({
        userId: user?.id ?? "anonymous",
        agentName:
          draftAgentName ??
          (typeof context.agent_name === "string" ? context.agent_name : null),
        threadId: draftThreadId,
      }),
    [context.agent_name, draftAgentName, draftThreadId, user?.id],
  );
  const enabledSkillNames = useMemo(
    () =>
      new Set(
        skills.filter((skill) => skill.enabled).map((skill) => skill.name),
      ),
    [skills],
  );
  const draftScopeRef = useRef<{
    owner: string;
    key: string;
    draftThreadId?: string;
  } | null>(null);
  const draftRenderRef = useRef({
    owner: "",
    text: "",
    skillName: undefined as string | undefined,
  });
  draftRenderRef.current = {
    owner: JSON.stringify([
      user?.id,
      user?.system_role,
      draftAgentName ?? context.agent_name ?? null,
      threadId,
    ]),
    text: textInput.value,
    skillName: selectedSlashSkill?.name,
  };
  const cancelDraftSaveTimer = useCallback(() => {
    if (draftSaveTimerRef.current === null) {
      return;
    }
    window.clearTimeout(draftSaveTimerRef.current);
    draftSaveTimerRef.current = null;
  }, []);
  const invalidateDraftSaveTimer = useCallback(() => {
    draftSaveGenerationRef.current += 1;
    cancelDraftSaveTimer();
  }, [cancelDraftSaveTimer]);
  const scheduleDraftSave = useCallback(
    (draft: ComposerDraft, key = draftKey) => {
      if (
        !draft.text &&
        !draft.skillName &&
        pendingDraftSubmissionKeyRef.current === key
      ) {
        return null;
      }
      if (draft.text || draft.skillName) {
        pendingDraftSubmissionKeyRef.current = null;
      }

      latestDraftRef.current = { key, draft };
      cancelDraftSaveTimer();
      draftSaveGenerationRef.current += 1;
      const generation = draftSaveGenerationRef.current;
      const timer = window.setTimeout(() => {
        if (
          draftSaveGenerationRef.current !== generation ||
          draftSaveTimerRef.current !== timer
        ) {
          return;
        }
        draftSaveTimerRef.current = null;
        writeComposerDraft(getSessionComposerDraftStorage(), key, draft);
      }, COMPOSER_DRAFT_SAVE_DELAY_MS);
      draftSaveTimerRef.current = timer;
      return timer;
    },
    [cancelDraftSaveTimer, draftKey],
  );
  const flushLatestDraft = useCallback(
    (expectedKey?: string) => {
      const latest = latestDraftRef.current;
      if (!latest || (expectedKey && latest.key !== expectedKey)) {
        return;
      }
      cancelDraftSaveTimer();
      writeComposerDraft(
        getSessionComposerDraftStorage(),
        latest.key,
        latest.draft,
      );
    },
    [cancelDraftSaveTimer],
  );

  const promptHistory = useMemo(() => {
    const history: string[] = [];
    for (const message of thread.messages) {
      if (message.type !== "human") {
        continue;
      }
      const additionalKwargs = message.additional_kwargs;
      if (
        additionalKwargs &&
        typeof additionalKwargs === "object" &&
        Reflect.get(additionalKwargs, "hide_from_ui") === true
      ) {
        continue;
      }
      const text = textOfMessage(message)?.trim();
      if (!text) {
        continue;
      }
      if (history.at(-1) !== text) {
        history.push(text);
      }
    }
    return history;
  }, [thread.messages]);

  useLayoutEffect(() => {
    const previous = draftScopeRef.current;
    const current = draftRenderRef.current;
    draftScopeRef.current = {
      owner: current.owner,
      key: draftKey,
      draftThreadId,
    };
    if (
      previous?.owner === current.owner &&
      previous.draftThreadId === "new" &&
      draftThreadId === threadId &&
      previous.key !== draftKey
    ) {
      // Admission changes this same conversation's persistence key. Carry a
      // later unsent draft instead of resetting it as if navigation occurred.
      const draft = {
        text: current.text,
        skillName: current.skillName ?? null,
      };
      invalidateDraftSaveTimer();
      clearComposerDraft(getSessionComposerDraftStorage(), previous.key);
      writeComposerDraft(getSessionComposerDraftStorage(), draftKey, draft);
      latestDraftRef.current = { key: draftKey, draft };
      pendingDraftSubmissionKeyRef.current = null;
      setHydratedDraftKey(draftKey);
      return () => flushLatestDraft(draftKey);
    }
    promptHistoryIndexRef.current = null;
    promptHistoryDraftRef.current = "";
    setTextInput("");
    setSelectedSlashSkill(null);
    setInputPolishUndo(null);
    setHydratedDraftKey(null);
    pendingDraftSubmissionKeyRef.current = null;
    latestDraftRef.current = null;
    invalidateDraftSaveTimer();
    return () => flushLatestDraft(draftKey);
  }, [
    draftKey,
    draftThreadId,
    threadId,
    flushLatestDraft,
    invalidateDraftSaveTimer,
    setTextInput,
  ]);

  useLayoutEffect(() => {
    const handlePageHide = () => flushLatestDraft();
    window.addEventListener("pagehide", handlePageHide);
    return () => window.removeEventListener("pagehide", handlePageHide);
  }, [flushLatestDraft]);

  useEffect(() => {
    if (skillsLoading || hydratedDraftKey === draftKey) {
      return;
    }

    const savedDraft = readComposerDraft(
      getSessionComposerDraftStorage(),
      draftKey,
    );
    if (!savedDraft) {
      if (!textInput.value && initialValue) {
        setTextInput(initialValue);
      }
      setHydratedDraftKey(draftKey);
      return;
    }

    const resolvedDraft = resolveComposerDraft(savedDraft, enabledSkillNames);
    setTextInput(resolvedDraft.text);
    const restoredSkill = resolvedDraft.skillName
      ? skills.find(
          (skill) => skill.enabled && skill.name === resolvedDraft.skillName,
        )
      : undefined;
    setSelectedSlashSkill(
      restoredSkill
        ? {
            name: restoredSkill.name,
            description: restoredSkill.description,
            kind: "skill",
          }
        : null,
    );
    setHydratedDraftKey(draftKey);
  }, [
    draftKey,
    enabledSkillNames,
    hydratedDraftKey,
    initialValue,
    setTextInput,
    skills,
    skillsLoading,
    textInput.value,
  ]);

  useEffect(() => {
    if (hydratedDraftKey !== draftKey) {
      return;
    }

    const draft: ComposerDraft = {
      text: textInput.value ?? "",
      skillName:
        selectedSlashSkill?.kind === "skill" ? selectedSlashSkill.name : null,
    };
    const timer = scheduleDraftSave(draft, draftKey);
    return () => {
      if (timer === null) {
        return;
      }
      window.clearTimeout(timer);
      if (draftSaveTimerRef.current === timer) {
        draftSaveTimerRef.current = null;
      }
    };
  }, [
    draftKey,
    hydratedDraftKey,
    scheduleDraftSave,
    selectedSlashSkill,
    textInput.value,
  ]);

  useEffect(() => {
    const goalRequestState = goalRequestStateRef.current;
    const compactRequestState = compactRequestStateRef.current;
    return () => {
      abortGoalRequest(goalRequestState);
      abortGoalRequest(compactRequestState);
    };
  }, [threadId]);

  const abortInputPolishRequest = useCallback(() => {
    inputPolishRequestRef.current.controller?.abort();
    inputPolishRequestRef.current.controller = null;
    inputPolishRequestRef.current.sequence += 1;
    setPolishingInput(false);
  }, []);

  useEffect(() => {
    return () => abortInputPolishRequest();
  }, [abortInputPolishRequest, threadId]);

  useEffect(() => {
    const currentIndex = promptHistoryIndexRef.current;
    if (currentIndex !== null && currentIndex >= promptHistory.length) {
      promptHistoryIndexRef.current = null;
      promptHistoryDraftRef.current = "";
    }
  }, [promptHistory.length]);

  const handleModelSelect = useCallback(
    (model_name: string) => {
      if (disabled || polishingInput) {
        return;
      }
      const model = models.find((m) => m.name === model_name);
      if (!model) {
        return;
      }
      reconcileThreadEffort(threadId, context.model_name, model);
      onContextChange?.({
        ...context,
        model_name,
        mode: resolveChatMode(context.mode, model),
        reasoning_effort: context.reasoning_effort,
      });
      setModelDialogOpen(false);
    },
    [disabled, onContextChange, context, models, polishingInput, threadId],
  );

  const handleModeSelect = useCallback(
    (mode: InputMode) => {
      if (disabled || polishingInput) {
        return;
      }
      const nextMode = resolveChatMode(mode, selectedModel);
      rememberThreadEffortChoice(threadId, undefined);
      onContextChange?.({
        ...context,
        mode: nextMode,
        reasoning_effort: reasoningEffortForMode(nextMode),
      });
    },
    [
      disabled,
      onContextChange,
      context,
      polishingInput,
      selectedModel,
      threadId,
    ],
  );

  const handleReasoningEffortSelect = useCallback(
    (effort: "minimal" | "low" | "medium" | "high") => {
      if (disabled || polishingInput) {
        return;
      }
      rememberThreadEffortChoice(threadId, effort);
      onContextChange?.({
        ...context,
        reasoning_effort: effort,
      });
    },
    [disabled, onContextChange, context, polishingInput, threadId],
  );

  const handleGoalCommand = useCallback(
    async (command: GoalCommand): Promise<boolean> => {
      const request = beginGoalRequest(goalRequestStateRef.current, threadId);
      const signal = request.controller.signal;
      try {
        let goal: GoalState | null = null;
        if (command.kind === "status") {
          const response = await fetch(
            `${getBackendBaseURL()}/api/threads/${encodeURIComponent(
              threadId,
            )}/goal`,
            { method: "GET", signal },
          );
          if (!response.ok) {
            throw new Error(await readGoalResponseError(response));
          }
          goal =
            ((await response.json()) as { goal?: GoalState | null }).goal ??
            null;
          if (
            !isCurrentGoalRequest(
              goalRequestStateRef.current,
              request,
              threadId,
            )
          ) {
            return false;
          }
          const objective = goal?.objective;
          toast.info(
            objective !== undefined
              ? // Function replacer so a goal containing `$&`/`$1` isn't
                // interpreted as a replacement pattern.
                t.inputBox.goalActive.replace("{goal}", () => objective)
              : t.inputBox.goalNone,
          );
          onGoalChange?.(goal);
        } else if (command.kind === "clear") {
          const response = await fetch(
            `${getBackendBaseURL()}/api/threads/${encodeURIComponent(
              threadId,
            )}/goal`,
            { method: "DELETE", signal },
          );
          if (!response.ok) {
            throw new Error(await readGoalResponseError(response));
          }
          if (
            !isCurrentGoalRequest(
              goalRequestStateRef.current,
              request,
              threadId,
            )
          ) {
            return false;
          }
          toast.success(t.inputBox.goalCleared);
          onGoalChange?.(null);
        } else {
          const response = await fetch(
            `${getBackendBaseURL()}/api/threads/${encodeURIComponent(
              threadId,
            )}/goal`,
            {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ objective: command.objective }),
              signal,
            },
          );
          if (!response.ok) {
            throw new Error(await readGoalResponseError(response));
          }
          goal =
            ((await response.json()) as { goal?: GoalState | null }).goal ??
            null;
          if (
            !isCurrentGoalRequest(
              goalRequestStateRef.current,
              request,
              threadId,
            )
          ) {
            return false;
          }
          toast.success(t.inputBox.goalSet);
          onGoalChange?.(goal);
        }
        textInput.setInput("");
        return true;
      } catch (error) {
        if (
          isAbortError(error) ||
          !isCurrentGoalRequest(goalRequestStateRef.current, request, threadId)
        ) {
          return false;
        }
        toast.error(
          error instanceof Error ? error.message : t.inputBox.goalFailed,
        );
        return false;
      } finally {
        finishGoalRequest(goalRequestStateRef.current, request);
      }
    },
    [
      onGoalChange,
      t.inputBox.goalActive,
      t.inputBox.goalCleared,
      t.inputBox.goalFailed,
      t.inputBox.goalNone,
      t.inputBox.goalSet,
      textInput,
      threadId,
    ],
  );

  const handleCompactCommand = useCallback(async (): Promise<void> => {
    if (isWelcomeMode) {
      textInput.setInput("");
      toast.info(t.inputBox.compactSkipped);
      return;
    }
    const request = beginGoalRequest(compactRequestStateRef.current, threadId);
    const signal = request.controller.signal;
    try {
      const result = await compactThreadContext(threadId, {
        signal,
        agentName:
          typeof context.agent_name === "string" ? context.agent_name : null,
        modelName:
          typeof context.model_name === "string" ? context.model_name : null,
      });
      if (
        !isCurrentGoalRequest(compactRequestStateRef.current, request, threadId)
      ) {
        return;
      }
      textInput.setInput("");
      promptHistoryIndexRef.current = null;
      promptHistoryDraftRef.current = "";
      setFollowups([]);
      setFollowupsHidden(false);
      setFollowupsLoading(false);

      void queryClient.invalidateQueries({ queryKey: ["thread", threadId] });
      void queryClient.invalidateQueries({
        queryKey: threadTokenUsageQueryKey(threadId),
      });

      if (result.compacted) {
        toast.success(t.inputBox.compactSuccess);
      } else {
        toast.info(t.inputBox.compactSkipped);
      }
    } catch (error) {
      if (
        isAbortError(error) ||
        !isCurrentGoalRequest(compactRequestStateRef.current, request, threadId)
      ) {
        return;
      }
      toast.error(
        error instanceof Error ? error.message : t.inputBox.compactFailed,
      );
    } finally {
      finishGoalRequest(compactRequestStateRef.current, request);
    }
  }, [
    context.agent_name,
    context.model_name,
    queryClient,
    t.inputBox.compactFailed,
    t.inputBox.compactSkipped,
    t.inputBox.compactSuccess,
    isWelcomeMode,
    textInput,
    threadId,
  ]);

  const submitThreadMessage = useCallback(
    (message: PromptInputMessage) => {
      message = {
        ...message,
        files: refused.eligibleFiles(message.files, attachmentParts),
      };
      if (modelSubmitError) {
        toast.error(modelSubmitError);
        return Promise.reject(new Error("No available model"));
      }
      const files = message.files.flatMap((file) =>
        file.file instanceof File ? [file.file] : [],
      );
      if (
        !agentAttachments &&
        imports.chips.length &&
        configuredUploadLimits &&
        importedBytes > configuredUploadLimits.max_total_size
      ) {
        toast.error(
          t.uploads.totalSizeTooLarge(
            imports.chips.length,
            formatUploadSize(configuredUploadLimits.max_total_size),
          ),
        );
        return Promise.reject(new Error("Attachment limits exceeded."));
      }
      const uploadValidation = validateUploadLimits([], files, uploadLimits);
      if (uploadValidation.violations.length > 0) {
        reportUploadLimitViolations(uploadValidation.violations);
        return Promise.reject(new Error("Attachment limits exceeded."));
      }
      const placeholder = findSuggestionTemplatePlaceholder(message.text);
      if (placeholder) {
        toast.warning(t.inputBox.suggestionPlaceholderRequired);
        requestAnimationFrame(() => {
          const textarea = textareaRef.current;
          if (!textarea) {
            return;
          }
          textarea.focus();
          textarea.setSelectionRange(placeholder.start, placeholder.end);
        });
        return Promise.reject(
          new Error("Suggestion template placeholder is unresolved."),
        );
      }
      promptHistoryIndexRef.current = null;
      promptHistoryDraftRef.current = "";
      setInputPolishUndo(null);
      setFollowups([]);
      setFollowupsHidden(false);
      setFollowupsLoading(false);
      const quotes = sidecar?.conversationQuotes ?? [];
      const quoteIds = quotes.map((quote) => quote.id);
      const quoteContexts = quotes.map((quote) => quote.context);
      pendingDraftSubmissionKeyRef.current = draftKey;
      const selectedReferences = references.references;
      const submitOptions: InputBoxSubmitOptions = {
        ...(selectedReferences.length
          ? {
              conversationReferences: selectedReferences.map((item) => item.id),
            }
          : {}),
        ...(imports.chips.length
          ? { savedFiles: imports.chips.map((chip) => chip.file) }
          : {}),
        ...(selectedModel
          ? {
              modelContext: {
                model_name: selectedModel.name,
                mode: resolveChatMode(context.mode, selectedModel),
                reasoning_effort: context.reasoning_effort,
              },
            }
          : {}),
        ...(quotes.length
          ? {
              additionalKwargs: buildReferenceMessageMetadata(quoteContexts),
              additionalInputMessages: [
                buildHiddenConversationQuoteMessage({
                  contexts: quoteContexts,
                }),
              ],
            }
          : {}),
        // Clear one-time state only once the send genuinely proceeds. If the
        // send is dropped by the in-flight guard, `onSent` never fires.
        onSent: () => {
          if (pendingDraftSubmissionKeyRef.current === draftKey) {
            pendingDraftSubmissionKeyRef.current = null;
            latestDraftRef.current = null;
            invalidateDraftSaveTimer();
            clearComposerDraft(getSessionComposerDraftStorage(), draftKey);
          }
          if (selectedReferences.length) references.remove(selectedReferences);
          if (imports.chips.length) imports.remove(imports.chips);
          sidecar?.clearConversationQuotes(quoteIds);
        },
      };
      // Carry the resolved selection with this submission. Waiting for a
      // settings effect cannot update an already captured onSubmit callback.
      refused.capture(
        message,
        textInput.value,
        attachmentParts,
        editRevision.current,
      );
      agentRefused.capture(message.text, textInput.value, editRevision.current);
      return onSubmit?.(message, submitOptions);
    },
    [
      context,
      draftKey,
      invalidateDraftSaveTimer,
      onSubmit,
      agentAttachments,
      configuredUploadLimits,
      importedBytes,
      t.uploads,
      imports,
      refused,
      agentRefused,
      references,
      textInput.value,
      attachmentParts,
      reportUploadLimitViolations,
      modelSubmitError,
      selectedModel,
      sidecar,
      t.inputBox.suggestionPlaceholderRequired,
      uploadLimits,
    ],
  );

  const handleStopStreaming = useCallback(() => {
    if (!allowStop || stopDisabled) return;
    // Mark the in-progress turn as user-interrupted so the next
    // streaming->ready transition does not suggest follow-ups for it.
    stoppedByUserRef.current = true;
    setFollowups([]);
    setFollowupsHidden(true);
    setFollowupsLoading(false);
    onStop?.();
  }, [allowStop, onStop, stopDisabled]);

  const handleSubmit = useCallback(
    async (message: PromptInputMessage) => {
      if (recording) throw new Error("Recording in progress");
      if (runInputInFlight.current) throw new Error("input-in-flight");
      references.cancelLookups();
      if (agentFiles?.uploading)
        return Promise.reject(new Error("Files are still being saved."));
      if (status === "streaming") {
        if (onBusySubmit) {
          if (
            restoredFileCount ||
            references.references.length ||
            selectedSlashSkill ||
            (sidecar?.conversationQuotes.length ?? 0) ||
            message.text.trimStart().startsWith("/")
          ) {
            toast.info(t.inputBox.runInputUnsupported);
            return Promise.reject(new Error("busy-input-unsupported"));
          }
          if (
            runInputMode === "steer" &&
            (!message.text.trim() || message.files.length)
          ) {
            toast.info(t.inputBox.runInputSteerTextOnly);
            return Promise.reject(new Error("text-input-required"));
          }
          const files = message.files.flatMap(({ file }) =>
            file instanceof File ? [file] : [],
          );
          if (
            files.length !== message.files.length ||
            (files.length && (!allowAttachments || attachmentsUnavailable))
          ) {
            toast.error(t.inputBox.runInputFilesNotReady);
            return Promise.reject(new Error("Attachments not ready."));
          }
          if (!files.length && !message.text.trim()) {
            return Promise.reject(new Error("empty-input"));
          }
          const { violations } = validateUploadLimits(
            [],
            files,
            configuredUploadLimits,
          );
          if (violations.length) {
            reportUploadLimitViolations(violations);
            return Promise.reject(new Error("Attachment limits exceeded."));
          }
          abortVoiceInput();
          runInputInFlight.current = true;
          setRunInputSending(true);
          try {
            // A queued input starts its own run: resolve its settings the
            // way an ordinary send does.
            await onBusySubmit(
              message.text,
              runInputMode,
              selectedModel
                ? {
                    model_name: selectedModel.name,
                    mode: resolveChatMode(context.mode, selectedModel),
                    reasoning_effort: context.reasoning_effort,
                  }
                : undefined,
              files,
            );
            return;
          } finally {
            runInputInFlight.current = false;
            setRunInputSending(false);
          }
        }
        toast.info(t.inputBox.pleaseWaitStreaming);
        return Promise.reject(new Error("streaming"));
      }
      abortVoiceInput();
      const messageWithSlashSkill = selectedSlashSkill
        ? {
            ...message,
            text: `/${selectedSlashSkill.name} ${message.text}`,
          }
        : message;
      const submitAction = getInputSubmitAction({
        text: messageWithSlashSkill.text,
        fileCount: messageWithSlashSkill.files.length + restoredFileCount,
        status,
      });
      if (submitAction.kind === "goal") {
        if (submitAction.command.kind === "set" && modelSubmitError) {
          toast.error(modelSubmitError);
          return Promise.reject(new Error("No available model"));
        }
        if (
          submitAction.command.kind === "set" &&
          isGoalObjectiveTooLong(submitAction.command.objective)
        ) {
          toast.error(
            t.inputBox.goalTooLong.replace("{max}", () =>
              String(MAX_GOAL_OBJECTIVE_CHARS),
            ),
          );
          // Reject so the composer keeps the user's text for editing instead of
          // clearing it (PromptInput only preserves input on a rejected submit).
          return Promise.reject(new Error("goal-too-long"));
        }
        promptHistoryIndexRef.current = null;
        promptHistoryDraftRef.current = "";
        setFollowups([]);
        setFollowupsHidden(false);
        setFollowupsLoading(false);
        const saved = await handleGoalCommand(submitAction.command);
        // Only start a run when a goal was actually saved; status/clear never run.
        if (saved && submitAction.command.kind === "set") {
          return submitThreadMessage({
            ...message,
            text: submitAction.command.objective,
            files: [],
          });
        }
        return;
      }
      if (submitAction.kind === "compact") {
        return handleCompactCommand();
      }
      if (submitAction.kind === "stop") {
        handleStopStreaming();
        return;
      }
      if (submitAction.kind === "empty") {
        return;
      }
      const submittedEditRevision = editRevision.current;
      await submitThreadMessage(messageWithSlashSkill);
      if (
        selectedSlashSkill &&
        editRevision.current === submittedEditRevision
      ) {
        setSelectedSlashSkill((current) =>
          current?.name === selectedSlashSkill.name ? null : current,
        );
      }
    },
    [
      abortVoiceInput,
      agentFiles?.uploading,
      allowAttachments,
      attachmentsUnavailable,
      configuredUploadLimits,
      context.mode,
      context.reasoning_effort,
      references,
      restoredFileCount,
      handleCompactCommand,
      handleGoalCommand,
      handleStopStreaming,
      modelSubmitError,
      onBusySubmit,
      recording,
      reportUploadLimitViolations,
      runInputMode,
      selectedModel,
      selectedSlashSkill,
      sidecar?.conversationQuotes.length,
      status,
      submitThreadMessage,
      t.inputBox.goalTooLong,
      t.inputBox.pleaseWaitStreaming,
      t.inputBox.runInputSteerTextOnly,
      t.inputBox.runInputUnsupported,
      t.inputBox.runInputFilesNotReady,
    ],
  );

  const requestFormSubmit = useCallback(() => {
    const form = promptRootRef.current?.querySelector("form");
    form?.requestSubmit();
  }, []);

  const handleFollowupClick = useCallback(
    (suggestion: string) => {
      if (status === "streaming") {
        return;
      }
      const current = (textInput.value ?? "").trim();
      if (current) {
        setPendingSuggestion(suggestion);
        setConfirmOpen(true);
        return;
      }
      textInput.setInput(suggestion);
      setFollowupsHidden(true);
      setTimeout(() => requestFormSubmit(), 0);
    },
    [requestFormSubmit, status, textInput],
  );

  const confirmReplaceAndSend = useCallback(() => {
    if (!pendingSuggestion) {
      setConfirmOpen(false);
      return;
    }
    textInput.setInput(pendingSuggestion);
    setFollowupsHidden(true);
    setConfirmOpen(false);
    setPendingSuggestion(null);
    setTimeout(() => requestFormSubmit(), 0);
  }, [pendingSuggestion, requestFormSubmit, textInput]);

  const confirmAppendAndSend = useCallback(() => {
    if (!pendingSuggestion) {
      setConfirmOpen(false);
      return;
    }
    const current = (textInput.value ?? "").trim();
    const next = current
      ? `${current}\n${pendingSuggestion}`
      : pendingSuggestion;
    textInput.setInput(next);
    setFollowupsHidden(true);
    setConfirmOpen(false);
    setPendingSuggestion(null);
    setTimeout(() => requestFormSubmit(), 0);
  }, [pendingSuggestion, requestFormSubmit, textInput]);

  const slashSkillQuery = useMemo(
    () => getLeadingSlashSkillQuery(textInput.value ?? ""),
    [textInput.value],
  );
  const goalObjectiveCounter = useMemo(
    () => getGoalObjectiveCounter(textInput.value ?? ""),
    [textInput.value],
  );
  const skillSuggestions = useMemo(() => {
    if (slashSkillQuery === null) {
      return [];
    }
    const matches = getMatchingSkillSuggestions(
      skills,
      slashSkillQuery,
      builtinSlashCommands,
    );
    // Builtin commands own the whole composer line, so they cannot be combined
    // with a skill activation: `/goal` behind a selected skill would submit as
    // chat text instead of running the command. Drop them from the result
    // rather than withholding them from the helper, which needs the list to
    // reserve their names — a skill named after a builtin is unusable for the
    // mirrored reason, its submitted text runs the command, not the skill.
    return selectedSlashSkill
      ? matches.filter(({ kind }) => kind === "skill")
      : matches;
  }, [builtinSlashCommands, selectedSlashSkill, skills, slashSkillQuery]);
  // A selected skill does not close the catalog: `/` reopens it so a skill can
  // be found by browsing and swapped without first clearing the chip.
  const showSkillSuggestions =
    !disabled &&
    textareaFocused &&
    slashSkillQuery !== null &&
    skillSuggestions.length > 0 &&
    dismissedSkillSuggestionValue !== textInput.value;
  const isComposerDisabled = disabled === true;
  const isMockThread = isMock === true;
  const composerLocked =
    isComposerDisabled || polishingInput || runInputSending;
  const canAddAttachments =
    allowAttachments && !attachmentsUnavailable && !steering && !composerLocked;
  const toggleRecording = () => {
    if (recording) {
      stopRecording();
    } else if (showRecording && !composerLocked) {
      recordingBase.current = {
        text: textInput.value,
        revision: editRevision.current,
      };
      void startRecording();
      if (inlineSkillTextRef.current)
        focusContentEditableEnd(inlineSkillTextRef.current);
      else textareaRef.current?.focus();
    }
  };
  const draftSubmitAction = getInputSubmitAction({
    text: selectedSlashSkill
      ? `/${selectedSlashSkill.name} ${textInput.value}`
      : textInput.value,
    fileCount: attachmentParts.length + restoredFileCount,
    status,
  });
  const draftNeedsModel =
    draftSubmitAction.kind === "message" ||
    (draftSubmitAction.kind === "goal" &&
      draftSubmitAction.command.kind === "set");
  const inputPolishUndoAvailable =
    !polishingInput &&
    inputPolishUndo !== null &&
    (textInput.value ?? "") === inputPolishUndo.rewrittenText;
  const inputPolishDisabled =
    recording ||
    isComposerDisabled ||
    isMockThread ||
    polishingInput ||
    (!inputPolishUndoAvailable &&
      (status === "streaming" ||
        slashSkillQuery !== null ||
        !canPolishInput(textInput.value ?? "")));
  const speechRecognitionConstructor = useMemo(
    () =>
      typeof window === "undefined"
        ? null
        : getSpeechRecognitionConstructor(window),
    [],
  );
  const voiceInputSupported = speechRecognitionConstructor !== null;

  const getVoiceInputErrorMessage = useCallback(
    (kind: SpeechRecognitionErrorKind) => {
      switch (kind) {
        case "permission_denied":
          return t.inputBox.voiceInputPermissionDenied;
        case "microphone_unavailable":
          return t.inputBox.voiceInputMicrophoneUnavailable;
        case "unsupported_language":
          return t.inputBox.voiceInputUnsupportedLanguage;
        case "network":
          return t.inputBox.voiceInputNetworkError;
        case "no_speech":
          return t.inputBox.voiceInputNoSpeech;
        case "cancelled":
          return null;
        default:
          return t.inputBox.voiceInputFailed;
      }
    },
    [t],
  );

  const startVoiceRecognition = useCallback(
    (options: VoiceRecognitionStartOptions = {}) => {
      if (composerLocked || !speechRecognitionConstructor) {
        return false;
      }

      const recognition = new speechRecognitionConstructor();
      recognition.continuous = true;
      recognition.interimResults = true;
      recognition.lang = getSpeechRecognitionLanguage(locale);
      recognition.maxAlternatives = 1;
      voiceLastErrorKindRef.current = null;
      voiceLatestTextRef.current = voiceBaseTextRef.current;
      voiceRecognitionRef.current = recognition;

      recognition.onresult = (event) => {
        if (voiceRecognitionRef.current !== recognition) {
          return;
        }
        const transcript = readSpeechRecognitionTranscript(event.results).text;
        const nextValue = appendSpeechTranscript(
          voiceBaseTextRef.current,
          transcript,
        );
        voiceLatestTextRef.current = nextValue;
        textInput.setInput(nextValue);
      };
      recognition.onerror = (event) => {
        const errorKind = mapSpeechRecognitionError(event.error);
        voiceLastErrorKindRef.current = errorKind;
        if (
          !voiceStopRequestedRef.current &&
          shouldRestartSpeechRecognition(errorKind)
        ) {
          return;
        }

        const message = getVoiceInputErrorMessage(errorKind);
        if (message) {
          toast.error(message);
        }
      };
      recognition.onend = () => {
        const shouldRestart =
          voiceRecognitionRef.current === recognition &&
          !voiceStopRequestedRef.current &&
          shouldRestartSpeechRecognition(voiceLastErrorKindRef.current);
        if (shouldRestart) {
          voiceBaseTextRef.current = voiceLatestTextRef.current;
          cleanupVoiceRecognition(recognition, { keepListening: true });
          voiceRestartTimerRef.current = setTimeout(() => {
            voiceRestartTimerRef.current = null;
            if (voiceStopRequestedRef.current) {
              cleanupVoiceRecognition(null);
              return;
            }
            const restarted = startVoiceRecognitionRef.current?.() ?? false;
            if (!restarted) {
              cleanupVoiceRecognition(null);
            }
          }, 150);
          return;
        }
        cleanupVoiceRecognition(recognition);
      };

      setVoiceListening(true);
      try {
        recognition.start();
        if (options.focusAfterStart) {
          requestAnimationFrame(() => {
            if (selectedSlashSkill) {
              focusContentEditableEnd(inlineSkillTextRef.current);
            } else {
              textareaRef.current?.focus();
            }
          });
        }
        return true;
      } catch {
        cleanupVoiceRecognition(recognition);
        toast.error(t.inputBox.voiceInputFailed);
        return false;
      }
    },
    [
      cleanupVoiceRecognition,
      composerLocked,
      getVoiceInputErrorMessage,
      locale,
      selectedSlashSkill,
      speechRecognitionConstructor,
      t.inputBox.voiceInputFailed,
      textInput,
    ],
  );

  useEffect(() => {
    startVoiceRecognitionRef.current = startVoiceRecognition;
  }, [startVoiceRecognition]);

  const stopVoiceInput = useCallback(() => {
    const recognition = voiceRecognitionRef.current;
    voiceStopRequestedRef.current = true;
    if (!recognition) {
      cleanupVoiceRecognition(null);
      return;
    }
    try {
      recognition.stop();
    } catch {
      cleanupVoiceRecognition(recognition);
    }
  }, [cleanupVoiceRecognition]);

  const toggleVoiceInput = useCallback(() => {
    if (voiceListening) {
      stopVoiceInput();
      return;
    }
    if (composerLocked) {
      return;
    }
    if (!speechRecognitionConstructor) {
      toast.error(t.inputBox.voiceInputUnsupported);
      return;
    }

    abortInputPolishRequest();
    setInputPolishUndo(null);
    promptHistoryIndexRef.current = null;
    promptHistoryDraftRef.current = "";
    voiceStopRequestedRef.current = false;
    voiceBaseTextRef.current = textInput.value ?? "";
    voiceLatestTextRef.current = voiceBaseTextRef.current;
    startVoiceRecognition({ focusAfterStart: true });
  }, [
    abortInputPolishRequest,
    composerLocked,
    speechRecognitionConstructor,
    startVoiceRecognition,
    stopVoiceInput,
    t.inputBox.voiceInputUnsupported,
    textInput,
    voiceListening,
  ]);

  useEffect(() => {
    if (composerLocked && voiceListening) {
      stopVoiceInput();
    }
  }, [composerLocked, stopVoiceInput, voiceListening]);

  useEffect(() => {
    return () => abortVoiceInput();
  }, [abortVoiceInput, threadId]);

  useEffect(() => {
    setSkillSuggestionIndex(0);
  }, [slashSkillQuery, skillSuggestions.length]);

  const applySkillSuggestion = useCallback(
    (suggestion: SlashSuggestion) => {
      if (suggestion.kind === "skill") {
        setSelectedSlashSkill(suggestion);
        textInput.setInput("");
        setDismissedSkillSuggestionValue(null);
        requestAnimationFrame(() => {
          focusContentEditableEnd(inlineSkillTextRef.current);
        });
        return;
      }

      const nextValue = `/${suggestion.name} `;
      textInput.setInput(nextValue);
      setDismissedSkillSuggestionValue(nextValue);
      requestAnimationFrame(() => {
        const textarea = textareaRef.current;
        if (!textarea) {
          return;
        }
        textarea.focus();
        textarea.setSelectionRange(nextValue.length, nextValue.length);
      });
    },
    [textInput],
  );

  const handleSkillSuggestionKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      if (!showSkillSuggestions) {
        return;
      }

      if (event.key === "ArrowDown") {
        event.preventDefault();
        setSkillSuggestionIndex(
          (index) => (index + 1) % skillSuggestions.length,
        );
        return;
      }

      if (event.key === "ArrowUp") {
        event.preventDefault();
        setSkillSuggestionIndex(
          (index) =>
            (index - 1 + skillSuggestions.length) % skillSuggestions.length,
        );
        return;
      }

      if (event.key === "Enter" || event.key === "Tab") {
        if (event.shiftKey) {
          return;
        }
        event.preventDefault();
        const selectedSkill = skillSuggestions[skillSuggestionIndex];
        if (selectedSkill) {
          applySkillSuggestion(selectedSkill);
        }
        return;
      }

      if (event.key === "Escape") {
        event.preventDefault();
        setDismissedSkillSuggestionValue(textInput.value);
      }
    },
    [
      applySkillSuggestion,
      showSkillSuggestions,
      skillSuggestionIndex,
      skillSuggestions,
      textInput.value,
    ],
  );

  const setPromptHistoryValue = useCallback(
    (value: string) => {
      textInput.setInput(value);
      requestAnimationFrame(() => {
        const textarea = textareaRef.current;
        if (!textarea) {
          return;
        }
        textarea.focus();
        textarea.setSelectionRange(value.length, value.length);
      });
    },
    [textInput],
  );

  const handlePolishInput = useCallback(async () => {
    if (inputPolishDisabled) {
      return;
    }

    const originalText = textInput.value ?? "";
    const controller = new AbortController();
    inputPolishRequestRef.current.controller?.abort();
    const sequence = inputPolishRequestRef.current.sequence + 1;
    inputPolishRequestRef.current = {
      controller,
      sequence,
    };
    setPolishingInput(true);

    try {
      const result = await polishInputDraft(
        {
          text: originalText,
          locale,
          thread_id: threadId,
        },
        { signal: controller.signal },
      );

      const isCurrentRequest =
        inputPolishRequestRef.current.controller === controller &&
        inputPolishRequestRef.current.sequence === sequence &&
        !controller.signal.aborted;
      if (!isCurrentRequest || (textInput.value ?? "") !== originalText) {
        return;
      }

      const rewrittenText = result.rewritten_text.trim();
      if (!rewrittenText || !result.changed) {
        toast.info(t.inputBox.inputPolishNoChanges);
        return;
      }

      // Applying the rewrite replaces the draft outside the textarea change
      // handler, so clear any in-progress history browse state; otherwise a
      // stale index would let the next ArrowDown overwrite the rewrite.
      promptHistoryIndexRef.current = null;
      promptHistoryDraftRef.current = "";
      setPromptHistoryValue(rewrittenText);
      setInputPolishUndo({
        originalText,
        rewrittenText,
      });
    } catch (error) {
      const isCurrentRequest =
        inputPolishRequestRef.current.controller === controller &&
        inputPolishRequestRef.current.sequence === sequence;
      if (isAbortError(error) || !isCurrentRequest) {
        return;
      }
      toast.error(
        error instanceof Error ? error.message : t.inputBox.inputPolishFailed,
      );
    } finally {
      if (
        inputPolishRequestRef.current.controller === controller &&
        inputPolishRequestRef.current.sequence === sequence
      ) {
        inputPolishRequestRef.current.controller = null;
        setPolishingInput(false);
      }
    }
  }, [
    inputPolishDisabled,
    locale,
    setPromptHistoryValue,
    t.inputBox.inputPolishFailed,
    t.inputBox.inputPolishNoChanges,
    textInput,
    threadId,
  ]);

  const handleUndoInputPolish = useCallback(() => {
    if (!inputPolishUndoAvailable || inputPolishUndo === null) {
      return;
    }
    promptHistoryIndexRef.current = null;
    promptHistoryDraftRef.current = "";
    setPromptHistoryValue(inputPolishUndo.originalText);
    setInputPolishUndo(null);
  }, [inputPolishUndo, inputPolishUndoAvailable, setPromptHistoryValue]);

  const handlePromptHistoryKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      if (
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.shiftKey ||
        isIMEComposing(event) ||
        selectedSlashSkill ||
        promptHistory.length === 0 ||
        (event.key !== "ArrowUp" && event.key !== "ArrowDown")
      ) {
        return;
      }

      const currentValue = textInput.value ?? "";
      const currentHistoryIndex = promptHistoryIndexRef.current;
      const isBrowsingHistory = currentHistoryIndex !== null;

      if (!isBrowsingHistory && currentValue.length > 0) {
        return;
      }

      if (event.key === "ArrowUp") {
        event.preventDefault();
        const nextIndex = isBrowsingHistory
          ? Math.max(currentHistoryIndex - 1, 0)
          : promptHistory.length - 1;
        if (!isBrowsingHistory) {
          promptHistoryDraftRef.current = currentValue;
        }
        promptHistoryIndexRef.current = nextIndex;
        setPromptHistoryValue(promptHistory[nextIndex] ?? "");
        return;
      }

      if (!isBrowsingHistory) {
        return;
      }

      event.preventDefault();
      if (currentHistoryIndex >= promptHistory.length - 1) {
        promptHistoryIndexRef.current = null;
        setPromptHistoryValue(promptHistoryDraftRef.current);
        promptHistoryDraftRef.current = "";
        return;
      }

      const nextIndex = currentHistoryIndex + 1;
      promptHistoryIndexRef.current = nextIndex;
      setPromptHistoryValue(promptHistory[nextIndex] ?? "");
    },
    [promptHistory, selectedSlashSkill, setPromptHistoryValue, textInput.value],
  );

  const handleSelectedSlashSkillKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      if (
        event.key !== "Backspace" ||
        !selectedSlashSkill ||
        textInput.value.length > 0 ||
        isIMEComposing(event)
      ) {
        return;
      }

      event.preventDefault();
      setSelectedSlashSkill(null);
      requestAnimationFrame(() => {
        textareaRef.current?.focus();
      });
    },
    [selectedSlashSkill, textInput.value],
  );

  const handlePromptTextareaKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      handleSkillSuggestionKeyDown(event);
      if (event.defaultPrevented) {
        return;
      }
      handleSelectedSlashSkillKeyDown(event);
      if (event.defaultPrevented) {
        return;
      }
      handlePromptHistoryKeyDown(event);
    },
    [
      handlePromptHistoryKeyDown,
      handleSelectedSlashSkillKeyDown,
      handleSkillSuggestionKeyDown,
    ],
  );

  const handlePromptTextareaChange = useCallback(
    (event: ChangeEvent<HTMLTextAreaElement>) => {
      if (voiceListening) {
        abortVoiceInput();
      }
      abortInputPolishRequest();
      setInputPolishUndo(null);
      promptHistoryIndexRef.current = null;
      promptHistoryDraftRef.current = "";
      scheduleDraftSave({
        text: event.currentTarget.value,
        skillName:
          selectedSlashSkill?.kind === "skill" ? selectedSlashSkill.name : null,
      });
    },
    [
      abortInputPolishRequest,
      abortVoiceInput,
      scheduleDraftSave,
      selectedSlashSkill,
      voiceListening,
    ],
  );

  const updateInlineSkillTextInput = useCallback(
    (element: HTMLElement) => {
      if (voiceListening) {
        abortVoiceInput();
      }
      promptHistoryIndexRef.current = null;
      promptHistoryDraftRef.current = "";
      const nextText = element.textContent ?? "";
      textInput.setInput(nextText);
      scheduleDraftSave({
        text: nextText,
        skillName:
          selectedSlashSkill?.kind === "skill" ? selectedSlashSkill.name : null,
      });
    },
    [
      abortVoiceInput,
      scheduleDraftSave,
      selectedSlashSkill,
      textInput,
      voiceListening,
    ],
  );

  useEffect(() => {
    if (!selectedSlashSkill) {
      return;
    }

    const element = inlineSkillTextRef.current;
    if (element && element.textContent !== textInput.value) {
      element.textContent = textInput.value;
    }
  }, [selectedSlashSkill, textInput.value]);

  const handleInlineSkillInput = useCallback(
    (event: FormEvent<HTMLSpanElement>) => {
      updateInlineSkillTextInput(event.currentTarget);
    },
    [updateInlineSkillTextInput],
  );

  const handleInlineSkillPaste = useCallback(
    (event: ClipboardEvent<HTMLSpanElement>) => {
      const pastedFiles = Array.from(event.clipboardData.items)
        .filter((item) => item.kind === "file")
        .flatMap((item) => {
          const file = item.getAsFile();
          return file ? [file] : [];
        });

      if (pastedFiles.length > 0) {
        event.preventDefault();
        const { accepted, message } = splitUnsupportedUploadFiles(pastedFiles);
        if (message) {
          toast.error(message);
        }
        if (accepted.length > 0) {
          attachments.add(accepted);
        }
        return;
      }

      const text = event.clipboardData.getData("text/plain");
      if (!text) {
        return;
      }

      event.preventDefault();
      if (insertPlainTextAtSelection(event.currentTarget, text)) {
        updateInlineSkillTextInput(event.currentTarget);
      }
    },
    [attachments, updateInlineSkillTextInput],
  );

  const handleInlineSkillKeyDown = useCallback(
    (event: KeyboardEvent<HTMLSpanElement>) => {
      // The catalog can be reopened from here, so its navigation keys must win
      // over Enter-to-submit. Skip it mid-composition, where Enter belongs to
      // the IME candidate rather than the list.
      if (!isIMEComposing(event, inlineSkillComposingRef.current)) {
        handleSkillSuggestionKeyDown(event);
        if (event.defaultPrevented) {
          return;
        }
      }

      handleSelectedSlashSkillKeyDown(event);
      if (event.defaultPrevented) {
        return;
      }

      if (event.key !== "Enter") {
        return;
      }

      if (isIMEComposing(event, inlineSkillComposingRef.current)) {
        return;
      }

      event.preventDefault();

      if (event.shiftKey) {
        if (insertPlainTextAtSelection(event.currentTarget, "\n")) {
          updateInlineSkillTextInput(event.currentTarget);
        }
        return;
      }

      event.currentTarget.closest("form")?.requestSubmit();
    },
    [
      handleSelectedSlashSkillKeyDown,
      handleSkillSuggestionKeyDown,
      updateInlineSkillTextInput,
    ],
  );

  const clearSelectedSlashSkill = useCallback(() => {
    setSelectedSlashSkill(null);
    requestAnimationFrame(() => {
      textareaRef.current?.focus();
    });
  }, []);

  const showFollowups =
    !disabled &&
    !isWelcomeMode &&
    !showSkillSuggestions &&
    !selectedSlashSkill &&
    !followupsHidden &&
    // Never show stale follow-up chips while a turn is streaming: a message
    // sent before the previous response finished would otherwise leave the
    // old chips (and the lone close button) overlapping the input box.
    status !== "streaming" &&
    (followupsLoading || followups.length > 0);

  useEffect(() => {
    onFollowupsVisibilityChange?.(showFollowups);
  }, [onFollowupsVisibilityChange, showFollowups]);

  useEffect(() => {
    return () => onFollowupsVisibilityChange?.(false);
  }, [onFollowupsVisibilityChange]);

  useEffect(() => {
    messagesRef.current = thread.messages;
  }, [thread.messages]);

  useEffect(() => {
    const streaming = status === "streaming";
    const wasStreaming = wasStreamingRef.current;
    wasStreamingRef.current = streaming;
    if (!wasStreaming || streaming) {
      return;
    }

    // The turn was interrupted by the user, so skip generating follow-ups for
    // this half-finished response.
    if (stoppedByUserRef.current) {
      stoppedByUserRef.current = false;
      return;
    }

    if (disabled || isMock) {
      return;
    }

    const lastAi = [...messagesRef.current]
      .reverse()
      .find((m) => m.type === "ai");
    const lastAiId = lastAi?.id ?? null;
    if (!lastAiId || lastAiId === lastGeneratedForAiIdRef.current) {
      return;
    }
    if (!suggestionsConfigLoaded) {
      return;
    }
    lastGeneratedForAiIdRef.current = lastAiId;

    const recent = messagesRef.current
      .filter((m) => m.type === "human" || m.type === "ai")
      .filter((m) => !isHiddenFromUIMessage(m))
      .map((m) => {
        const role = m.type === "human" ? "user" : "assistant";
        const content = textOfMessage(m) ?? "";
        return { role, content };
      })
      .filter((m) => m.content.trim().length > 0)
      .slice(-6);

    if (recent.length === 0) {
      return;
    }

    if (!suggestionsEnabled) {
      setFollowups([]);
      return;
    }

    const controller = new AbortController();
    setFollowupsHidden(false);
    setFollowupsLoading(true);
    setFollowups([]);

    fetch(`${getBackendBaseURL()}/api/threads/${threadId}/suggestions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        messages: recent,
        locale,
        n: maxFollowupSuggestions,
        model_name: context.model_name ?? undefined,
      }),
      signal: controller.signal,
    })
      .then(async (res) => {
        if (!res.ok) {
          return { suggestions: [] as string[] };
        }
        return (await res.json()) as { suggestions?: string[] };
      })
      .then((data) => {
        const suggestions = (data.suggestions ?? [])
          .map((s) => (typeof s === "string" ? s.trim() : ""))
          .filter((s) => s.length > 0)
          .slice(0, maxFollowupSuggestions);
        setFollowups(suggestions);
      })
      .catch(() => {
        setFollowups([]);
      })
      .finally(() => {
        setFollowupsLoading(false);
      });

    return () => controller.abort();
  }, [
    context.model_name,
    disabled,
    isMock,
    locale,
    maxFollowupSuggestions,
    status,
    suggestionsConfigLoaded,
    suggestionsEnabled,
    threadId,
  ]);

  return (
    <div
      ref={promptRootRef}
      className={cn(
        "relative flex min-w-0 flex-col",
        isWelcomeMode ? "gap-4" : "gap-2",
      )}
    >
      {showFollowups && (
        <div className="flex items-center justify-center pb-1">
          <div className="flex items-center gap-2">
            {followupsLoading ? (
              <div className="text-muted-foreground bg-background/80 rounded-full border px-4 py-1.5 text-xs backdrop-blur-sm">
                {t.inputBox.followupLoading}
              </div>
            ) : (
              <Suggestions className="w-fit items-center">
                {followups.map((s) => (
                  <Suggestion
                    key={s}
                    className="py-1.5"
                    suggestion={s}
                    onClick={() => handleFollowupClick(s)}
                  />
                ))}
                <Button
                  aria-label={t.common.close}
                  className="text-muted-foreground h-auto cursor-pointer rounded-full px-2.5 py-1.5 text-xs font-normal"
                  variant="outline"
                  size="sm"
                  type="button"
                  onClick={() => setFollowupsHidden(true)}
                >
                  <XIcon className="size-4" />
                </Button>
              </Suggestions>
            )}
          </div>
        </div>
      )}
      {showSkillSuggestions && (
        <div className="absolute right-0 bottom-full left-0 z-40 mb-2 px-1">
          <div
            aria-label="Skill suggestions"
            className="bg-popover/95 text-popover-foreground border-border max-h-72 overflow-y-auto rounded-xl border p-1 shadow-lg backdrop-blur-sm"
            role="listbox"
          >
            {skillSuggestions.map((suggestion, index) => {
              const selected = index === skillSuggestionIndex;
              return (
                <button
                  aria-selected={selected}
                  className={cn(
                    "flex min-h-12 w-full min-w-0 cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-left transition-colors",
                    selected
                      ? "bg-accent text-accent-foreground"
                      : "text-popover-foreground hover:bg-accent/70 hover:text-accent-foreground",
                  )}
                  key={`${suggestion.kind}:${suggestion.name}`}
                  onClick={() => applySkillSuggestion(suggestion)}
                  onMouseDown={(event) => event.preventDefault()}
                  onMouseEnter={() => setSkillSuggestionIndex(index)}
                  role="option"
                  type="button"
                >
                  {suggestion.kind === "builtin" ? (
                    <TargetIcon className="text-muted-foreground size-4 shrink-0" />
                  ) : (
                    <SparklesIcon className="text-muted-foreground size-4 shrink-0" />
                  )}
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium">
                      /{suggestion.name}
                    </span>
                    {suggestion.description && (
                      <span className="text-muted-foreground block truncate text-xs">
                        {suggestion.description}
                      </span>
                    )}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}
      <PromptInput
        className={cn(
          "bg-background/85 relative z-10 rounded-2xl backdrop-blur-sm transition-all duration-300 ease-out *:data-[slot='input-group']:rounded-2xl",
          polishingInput &&
            "shadow-primary/10 ring-primary/25 shadow-lg ring-1",
          className,
        )}
        disabled={composerLocked}
        globalDrop={canAddAttachments}
        onDropCapture={
          canAddAttachments
            ? undefined
            : (event) => {
                if (Array.from(event.dataTransfer.types).includes("Files")) {
                  event.preventDefault();
                  event.stopPropagation();
                }
              }
        }
        onPasteCapture={(event) => {
          if (
            event.clipboardData.files.length ||
            Array.from(event.clipboardData.items).some(
              (item) => item.kind === "file",
            )
          ) {
            if (!canAddAttachments) {
              event.preventDefault();
              event.stopPropagation();
            }
            return;
          }
          const target = event.target;
          if (
            !composerLocked &&
            target instanceof HTMLElement &&
            (target.tagName === "TEXTAREA" ||
              target.closest('[contenteditable="true"]'))
          ) {
            void references.pasted(
              event.clipboardData.getData("text/plain"),
              target,
              readInputText,
              setTextInput,
            );
          }
        }}
        multiple
        onSubmit={handleSubmit}
        {...props}
        onKeyDownCapture={(event) => {
          props.onKeyDownCapture?.(event);
          if (
            event.defaultPrevented ||
            !showRecording ||
            isIMEComposing(event) ||
            event.repeat
          )
            return;
          if (
            event.ctrlKey &&
            !event.metaKey &&
            !event.altKey &&
            !event.shiftKey &&
            event.key.toLowerCase() === "m"
          ) {
            event.preventDefault();
            event.stopPropagation();
            toggleRecording();
          } else if (recording && event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            abortRecording();
          } else if (
            recording &&
            event.key === "Enter" &&
            !event.shiftKey &&
            (event.target === textareaRef.current ||
              (event.target instanceof Node &&
                inlineSkillTextRef.current?.contains(event.target)))
          ) {
            event.preventDefault();
            event.stopPropagation();
            stopRecording();
          }
        }}
        onInputCapture={(event) => {
          const target = event.target;
          if (
            target instanceof HTMLElement &&
            (target.tagName === "TEXTAREA" ||
              target.closest('[role="textbox"]'))
          ) {
            editRevision.current++;
          }
          props.onInputCapture?.(event);
        }}
      >
        {polishingInput && (
          <div
            aria-hidden="true"
            className="border-primary/30 bg-primary/5 pointer-events-auto absolute inset-0 z-20 animate-pulse cursor-wait rounded-2xl border opacity-80"
          />
        )}
        {extraHeader && (
          <div className="absolute top-0 right-0 left-0 z-10">
            <div className="absolute right-0 bottom-0 left-0 flex items-center justify-center">
              {extraHeader}
            </div>
          </div>
        )}
        <PromptInputHeader className="flex-wrap px-3 pt-3 pb-0 empty:hidden">
          <VoiceInputStatus phase={recordingPhase} onCancel={abortRecording} />
          {references.references.map((reference) => {
            const title =
              reference.title ?? t.inputBox.conversationReference.untitled;
            return (
              <span
                key={reference.id}
                className="bg-muted inline-flex max-w-full items-center gap-1 rounded-md px-2 text-sm"
              >
                <span className="truncate">
                  {t.inputBox.conversationReference.label(title)}
                </span>
                <button
                  type="button"
                  aria-label={t.inputBox.conversationReference.remove(title)}
                  onClick={() => references.remove([reference])}
                  className="shrink-0 px-1"
                >
                  ×
                </button>
              </span>
            );
          })}
          {modelSubmitError && (
            <div
              role="status"
              className="text-muted-foreground flex w-full items-center gap-2 text-sm"
              data-testid="model-availability"
            >
              <span>{modelSubmitError}</span>
              {modelsError && (
                <button
                  type="button"
                  className="underline"
                  disabled={modelsFetching}
                  onClick={() => void reloadModels()}
                >
                  {t.inputBox.modelsRetry}
                </button>
              )}
            </div>
          )}
          {user && continued.draft && continued.draft.missing.length > 0 && (
            <RetryContinuedFiles
              key={JSON.stringify([user.id, threadId, continued.draft.request])}
              account={user.id}
              thread={threadId}
              draft={continued.draft}
            />
          )}
          {imports.chips.map((chip) => (
            <div
              key={chip.file.path}
              className="flex max-w-72 items-center gap-2 rounded border px-2 py-1 text-sm"
            >
              <div className="min-w-0">
                <div className="truncate">{chip.file.filename}</div>
                <div className="text-muted-foreground truncate text-xs">
                  {t.inputBox.conversationFile.from(chip.sourceTitle)}
                </div>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label={t.agentInstances.remove + " " + chip.file.filename}
                onClick={() => imports.remove([chip])}
              >
                <XIcon />
              </Button>
            </div>
          ))}
          {agentFiles?.content}
          <PromptInputAttachments className="contents p-0">
            {(attachment) =>
              (!agentFiles ||
                agentFiles.pendingPartIds.includes(attachment.id)) && (
                <div className="max-w-60">
                  <PromptInputAttachment data={attachment} />
                  {refused.failures[attachment.id] && (
                    <div className="text-destructive mt-1 text-xs">
                      <FilesStateNotice
                        refusal={refused.failures[attachment.id]!}
                        area="upload"
                        filename={attachment.filename}
                      />
                    </div>
                  )}
                </div>
              )
            }
          </PromptInputAttachments>
          {steering &&
            (attachmentParts.length > 0 || restoredFileCount > 0) && (
              <p className="text-muted-foreground w-full text-xs" role="status">
                {t.inputBox.runInputSteerTextOnly}
              </p>
            )}
          {polishingInput && (
            <div
              aria-live="polite"
              className="text-primary bg-primary/10 border-primary/20 relative z-30 flex min-h-(--control-target-size) items-center gap-1.5 rounded-full border py-0 pr-1 pl-2.5 text-xs font-medium"
              role="status"
            >
              <Loader2Icon className="size-3 animate-spin" />
              {t.inputBox.inputPolishing}
              <button
                aria-label={t.inputBox.inputPolishCancel}
                className="hover:bg-primary/20 focus-visible:ring-primary/40 control-target -mr-0.5 ml-0.5 flex shrink-0 cursor-pointer items-center justify-center rounded-full transition-colors focus-visible:ring-2 focus-visible:outline-none"
                data-testid="cancel-polish-input-button"
                onClick={abortInputPolishRequest}
                type="button"
              >
                <XIcon className="size-3" />
              </button>
            </div>
          )}
          {sidecar && sidecar.conversationQuotes.length > 0 && (
            <ReferenceAttachmentSummary
              references={sidecar.conversationQuotes}
              testId="conversation-quote-attachment"
              onClear={() => sidecar.clearConversationQuotes()}
            />
          )}
        </PromptInputHeader>
        <div className="min-h-16 w-full min-w-0 px-3 py-3">
          {selectedSlashSkill ? (
            <div
              className="max-h-48 min-h-6 w-full min-w-0 cursor-text overflow-y-auto text-base leading-6 break-all whitespace-pre-wrap md:text-sm"
              onClick={(event) => {
                if (event.target === event.currentTarget) {
                  focusContentEditableEnd(inlineSkillTextRef.current);
                }
              }}
            >
              <SlashSkillChip
                name={selectedSlashSkill.name}
                className="mr-2 max-w-[min(11rem,45%)] align-top"
                onRemove={clearSelectedSlashSkill}
              />
              <span
                aria-label={t.inputBox.placeholder}
                aria-multiline="true"
                contentEditable={!composerLocked}
                data-empty={textInput.value.length === 0}
                data-placeholder={t.inputBox.placeholder}
                data-slot="input-group-control"
                onBlur={() => setTextareaFocused(false)}
                onCompositionEnd={() => {
                  inlineSkillComposingRef.current = false;
                }}
                onCompositionStart={() => {
                  inlineSkillComposingRef.current = true;
                }}
                onFocus={() => setTextareaFocused(true)}
                onInput={handleInlineSkillInput}
                onKeyDown={handleInlineSkillKeyDown}
                onPaste={handleInlineSkillPaste}
                aria-placeholder={t.inputBox.placeholder}
                ref={inlineSkillTextRef}
                role="textbox"
                suppressContentEditableWarning
                className={cn(
                  "outline-none",
                  "before:text-muted-foreground before:pointer-events-none",
                  "data-[empty=true]:before:content-[attr(data-placeholder)]",
                  composerLocked && "cursor-not-allowed opacity-50",
                )}
                tabIndex={composerLocked ? -1 : 0}
              />
            </div>
          ) : (
            <PromptInputTextarea
              className="min-h-6! w-full min-w-0 p-0! leading-6!"
              disabled={composerLocked}
              placeholder={t.inputBox.placeholder}
              autoFocus={autoFocus}
              defaultValue={initialValue}
              onBlur={() => setTextareaFocused(false)}
              onChange={handlePromptTextareaChange}
              onFocus={() => setTextareaFocused(true)}
              onKeyDown={handlePromptTextareaKeyDown}
              ref={textareaRef}
            />
          )}
        </div>
        <PromptInputFooter className="flex flex-wrap gap-2 sm:flex-nowrap">
          <PromptInputTools className="min-w-0 flex-1 flex-wrap">
            {allowAttachments && (
              <AddAttachmentsButton
                className="px-2!"
                disabled={!canAddAttachments}
                unavailable={attachmentsUnavailable}
                disabledReason={
                  steering ? t.inputBox.runInputSteerTextOnly : undefined
                }
                uploadLimits={queueing ? configuredUploadLimits : uploadLimits}
                agentName={agentFiles?.name}
                agentPrivate={agentFiles?.private}
                openPicker={
                  !busyComposer &&
                  conversationFilePicker &&
                  user?.id &&
                  !isMockThread
                    ? () =>
                        setOpenPicker((previous) => ({
                          owner: imports.owner,
                          request: (previous?.request ?? 0) + 1,
                        }))
                    : undefined
                }
                pickerFull={
                  configuredUploadLimits !== undefined &&
                  restoredFileCount + attachmentParts.length >=
                    configuredUploadLimits.max_files
                }
              />
            )}
            {!busyComposer &&
              conversationFilePicker &&
              user?.id &&
              !isMockThread &&
              openPicker?.owner === imports.owner &&
              (!!agentFiles ||
                (!composerLocked && !attachmentsUnavailable)) && (
                <ConversationFilePicker
                  key={pickerScope}
                  account={user.id}
                  agentReadAllowed={hasCeiling(user.permissions, "agents:read")}
                  openRequest={openPicker.request}
                  destination={destination}
                  maxBytes={
                    !agentFiles && uploadLimits
                      ? Math.min(
                          uploadLimits.max_file_size,
                          Math.max(
                            0,
                            uploadLimits.max_total_size -
                              attachmentParts.reduce(
                                (total, part) => total + (part.file?.size ?? 0),
                                0,
                              ),
                          ),
                        )
                      : undefined
                  }
                  close={() => setOpenPicker(null)}
                  onSaved={(file, sourceTitle) => {
                    if (agentFiles) {
                      agentFiles.restoreFiles([file]);
                    } else if (sourceTitle !== undefined) {
                      imports.add(file, sourceTitle);
                    }
                  }}
                />
              )}
            {!showRecording && (
              <VoiceInputButton
                disabled={composerLocked}
                listening={voiceListening}
                supported={voiceInputSupported}
                onToggle={toggleVoiceInput}
              />
            )}
            <Tooltip
              content={
                polishingInput
                  ? t.inputBox.inputPolishing
                  : inputPolishUndoAvailable
                    ? t.inputBox.inputPolishUndo
                    : t.inputBox.inputPolish
              }
            >
              <PromptInputButton
                aria-label={
                  inputPolishUndoAvailable
                    ? t.inputBox.inputPolishUndo
                    : t.inputBox.inputPolish
                }
                className="px-2!"
                data-testid="polish-input-button"
                disabled={inputPolishDisabled}
                onClick={
                  inputPolishUndoAvailable
                    ? handleUndoInputPolish
                    : handlePolishInput
                }
              >
                {polishingInput ? (
                  <Loader2Icon className="size-3 animate-spin" />
                ) : inputPolishUndoAvailable ? (
                  <Undo2Icon className="size-3" />
                ) : (
                  <SparklesIcon className="size-3" />
                )}
              </PromptInputButton>
            </Tooltip>
            <PromptInputActionMenu>
              <ModeHoverGuide
                mode={
                  context.mode === "flash" ||
                  context.mode === "thinking" ||
                  context.mode === "pro" ||
                  context.mode === "ultra"
                    ? context.mode
                    : "flash"
                }
              >
                <PromptInputActionMenuTrigger
                  className="max-w-28 gap-1! px-2! sm:max-w-none"
                  disabled={composerLocked}
                >
                  <div>
                    {context.mode === "flash" && <ZapIcon className="size-3" />}
                    {context.mode === "thinking" && (
                      <LightbulbIcon className="size-3" />
                    )}
                    {context.mode === "pro" && (
                      <GraduationCapIcon className="size-3" />
                    )}
                    {context.mode === "ultra" && (
                      <RocketIcon className="size-3 text-[#dabb5e]" />
                    )}
                  </div>
                  <div
                    className={cn(
                      "truncate text-xs font-normal",
                      context.mode === "ultra" ? "golden-text" : "",
                    )}
                  >
                    {(context.mode === "flash" && t.inputBox.flashMode) ||
                      (context.mode === "thinking" &&
                        t.inputBox.reasoningMode) ||
                      (context.mode === "pro" && t.inputBox.proMode) ||
                      (context.mode === "ultra" && t.inputBox.ultraMode)}
                  </div>
                </PromptInputActionMenuTrigger>
              </ModeHoverGuide>
              <PromptInputActionMenuContent className="w-80">
                <DropdownMenuGroup>
                  <DropdownMenuLabel className="text-muted-foreground text-xs">
                    {t.inputBox.mode}
                  </DropdownMenuLabel>
                  <PromptInputActionMenu>
                    <PromptInputActionMenuItem
                      className={cn(
                        context.mode === "flash"
                          ? "text-accent-foreground"
                          : "text-muted-foreground/65",
                      )}
                      onSelect={() => handleModeSelect("flash")}
                    >
                      <div className="flex flex-col gap-2">
                        <div className="flex items-center gap-1 font-bold">
                          <ZapIcon
                            className={cn(
                              "mr-2 size-4",
                              context.mode === "flash" &&
                                "text-accent-foreground",
                            )}
                          />
                          {t.inputBox.flashMode}
                        </div>
                        <div className="pl-7 text-xs">
                          {t.inputBox.flashModeDescription}
                        </div>
                      </div>
                      {context.mode === "flash" ? (
                        <CheckIcon className="ml-auto size-4" />
                      ) : (
                        <div className="ml-auto size-4" />
                      )}
                    </PromptInputActionMenuItem>
                    {offersReasoningMode(selectedModel) && (
                      <PromptInputActionMenuItem
                        className={cn(
                          context.mode === "thinking"
                            ? "text-accent-foreground"
                            : "text-muted-foreground/65",
                        )}
                        onSelect={() => handleModeSelect("thinking")}
                      >
                        <div className="flex flex-col gap-2">
                          <div className="flex items-center gap-1 font-bold">
                            <LightbulbIcon
                              className={cn(
                                "mr-2 size-4",
                                context.mode === "thinking" &&
                                  "text-accent-foreground",
                              )}
                            />
                            {t.inputBox.reasoningMode}
                          </div>
                          <div className="pl-7 text-xs">
                            {t.inputBox.reasoningModeDescription}
                          </div>
                        </div>
                        {context.mode === "thinking" ? (
                          <CheckIcon className="ml-auto size-4" />
                        ) : (
                          <div className="ml-auto size-4" />
                        )}
                      </PromptInputActionMenuItem>
                    )}
                    <PromptInputActionMenuItem
                      className={cn(
                        context.mode === "pro"
                          ? "text-accent-foreground"
                          : "text-muted-foreground/65",
                      )}
                      onSelect={() => handleModeSelect("pro")}
                    >
                      <div className="flex flex-col gap-2">
                        <div className="flex items-center gap-1 font-bold">
                          <GraduationCapIcon
                            className={cn(
                              "mr-2 size-4",
                              context.mode === "pro" &&
                                "text-accent-foreground",
                            )}
                          />
                          {t.inputBox.proMode}
                        </div>
                        <div className="pl-7 text-xs">
                          {t.inputBox.proModeDescription}
                        </div>
                      </div>
                      {context.mode === "pro" ? (
                        <CheckIcon className="ml-auto size-4" />
                      ) : (
                        <div className="ml-auto size-4" />
                      )}
                    </PromptInputActionMenuItem>
                    <PromptInputActionMenuItem
                      className={cn(
                        context.mode === "ultra"
                          ? "text-accent-foreground"
                          : "text-muted-foreground/65",
                      )}
                      onSelect={() => handleModeSelect("ultra")}
                    >
                      <div className="flex flex-col gap-2">
                        <div className="flex items-center gap-1 font-bold">
                          <RocketIcon
                            className={cn(
                              "mr-2 size-4",
                              context.mode === "ultra" && "text-[#dabb5e]",
                            )}
                          />
                          <div
                            className={cn(
                              context.mode === "ultra" && "golden-text",
                            )}
                          >
                            {t.inputBox.ultraMode}
                          </div>
                        </div>
                        <div className="pl-7 text-xs">
                          {t.inputBox.ultraModeDescription}
                        </div>
                      </div>
                      {context.mode === "ultra" ? (
                        <CheckIcon className="ml-auto size-4" />
                      ) : (
                        <div className="ml-auto size-4" />
                      )}
                    </PromptInputActionMenuItem>
                  </PromptInputActionMenu>
                </DropdownMenuGroup>
              </PromptInputActionMenuContent>
            </PromptInputActionMenu>
            {supportReasoningEffort &&
              (agentReasoning?.thinking_enabled ??
                context.mode !== "flash") && (
                <PromptInputActionMenu>
                  <PromptInputActionMenuTrigger
                    className="hidden gap-1! px-2! sm:inline-flex"
                    disabled={composerLocked}
                  >
                    <div className="text-xs font-normal">
                      {t.inputBox.reasoningEffort}:
                      {displayedEffort === "minimal" &&
                        " " + t.inputBox.reasoningEffortMinimal}
                      {displayedEffort === "low" &&
                        " " + t.inputBox.reasoningEffortLow}
                      {(displayedEffort === "medium" || !displayedEffort) &&
                        " " + t.inputBox.reasoningEffortMedium}
                      {displayedEffort === "high" &&
                        " " + t.inputBox.reasoningEffortHigh}
                    </div>
                  </PromptInputActionMenuTrigger>
                  <PromptInputActionMenuContent className="w-70">
                    <DropdownMenuGroup>
                      <DropdownMenuLabel className="text-muted-foreground text-xs">
                        {t.inputBox.reasoningEffort}
                      </DropdownMenuLabel>
                      <PromptInputActionMenu>
                        <PromptInputActionMenuItem
                          className={cn(
                            displayedEffort === "minimal"
                              ? "text-accent-foreground"
                              : "text-muted-foreground/65",
                          )}
                          onSelect={() =>
                            handleReasoningEffortSelect("minimal")
                          }
                        >
                          <div className="flex flex-col gap-2">
                            <div className="flex items-center gap-1 font-bold">
                              {t.inputBox.reasoningEffortMinimal}
                            </div>
                            <div className="pl-2 text-xs">
                              {t.inputBox.reasoningEffortMinimalDescription}
                            </div>
                          </div>
                          {displayedEffort === "minimal" ? (
                            <CheckIcon className="ml-auto size-4" />
                          ) : (
                            <div className="ml-auto size-4" />
                          )}
                        </PromptInputActionMenuItem>
                        <PromptInputActionMenuItem
                          className={cn(
                            displayedEffort === "low"
                              ? "text-accent-foreground"
                              : "text-muted-foreground/65",
                          )}
                          onSelect={() => handleReasoningEffortSelect("low")}
                        >
                          <div className="flex flex-col gap-2">
                            <div className="flex items-center gap-1 font-bold">
                              {t.inputBox.reasoningEffortLow}
                            </div>
                            <div className="pl-2 text-xs">
                              {t.inputBox.reasoningEffortLowDescription}
                            </div>
                          </div>
                          {displayedEffort === "low" ? (
                            <CheckIcon className="ml-auto size-4" />
                          ) : (
                            <div className="ml-auto size-4" />
                          )}
                        </PromptInputActionMenuItem>
                        <PromptInputActionMenuItem
                          className={cn(
                            displayedEffort === "medium" || !displayedEffort
                              ? "text-accent-foreground"
                              : "text-muted-foreground/65",
                          )}
                          onSelect={() => handleReasoningEffortSelect("medium")}
                        >
                          <div className="flex flex-col gap-2">
                            <div className="flex items-center gap-1 font-bold">
                              {t.inputBox.reasoningEffortMedium}
                            </div>
                            <div className="pl-2 text-xs">
                              {t.inputBox.reasoningEffortMediumDescription}
                            </div>
                          </div>
                          {displayedEffort === "medium" || !displayedEffort ? (
                            <CheckIcon className="ml-auto size-4" />
                          ) : (
                            <div className="ml-auto size-4" />
                          )}
                        </PromptInputActionMenuItem>
                        <PromptInputActionMenuItem
                          className={cn(
                            displayedEffort === "high"
                              ? "text-accent-foreground"
                              : "text-muted-foreground/65",
                          )}
                          onSelect={() => handleReasoningEffortSelect("high")}
                        >
                          <div className="flex flex-col gap-2">
                            <div className="flex items-center gap-1 font-bold">
                              {t.inputBox.reasoningEffortHigh}
                            </div>
                            <div className="pl-2 text-xs">
                              {t.inputBox.reasoningEffortHighDescription}
                            </div>
                          </div>
                          {displayedEffort === "high" ? (
                            <CheckIcon className="ml-auto size-4" />
                          ) : (
                            <div className="ml-auto size-4" />
                          )}
                        </PromptInputActionMenuItem>
                      </PromptInputActionMenu>
                    </DropdownMenuGroup>
                  </PromptInputActionMenuContent>
                </PromptInputActionMenu>
              )}
          </PromptInputTools>
          <PromptInputTools className="min-w-0 flex-wrap justify-end">
            {goalObjectiveCounter && (
              <span
                aria-label={t.inputBox.goalLengthCounter
                  .replace("{length}", () =>
                    String(goalObjectiveCounter.length),
                  )
                  .replace("{max}", () => String(goalObjectiveCounter.max))}
                className={cn(
                  "shrink-0 text-xs tabular-nums",
                  goalObjectiveCounter.overLimit
                    ? "text-destructive font-medium"
                    : "text-muted-foreground",
                )}
                data-testid="goal-length-counter"
              >
                {goalObjectiveCounter.length}/{goalObjectiveCounter.max}
              </span>
            )}
            <ModelSelector
              open={modelDialogOpen}
              onOpenChange={setModelDialogOpen}
            >
              <ModelSelectorTrigger asChild>
                <PromptInputButton
                  className="max-w-40 min-w-0 sm:max-w-56"
                  disabled={composerLocked}
                >
                  <div className="flex min-w-0 flex-col text-left">
                    <ModelSelectorName className="text-xs font-normal">
                      {selectedModel?.display_name ?? modelSubmitError}
                    </ModelSelectorName>
                  </div>
                </PromptInputButton>
              </ModelSelectorTrigger>
              <ModelSelectorContent>
                <ModelSelectorInput placeholder={t.inputBox.searchModels} />
                <ModelSelectorList>
                  {models.map((m) => (
                    <ModelSelectorItem
                      key={m.name}
                      value={m.name}
                      onSelect={() => handleModelSelect(m.name)}
                    >
                      <div className="flex min-w-0 flex-1 flex-col">
                        <ModelSelectorName>{m.display_name}</ModelSelectorName>
                        <span className="text-muted-foreground truncate text-[10px]">
                          {m.model}
                        </span>
                      </div>
                      {m.name === context.model_name ? (
                        <CheckIcon className="ml-auto size-4" />
                      ) : (
                        <div className="ml-auto size-4" />
                      )}
                    </ModelSelectorItem>
                  ))}
                </ModelSelectorList>
              </ModelSelectorContent>
            </ModelSelector>
            {busyComposer && (
              <>
                {allowBusySteer ? (
                  <PromptInputActionMenu>
                    <PromptInputActionMenuTrigger
                      aria-label={t.inputBox.runInputMode}
                      disabled={composerLocked}
                    >
                      {runInputMode === "queue"
                        ? t.inputBox.queueMode
                        : t.inputBox.steerMode}
                      <ChevronDownIcon className="ml-1 size-3" aria-hidden />
                    </PromptInputActionMenuTrigger>
                    <PromptInputActionMenuContent>
                      {(["queue", "steer"] as const).map((mode) => (
                        <PromptInputActionMenuItem
                          key={mode}
                          onSelect={() => setRunInputMode(mode)}
                        >
                          <div>
                            <div>
                              {mode === "queue"
                                ? t.inputBox.queueMode
                                : t.inputBox.steerMode}
                            </div>
                            <div className="text-muted-foreground text-xs">
                              {mode === "queue"
                                ? t.inputBox.queueModeHelp
                                : t.inputBox.steerModeHelp}
                            </div>
                          </div>
                          {runInputMode === mode && (
                            <CheckIcon className="ml-auto size-4" />
                          )}
                        </PromptInputActionMenuItem>
                      ))}
                    </PromptInputActionMenuContent>
                  </PromptInputActionMenu>
                ) : (
                  <span
                    className="px-2 text-xs"
                    title={t.inputBox.queueModeHelp}
                  >
                    {t.inputBox.queueMode}
                  </span>
                )}
                <PromptInputSubmit
                  aria-label={t.inputBox.runInputSend}
                  title={
                    runInputMode === "queue"
                      ? t.inputBox.queueModeHelp
                      : t.inputBox.steerModeHelp
                  }
                  className="rounded-full"
                  variant="outline"
                  status={runInputSending ? "submitted" : "ready"}
                  disabled={
                    recording ||
                    composerLocked ||
                    agentFiles?.uploading === true ||
                    (steering &&
                      (attachmentParts.length > 0 || restoredFileCount > 0)) ||
                    (!textInput.value.trim() &&
                      (!queueing || !attachmentParts.length))
                  }
                />
              </>
            )}
            {showRecording && (
              <RecordingButton
                disabled={composerLocked}
                phase={recordingPhase}
                supported={recordingSupported}
                onToggle={toggleRecording}
              />
            )}
            {(status !== "streaming" || allowStop) && (
              <Tooltip
                content={
                  status !== "streaming" && agentFiles?.uploading
                    ? t.inputBox.agentFile.sendWaits
                    : undefined
                }
              >
                <span>
                  <PromptInputSubmit
                    className="rounded-full"
                    disabled={
                      status === "streaming"
                        ? stopDisabled || polishingInput
                        : recording ||
                          composerLocked ||
                          agentFiles?.uploading === true ||
                          (draftNeedsModel && Boolean(modelSubmitError))
                    }
                    variant="outline"
                    status={status}
                    aria-label={
                      status === "streaming"
                        ? t.inputBox.stopRun
                        : t.inputBox.send
                    }
                    title={
                      status === "streaming"
                        ? t.inputBox.stopRun
                        : t.inputBox.send
                    }
                    onClick={(e) => {
                      if (status === "streaming") {
                        e.preventDefault();
                        handleStopStreaming();
                      }
                    }}
                  />
                </span>
              </Tooltip>
            )}
          </PromptInputTools>
        </PromptInputFooter>
      </PromptInput>
      {!isWelcomeMode && (
        <div className="bg-background absolute right-0 -bottom-[17px] left-0 z-0 h-4"></div>
      )}

      {extraFooter && (
        <div className="absolute top-full right-0 left-0 flex justify-center [@media(max-height:515px)]:hidden">
          {extraFooter}
        </div>
      )}

      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t.inputBox.followupConfirmTitle}</DialogTitle>
            <DialogDescription>
              {t.inputBox.followupConfirmDescription}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmOpen(false)}>
              {t.common.cancel}
            </Button>
            <Button variant="secondary" onClick={confirmAppendAndSend}>
              {t.inputBox.followupConfirmAppend}
            </Button>
            <Button onClick={confirmReplaceAndSend}>
              {t.inputBox.followupConfirmReplace}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function VoiceInputButton({
  disabled,
  listening,
  supported,
  onToggle,
}: {
  disabled?: boolean;
  listening: boolean;
  supported: boolean;
  onToggle: () => void;
}) {
  const { t } = useI18n();
  const tooltipContent = !supported
    ? t.inputBox.voiceInputUnsupported
    : listening
      ? t.inputBox.voiceInputListening
      : t.inputBox.voiceInputStart;
  const label = listening
    ? t.inputBox.voiceInputStopLabel
    : t.inputBox.voiceInputStartLabel;

  return (
    <Tooltip content={<span className="block max-w-72">{tooltipContent}</span>}>
      <PromptInputButton
        aria-label={label}
        aria-pressed={listening}
        className={cn(
          "px-2!",
          listening && "text-primary bg-primary/10 hover:bg-primary/15",
        )}
        data-testid="voice-input-button"
        disabled={(disabled ?? false) || !supported}
        onClick={onToggle}
      >
        {listening ? (
          <SquareIcon className="size-3 fill-current" />
        ) : (
          <MicIcon className="size-3" />
        )}
      </PromptInputButton>
    </Tooltip>
  );
}

function AddAttachmentsButton({
  className,
  disabled,
  disabledReason,
  uploadLimits,
  unavailable,
  agentName,
  agentPrivate = false,
  openPicker,
  pickerFull,
}: {
  className?: string;
  disabled?: boolean;
  disabledReason?: string;
  uploadLimits?: UploadLimits;
  unavailable?: boolean;
  agentName?: string;
  agentPrivate?: boolean;
  openPicker?: () => void;
  pickerFull?: boolean;
}) {
  const { t } = useI18n();
  const attachments = usePromptInputAttachments();
  const tooltipContent =
    disabledReason ??
    (unavailable
      ? t.chat.filesUnavailable
      : agentName
        ? agentPrivate
          ? t.inputBox.agentFile.attach(agentName)
          : t.inputBox.agentFile.hint(agentName)
        : uploadLimits
          ? t.uploads.limitsHint(
              uploadLimits.max_files,
              formatUploadSize(uploadLimits.max_file_size),
              formatUploadSize(uploadLimits.max_total_size),
            )
          : t.inputBox.addAttachments);
  const button = (
    <PromptInputButton
      type="button"
      aria-label={
        agentName
          ? t.inputBox.agentFile.attach(agentName)
          : t.inputBox.addAttachments
      }
      className={cn("px-2!", className)}
      data-testid="add-attachments-button"
      disabled={disabled}
      onClick={openPicker ? undefined : () => attachments.openFileDialog()}
    >
      <PaperclipIcon className="size-3" />
    </PromptInputButton>
  );
  return (
    <Tooltip content={<span className="block max-w-80">{tooltipContent}</span>}>
      <span>
        {openPicker ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>{button}</DropdownMenuTrigger>
            <DropdownMenuContent align="start">
              <DropdownMenuItem onSelect={() => attachments.openFileDialog()}>
                {t.inputBox.conversationFile.device}
              </DropdownMenuItem>
              <DropdownMenuItem disabled={pickerFull} onSelect={openPicker}>
                {t.inputBox.conversationFile.menu}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : (
          button
        )}
      </span>
    </Tooltip>
  );
}
