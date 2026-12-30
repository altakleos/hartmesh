"use client";

import type { Message } from "@langchain/langgraph-sdk";
import { useQueryClient } from "@tanstack/react-query";
import type { ChatStatus } from "ai";
import {
  Loader2Icon,
  MicIcon,
  PaperclipIcon,
  FolderOpenIcon,
  SparklesIcon,
  SquareIcon,
  TargetIcon,
  XIcon,
} from "lucide-react";
import dynamic from "next/dynamic";
import {
  useCallback,
  useEffect,
  useId,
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
  type MouseEvent,
} from "react";
import { toast } from "sonner";

import {
  PromptInput,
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
  DialogTrigger,
} from "@/components/ui/dialog";
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import { StatusBlock } from "@/components/ui/status-block";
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
import { selectFirstPage } from "@/core/features/api";
import { useStarterRows } from "@/core/first-page/hooks";
import { helloName } from "@/core/first-page/rows";
import { wordsIn, type FirstPageRow } from "@/core/first-page/rows";
import { useI18n } from "@/core/i18n/hooks";
import { polishInputDraft } from "@/core/input-polish/api";
import { canQuoteForModel } from "@/core/messages/model-failure";
import {
  isHiddenFromUIMessage,
  type FileInMessage,
} from "@/core/messages/utils";
import { chosenMode } from "@/core/models/chat-choice";
import { useModelRecovery, useModels } from "@/core/models/hooks";
import {
  pickModel,
  pickedName,
  runModelContext,
  shownModel,
  withoutPick,
} from "@/core/models/pick";
import type { ChatChoice } from "@/core/models/use-chat-choice";
import { usePressWaits } from "@/core/models/use-press-waits";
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
import { followupReplyId } from "@/core/suggestions/followup-reply";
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
import {
  ThreadSubmissionStoppedBeforeReply,
  useThreadTokenUsage,
} from "@/core/threads/hooks";
import type {
  AgentThreadRunRefusal,
  ComposerSendFailure,
  SendMessageOptions,
  ThreadRunRefusal,
} from "@/core/threads/hooks";
import { forgetKeptDraft } from "@/core/threads/kept-draft";
import {
  reasoningEffortForMode,
  resolveChatMode,
} from "@/core/threads/run-context";
import type { RunInputMode } from "@/core/threads/run-inputs";
import {
  selectContextUsage,
  threadTokenUsageQueryKey,
} from "@/core/threads/token-usage";
import type { ReplyIssue } from "@/core/threads/types";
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

import { Suggestion, Suggestions } from "../ai-elements/suggestion";

import { AttachmentName } from "./attachment-name";
import { ComposerOptions } from "./chats/composer-options";
import { ComposerStatus, composerUploadSize } from "./chats/composer-status";
import { ConversationActionRow } from "./chats/conversation-action-row";
import { ConversationFilePicker } from "./chats/conversation-file-picker";
import { FilesStateNotice } from "./chats/files-state-notice";
import { OpenAIModels } from "./chats/open-ai-models";
import { PersonalAttachmentAction } from "./chats/personal-attachment-action";
import { useCompanySetupCopy } from "./company-setup/copy";
import { CompanyRowLink, SynthRows } from "./first-page/people-rows";
import { StarterRows } from "./first-page/starter-rows";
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
import { useSynthStartCopy } from "./instances/use-synth-start-copy";
import { useThread } from "./messages/context";
import {
  openChatApp,
  openSettingsDialog,
} from "./settings/settings-dialog-store";
import { openPageOver } from "./settings/settings-dialog-store";
import { useMaybeSidecar } from "./sidecar/context";
import { ReferenceAttachmentSummary } from "./sidecar/reference-attachments";
import { SlashSkillChip } from "./slash-skill-chip";
import { openTelegramSetup } from "./telegram/setup-dialog-store";
import { Tooltip } from "./tooltip";
import { useKeptDraft } from "./use-kept-draft";
import {
  VoiceInputButton as RecordingButton,
  VoiceInputStatus,
} from "./voice-input-controls";

type InputMode = "flash" | "thinking" | "pro" | "ultra";

const ModelNoticeLine = dynamic(
  () => import("./chats/model-notice-line").then((m) => m.ModelNoticeLine),
  { ssr: false },
);
const COMPOSER_DRAFT_SAVE_DELAY_MS = 300;
const COMPOSER_PRESS_CONTROLS =
  "a[href], button, input, select, textarea, label, [contenteditable], [role=button], [role=combobox], [role=menuitem], [data-composer-chip]";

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
  onReadyFocus,
  messageDescription,
  status = "ready",
  context,
  extraHeader,
  isWelcomeMode,
  threadId,
  draftThreadId = threadId,
  draftAgentName,
  agentReasoning,
  defaultModelName,
  defaultModelLoading: agentLoading = false,
  chatChoice = null,
  initialValue,
  newPerson,
  offerStarterRows = false,
  newChatHeading,
  earlyComposer = false,
  onContextChange,
  onFollowupsVisibilityChange,
  onGoalChange,
  onSubmit,
  allowBusySteer = true,
  onBusySubmit,
  onStop,
  replyIssues,
  sendFailure,
  clearSendFailure,
  newChatHref = "/workspace/chats/new",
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
    /** False until the synth itself was read, a little after its conversation. */
    known?: boolean;
    homeScope: string;
    name: string;
    /** Only its owner can ever open anything of a private synth. */
    private?: boolean;
    /** Who is in the conversation the files go to. */
    people?: readonly string[];
    content: React.ReactNode;
    uploading: boolean;
    restoredCount: number;
    restoredBytes?: number;
    pendingPartIds: readonly string[];
    restoreFiles: (files: FileInMessage[]) => void;
    /** What the conversation holds already, and what it does not yet. */
    saved?: FileInMessage[];
    unsavedPartIds?: readonly string[];
  };
  allowStop?: boolean;
  stopDisabled?: boolean;
  status?: ChatStatus;
  onReadyFocus?: () => void;
  messageDescription?: string;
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
  /** The model and thinking time that the server keeps for this chat; null while the browser does. */
  chatChoice?: ChatChoice | null;
  initialValue?: string;
  /** Known to have had no answer yet: the hello stands for the heading. */
  newPerson?: boolean | null;
  /** A new chat with the main assistant: it may offer rows to begin with. */
  offerStarterRows?: boolean;
  newChatHeading?: string;
  earlyComposer?: boolean;
  /** Settings other than the model: a pick is stored by the pick module. */
  onContextChange?: (
    context: Omit<
      AgentThreadContext,
      | "thread_id"
      | "is_plan_mode"
      | "thinking_enabled"
      | "subagent_enabled"
      | "model_name"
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
  /** Replies this page saw stop, break off or reconnect. */
  replyIssues?: readonly ReplyIssue[];
  sendFailure?: ComposerSendFailure | null;
  clearSendFailure?: () => void;
  newChatHref?: string;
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
  // The choice also waits for the agent, but not for ever.
  const defaultModelLoading = chatChoice ? chatChoice.isLoading : agentLoading;
  // The stored record applies, so no model is sent from here.
  const choiceUnread = chatChoice?.isUnread === true;
  const [runInputSending, setRunInputSending] = useState(false);
  const runInputInFlight = useRef(false);
  const busyComposer = status === "streaming" && !!onBusySubmit;
  const steering = busyComposer && runInputMode === "steer";
  useEffect(() => setRunInputMode("queue"), [threadId]);
  const queryClient = useQueryClient();
  const [uploadViolations, setUploadViolations] = useState<
    UploadLimitViolation[]
  >([]);
  useEffect(() => setUploadViolations([]), [threadId]);
  const {
    models,
    hasLoadedModels,
    modelsLoadedAt,
    error: modelsError,
    isFetching: modelsFetching,
    refetch: reloadModels,
  } = useModels();
  const { user } = useAuth();
  const { thread, isMock } = useThread();
  const { attachments, textInput, personAttached } = usePromptInputController();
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
  const tokenUsage = useThreadTokenUsage(
    draftThreadId === "new" || isMock ? undefined : threadId,
    { enabled: !isMock },
  );
  const nearlyFull =
    (selectContextUsage(tokenUsage.data)?.percentage ?? 0) >= 80;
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
    personal: boolean;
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
  const textareaId = useId();
  // Keep the server-rendered textarea mounted while its handlers become ready.
  const preserveNativeText = useRef(earlyComposer).current;
  const attachButton = useRef<HTMLButtonElement>(null);
  const newChatAttachmentStarter = useRef<HTMLElement>(null);
  const newChatStarterViewport = useRef<HTMLDivElement>(null);
  const newChatStarterContent = useRef<HTMLDivElement>(null);
  const newChatNotice = useRef<HTMLDivElement>(null);
  const newChatStarterScrollTop = useRef(0);
  const [attachmentsOpen, setAttachmentsOpen] = useState(false);
  // What the words now in the box came from. Emptying the box forgets it.
  const firstPage = useFeatures(selectFirstPage);
  const firstPageOpen = firstPage.data === true;
  const dictated = useRef(false);
  const writtenFrom = useRef<{ row: string; words: string } | null>(null);
  const [askedRow, setAskedRow] = useState<{
    threadId: string;
    row: FirstPageRow;
  } | null>(null);
  const asked = askedRow?.threadId === threadId ? askedRow.row : null;
  const inlineSkillTextRef = useRef<HTMLSpanElement | null>(null);
  const stopFocusRequest = useRef<{
    button: HTMLButtonElement;
    threadId: string;
  } | null>(null);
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

  // The account, conversation and reply they were written for own the chips.
  const followupScope = JSON.stringify([user?.id, threadId]);
  const followupReply = followupReplyId(thread.messages, replyIssues);
  const followupOwner = followupReply
    ? JSON.stringify([followupScope, followupReply])
    : null;
  const [followupResult, setFollowupResult] = useState<{
    owner: string;
    /** Absent while the request runs. */
    items?: string[];
  } | null>(null);
  const ownFollowups =
    followupResult?.owner === followupOwner ? followupResult : null;
  const followups = ownFollowups?.items ?? [];
  const followupsLoading = ownFollowups !== null && !ownFollowups.items;
  const { data: suggestionsConfig } = useSuggestionsConfig();
  const suggestionsConfigLoaded = suggestionsConfig !== undefined;
  const suggestionsEnabled = suggestionsConfig?.enabled;
  const maxFollowupSuggestions =
    suggestionsConfig?.max_suggestions ?? DEFAULT_MAX_SUGGESTIONS;
  const [followupsHidden, setFollowupsHidden] = useState(false);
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
      if (
        latestInputText.current === text &&
        editRevision.current === revision
      ) {
        dictated.current = true;
        setTextInput(appendVoiceTranscript(text, transcript));
      }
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
  useEffect(() => {
    // Somebody can be in it before the page's scripts run, which hear of no focus.
    if (document.activeElement === textareaRef.current)
      setTextareaFocused(true);
  }, []);
  const [highlighted, setHighlighted] = useState<
    (SlashSuggestion & { query: string | null }) | null
  >(null);
  const [selectedSlashSkill, setSelectedSlashSkill] =
    useState<SlashSuggestion | null>(null);
  // Null once the box is emptied for its conversation, whose draft is still due.
  const [hydratedDraftKey, setHydratedDraftKey] = useState<
    string | null | undefined
  >();
  const [dismissedSkillSuggestionValue, setDismissedSkillSuggestionValue] =
    useState<string | null>(null);
  const lastFollowupOwner = useRef<string | null>(null);
  // The turn that follow-ups are due for. Another account or conversation
  // starts over, so it inherits neither a waiting reply nor a stop.
  const followupTurn = useRef<{
    scope: string;
    awaiting: boolean;
    /** The reply already there before the turn started. */
    before: string | null;
    /** The reply they are due for, once it is on screen. */
    owner: string | null;
    /** The user stopped it, so it ends on a half-finished response. */
    stopped: boolean;
    /** The status may still be the previous conversation's. */
    carried: boolean;
  } | null>(null);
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
  // A suggestion chosen in one conversation is not for the next.
  useEffect(() => {
    setConfirmOpen(false);
    setPendingSuggestion(null);
  }, [followupScope]);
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
      setUploadViolations((previous) => {
        const next = new Map(
          previous.map((violation) => [violation.code, violation]),
        );
        for (const violation of violations) {
          next.set(violation.code, {
            ...violation,
            limit: configuredUploadLimits?.[violation.code] ?? violation.limit,
          });
        }
        return [...next.values()];
      });
    },
    [configuredUploadLimits],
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

  // The stored pick, also when the list does not offer it now. The settings
  // carry only what the person picked; nothing here writes one for them.
  const pick =
    typeof context.model_name === "string" && context.model_name
      ? context.model_name
      : undefined;
  const listedPick = models.some((model) => model.name === pick)
    ? pick
    : undefined;
  const selectedModel = useMemo(
    () =>
      choiceUnread ||
      (defaultModelLoading && !models.some((model) => model.name === pick))
        ? undefined
        : shownModel(models, pick, defaultModelName),
    [models, pick, defaultModelName, defaultModelLoading, choiceUnread],
  );
  // Nothing can answer: zero rows listed, or the server refused a send so.
  const noModel =
    !isMock &&
    (sendFailure === "no-model" ||
      (!selectedModel &&
        !(choiceUnread && models.length > 0) &&
        !defaultModelLoading &&
        hasLoadedModels));
  const manageModels = user?.system_role === "admin" && !isMock;
  const modelSubmitError = noModel
    ? manageModels
      ? t.aiModels.notices.noModel
      : t.chatModels.noModel
    : isMock || selectedModel || (choiceUnread && models.length > 0)
      ? null
      : defaultModelLoading
        ? t.inputBox.modelsLoading
        : modelsError
          ? t.inputBox.modelsLoadFailed
          : t.inputBox.modelsLoading;
  // The models are there and only the chat's choice is still read: "Send" is
  // offered, or stays so, and a press waits.
  const choiceWaits =
    chatChoice?.isLoading === true &&
    models.length > 0 &&
    !noModel &&
    Boolean(modelSubmitError);
  useModelRecovery(
    sendFailure === "no-model",
    modelsLoadedAt,
    models.length > 0,
    clearSendFailure,
  );

  const threadEffort = useSyncExternalStore(
    subscribe,
    () => getThreadEffortOverride(threadId),
    () => undefined,
  );
  const displayedEffort =
    threadEffort ??
    agentReasoning?.reasoning_effort ??
    reasoningEffortForMode(context.mode ?? "pro");
  // Keep the mode and the effort fitting the row shown. This writes no model
  // name: the row shown is not a pick.
  const shownBefore = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!selectedModel) return;
    reconcileThreadEffort(
      threadId,
      shownBefore.current ?? selectedModel.name,
      selectedModel,
    );
    shownBefore.current = selectedModel.name;
    const nextMode = resolveChatMode(context.mode, selectedModel);
    // Fitting a model is no choice, so it is never kept as one.
    if (chatChoice || context.mode === nextMode) return;
    onContextChange?.({ ...withoutPick(context), mode: nextMode });
  }, [chatChoice, context, selectedModel, onContextChange, threadId]);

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
    const initialText =
      !previous && preserveNativeText ? textareaRef.current?.value : "";
    setTextInput(initialText ?? "");
    setSelectedSlashSkill(null);
    setInputPolishUndo(null);
    setHydratedDraftKey(initialText ? draftKey : null);
    pendingDraftSubmissionKeyRef.current = null;
    latestDraftRef.current = null;
    invalidateDraftSaveTimer();
    return () => flushLatestDraft(draftKey);
  }, [
    draftKey,
    draftThreadId,
    threadId,
    preserveNativeText,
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
    if (earlyComposer || skillsLoading || hydratedDraftKey !== null) {
      return;
    }

    const nativeText =
      preserveNativeText && draftThreadId === "new"
        ? textareaRef.current?.value
        : undefined;
    // What is in the box by now is newer than any saved draft.
    const written = [nativeText, textInput.value].find(Boolean);
    if (written) {
      setTextInput(written);
      setHydratedDraftKey(draftKey);
      return;
    }

    const savedDraft = readComposerDraft(
      getSessionComposerDraftStorage(),
      draftKey,
    );
    if (!savedDraft) {
      if (initialValue) {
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
    draftThreadId,
    earlyComposer,
    enabledSkillNames,
    hydratedDraftKey,
    initialValue,
    preserveNativeText,
    setTextInput,
    skills,
    skillsLoading,
    textInput.value,
  ]);

  useLayoutEffect(() => {
    const field = textareaRef.current;
    if (
      preserveNativeText &&
      !earlyComposer &&
      hydratedDraftKey === draftKey &&
      field &&
      field.value !== textInput.value
    ) {
      field.value = textInput.value;
    }
  }, [
    draftKey,
    earlyComposer,
    hydratedDraftKey,
    preserveNativeText,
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

  const kept = useKeptDraft({
    owner: user?.id,
    draftKey,
    agent: agentFiles?.id ?? null,
    // Where its files are is known with the synth: put back before, they go again.
    ready:
      !earlyComposer &&
      hydratedDraftKey === draftKey &&
      agentFiles?.known !== false,
    current: () => ({
      text: textInput.value,
      skillName:
        selectedSlashSkill?.kind === "skill" ? selectedSlashSkill.name : null,
      // What a synth's conversation holds is named, not sent up a second time.
      files: attachmentParts.flatMap(({ id, file }) =>
        file && (agentFiles?.unsavedPartIds?.includes(id) ?? true)
          ? [file]
          : [],
      ),
      chips: localImports.chips,
      agent: agentFiles?.id ?? null,
      saved: agentFiles?.saved ?? [],
    }),
    restore: (draft) => {
      attachments.add(draft.files);
      for (const chip of draft.chips) imports.add(chip.file, chip.sourceTitle);
      if (draft.saved.length) agentFiles?.restoreFiles(draft.saved);
      // The session's storage has the text unless the tab was closed.
      if (textInput.value || selectedSlashSkill) return;
      const resolved = resolveComposerDraft(draft, enabledSkillNames);
      const skill = skills.find((item) => item.name === resolved.skillName);
      setTextInput(resolved.text);
      if (skill)
        setSelectedSlashSkill({
          name: skill.name,
          description: skill.description,
          kind: "skill",
        });
    },
  });
  const keptCopy = useSynthStartCopy().notKept;
  const { over, dismissOver } = kept;
  const attachedAgain =
    attachmentParts.length > 0 || localImports.chips.length > 0;
  useEffect(() => {
    if (over && attachedAgain) dismissOver();
  }, [over, attachedAgain, dismissOver]);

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
      reconcileThreadEffort(threadId, selectedModel?.name, model);
      // The one place the composer stores a model name: a person's pick.
      if (chatChoice) {
        chatChoice.choose({
          model_name: pickedName(models, model_name, defaultModelName) ?? null,
        });
        return;
      }
      pickModel(threadId, model_name, models, defaultModelName);
      onContextChange?.({
        ...withoutPick(context),
        mode: resolveChatMode(context.mode, model),
        reasoning_effort: context.reasoning_effort,
      });
    },
    [
      chatChoice,
      defaultModelName,
      disabled,
      onContextChange,
      context,
      models,
      polishingInput,
      selectedModel?.name,
      threadId,
    ],
  );

  const handleModeSelect = useCallback(
    (mode: InputMode) => {
      if (disabled || polishingInput) {
        return;
      }
      const nextMode = resolveChatMode(mode, selectedModel);
      rememberThreadEffortChoice(threadId, undefined);
      if (chatChoice) {
        chatChoice.choose({ mode: chosenMode(nextMode) });
        return;
      }
      onContextChange?.({
        ...withoutPick(context),
        mode: nextMode,
        reasoning_effort: reasoningEffortForMode(nextMode),
      });
    },
    [
      chatChoice,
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
      if (chatChoice) return;
      onContextChange?.({
        ...withoutPick(context),
        reasoning_effort: effort,
      });
    },
    [chatChoice, disabled, onContextChange, context, polishingInput, threadId],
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
      setFollowupResult(null);
      setFollowupsHidden(false);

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

  const {
    isPressed: pressWaits,
    known: choiceKnown,
    waiting: aPressWaits,
  } = usePressWaits(choiceWaits, draftRenderRef.current.owner);
  // A press that waited sends what was there when it was made and is still
  // there, with the model that is known by now.
  const attached = {
    savedFiles: imports.chips,
    passages: references.references,
    quotes: sidecar?.conversationQuotes ?? [],
    restoredFiles: agentFiles?.restoredCount,
  };
  const sending = useRef({
    pick,
    selectedModel,
    modelSubmitError,
    context,
    onSubmit,
    status,
    attached,
  });
  sending.current = {
    pick,
    selectedModel,
    modelSubmitError,
    context,
    onSubmit,
    status,
    attached,
  };
  const latestSubmit = useRef<
    ((message: PromptInputMessage) => Promise<void>) | null
  >(null);

  const submitThreadMessage = useCallback(
    (message: PromptInputMessage, submittedRevision = editRevision.current) => {
      const {
        pick,
        selectedModel,
        modelSubmitError,
        context,
        onSubmit,
        attached,
      } = sending.current;
      const savedFiles = imports.chips.filter((chip) =>
        attached.savedFiles.some((now) => now.file.path === chip.file.path),
      );
      const selectedReferences = references.references.filter((reference) =>
        attached.passages.some((now) => now.id === reference.id),
      );
      const quotes = (sidecar?.conversationQuotes ?? []).filter((quote) =>
        attached.quotes.some((now) => now.id === quote.id),
      );
      message = {
        ...message,
        files: refused.eligibleFiles(message.files, attachmentParts),
      };
      // All there was to send may have been removed while the press waited.
      if (
        !message.text.trim() &&
        !message.files.length &&
        !savedFiles.length &&
        !attached.restoredFiles
      )
        return Promise.resolve();
      if (modelSubmitError) {
        toast.error(modelSubmitError);
        return Promise.reject(new Error("No available model"));
      }
      const files = message.files.flatMap((file) =>
        file.file instanceof File ? [file.file] : [],
      );
      if (
        !agentAttachments &&
        savedFiles.length &&
        configuredUploadLimits &&
        savedFiles.reduce((sum, chip) => sum + chip.file.size, 0) >
          configuredUploadLimits.max_total_size
      ) {
        toast.error(
          t.uploads.totalSizeTooLarge(
            savedFiles.length,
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
      setFollowupResult(null);
      setFollowupsHidden(false);
      const quoteIds = quotes.map((quote) => quote.id);
      const quoteContexts = quotes.map((quote) => quote.context);
      pendingDraftSubmissionKeyRef.current = draftKey;
      const draftOwner = draftRenderRef.current.owner;
      const submittedText = textInput.value;
      let hidSubmittedText = false;
      const ownsDraft = () => draftRenderRef.current.owner === draftOwner;
      const ownsSubmittedDraft = () =>
        ownsDraft() && editRevision.current === submittedRevision;
      const written = writtenFrom.current;
      // A row's words count only while they are still in what is sent.
      const rowId =
        asked?.id ??
        (written && textInput.value.includes(written.words.trim())
          ? written.row
          : undefined);
      const beganWith = {
        ...(rowId ? { starter: rowId } : {}),
        // A closed gate leaves what is sent as the release sent it.
        ...(firstPageOpen && dictated.current ? { dictated: true } : {}),
      };
      const submitOptions: InputBoxSubmitOptions = {
        ...(selectedReferences.length
          ? {
              conversationReferences: selectedReferences.map((item) => item.id),
            }
          : {}),
        ...(savedFiles.length
          ? { savedFiles: savedFiles.map((chip) => chip.file) }
          : {}),
        ...(selectedModel
          ? {
              modelContext: runModelContext(
                pick,
                selectedModel,
                context.mode,
                context.reasoning_effort,
              ),
            }
          : {}),
        ...(Object.keys(beganWith).length
          ? { additionalKwargs: beganWith }
          : {}),
        ...(quotes.length
          ? {
              additionalKwargs: {
                ...beganWith,
                ...buildReferenceMessageMetadata(quoteContexts),
              },
              additionalInputMessages: [
                buildHiddenConversationQuoteMessage({
                  contexts: quoteContexts,
                }),
              ],
            }
          : {}),
        onVisible: () => {
          if (
            !ownsSubmittedDraft() ||
            latestInputText.current !== submittedText
          )
            return;
          const draft = {
            text: submittedText,
            skillName: draftRenderRef.current.skillName ?? null,
          };
          invalidateDraftSaveTimer();
          latestDraftRef.current = { key: draftKey, draft };
          writeComposerDraft(getSessionComposerDraftStorage(), draftKey, draft);
          hidSubmittedText = true;
          setTextInput("");
        },
        // Clear one-time state only once the send genuinely proceeds. If the
        // send is dropped by the in-flight guard, `onSent` never fires.
        onSent: () => {
          if (pendingDraftSubmissionKeyRef.current === draftKey) {
            pendingDraftSubmissionKeyRef.current = null;
            latestDraftRef.current = null;
            invalidateDraftSaveTimer();
            clearComposerDraft(getSessionComposerDraftStorage(), draftKey);
          }
          void forgetKeptDraft(draftKey);
          dismissOver();
          dictated.current = false;
          writtenFrom.current = null;
          setAskedRow(null);
          if (selectedReferences.length) references.remove(selectedReferences);
          if (savedFiles.length) imports.remove(savedFiles);
          sidecar?.clearConversationQuotes(quoteIds);
        },
      };
      // Carry the resolved selection with this submission. Waiting for a
      // settings effect cannot update an already captured onSubmit callback.
      refused.capture(
        message,
        textInput.value,
        attachmentParts,
        submittedRevision,
      );
      agentRefused.capture(message.text, textInput.value, submittedRevision);
      return Promise.resolve(onSubmit?.(message, submitOptions)).catch(
        (error: unknown) => {
          if (hidSubmittedText && ownsDraft()) {
            if (error instanceof ThreadSubmissionStoppedBeforeReply) {
              if (draftThreadId !== "new" && ownsSubmittedDraft()) {
                pendingDraftSubmissionKeyRef.current = null;
                latestDraftRef.current = null;
                clearComposerDraft(getSessionComposerDraftStorage(), draftKey);
              }
            } else {
              const newerText = latestInputText.current;
              if (beganWith.dictated) dictated.current = true;
              if (!asked) writtenFrom.current = written;
              if (!newerText) {
                setTextInput(submittedText);
              } else if (submittedText && newerText !== submittedText) {
                setTextInput(`${submittedText}\n\n${newerText}`);
              }
            }
          }
          throw error;
        },
      );
    },
    [
      asked,
      firstPageOpen,
      dismissOver,
      draftKey,
      draftThreadId,
      invalidateDraftSaveTimer,
      agentAttachments,
      configuredUploadLimits,
      t.uploads,
      imports,
      refused,
      agentRefused,
      references,
      textInput.value,
      setTextInput,
      attachmentParts,
      reportUploadLimitViolations,
      sidecar,
      t.inputBox.suggestionPlaceholderRequired,
      uploadLimits,
    ],
  );

  const handleStopStreaming = useCallback(
    (event?: MouseEvent<HTMLButtonElement>) => {
      if (!allowStop || stopDisabled) return;
      const button = event?.currentTarget;
      stopFocusRequest.current =
        button &&
        event?.detail === 0 &&
        button.ownerDocument.activeElement === button
          ? { button, threadId }
          : null;
      // Mark the in-progress turn as user-interrupted so the next
      // streaming->ready transition does not suggest follow-ups for it.
      if (followupTurn.current) followupTurn.current.stopped = true;
      setFollowupResult(null);
      setFollowupsHidden(true);
      onStop?.();
    },
    [allowStop, onStop, stopDisabled, threadId],
  );

  const handleSubmit = useCallback(
    async (message: PromptInputMessage) => {
      // Also when a run has started meanwhile, which would queue this one first.
      if (aPressWaits()) throw new Error("A message is waiting already.");
      if (recording) throw new Error("Recording in progress");
      if (runInputInFlight.current) throw new Error("input-in-flight");
      clearSendFailure?.();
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
                ? runModelContext(
                    pick,
                    selectedModel,
                    context.mode,
                    context.reasoning_effort,
                  )
                : undefined,
              files,
            );
            personAttached.reportQueued(files);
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
      let messageWithSlashSkill = selectedSlashSkill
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
      const submittedEditRevision = editRevision.current;
      if (
        submitAction.kind === "message" ||
        (submitAction.kind === "goal" && submitAction.command.kind === "set")
      ) {
        await choiceKnown();
        const files = message.stillAttached?.() ?? message.files;
        // A run can have begun meanwhile, for instance in another window: the
        // message then goes as a press would now.
        if (sending.current.status === "streaming")
          return latestSubmit.current?.({ ...message, files });
        messageWithSlashSkill = { ...messageWithSlashSkill, files };
      }
      if (submitAction.kind === "goal") {
        const { modelSubmitError } = sending.current;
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
        setFollowupResult(null);
        setFollowupsHidden(false);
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
      await submitThreadMessage(messageWithSlashSkill, submittedEditRevision);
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
      pick,
      clearSendFailure,
      personAttached,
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
      choiceKnown,
      aPressWaits,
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

  latestSubmit.current = handleSubmit;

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
  // Large text or a low screen: the conversation keeps its room. While a reply is
  // written, the choice above the text needs room too, and Stop and Send stay.
  const textRoom = busyComposer
    ? "max-h-[min(12rem,27dvh,max(3rem,100dvh-20.5rem))]"
    : "max-h-[min(12rem,27dvh)]";
  // A selected skill does not close the catalog: `/` reopens it so a skill can
  // be found by browsing and swapped without first clearing the chip.
  const showSkillSuggestions =
    !disabled &&
    textareaFocused &&
    slashSkillQuery !== null &&
    skillSuggestions.length > 0 &&
    dismissedSkillSuggestionValue !== textInput.value;
  // The highlight belongs to an entry, wherever others join the open list.
  const highlightedPlace = skillSuggestions.findIndex(
    ({ kind, name }) =>
      highlighted?.query === slashSkillQuery &&
      highlighted.kind === kind &&
      highlighted.name === name,
  );
  const skillSuggestionIndex = Math.max(highlightedPlace, 0);
  const highlight = useCallback(
    (index: number) => {
      const entry = skillSuggestions[index];
      setHighlighted(entry ? { ...entry, query: slashSkillQuery } : null);
    },
    [skillSuggestions, slashSkillQuery],
  );
  useLayoutEffect(() => {
    if (!showSkillSuggestions) setHighlighted(null);
    else if (highlightedPlace < 0) highlight(0);
  }, [highlight, highlightedPlace, showSkillSuggestions]);
  // Its lower edge is fixed. Skills that arrive late come in above, so what is
  // seen stays in its place as long as the same part of the list is below it.
  const suggestionList = useRef<HTMLDivElement>(null);
  const belowView = useRef<{ query: string | null; height: number }>(null);
  const rememberBelowView = useCallback(() => {
    const list = suggestionList.current;
    belowView.current = list && {
      query: slashSkillQuery,
      height: list.scrollHeight - list.clientHeight - list.scrollTop,
    };
  }, [slashSkillQuery]);
  useLayoutEffect(() => {
    const list = suggestionList.current;
    if (list)
      list.scrollTop =
        belowView.current?.query === slashSkillQuery
          ? list.scrollHeight - list.clientHeight - belowView.current.height
          : 0;
    rememberBelowView();
  }, [
    rememberBelowView,
    showSkillSuggestions,
    skillSuggestions,
    slashSkillQuery,
  ]);
  // The list is no higher than the room between the page's header and the box.
  // Where not even one entry has room, that entry lies over the box's upper edge.
  const [listRoom, setListRoom] = useState({ height: 0, over: 0 });
  useLayoutEffect(() => {
    const list = suggestionList.current;
    const box = list?.closest("form");
    if (!showSkillSuggestions || !list || !box) return;
    const measure = () => {
      const header = document.querySelector(
        '[data-testid="conversation-header"]',
      );
      const top = header?.getBoundingClientRect().bottom ?? 0;
      // The same gap is left above the list as below it.
      const gap = parseFloat(
        getComputedStyle(list.parentElement!).marginBottom,
      );
      const room = box.getBoundingClientRect().top - top - 2 * gap;
      const edges = list.offsetHeight - list.clientHeight;
      const { paddingTop, paddingBottom } = getComputedStyle(list);
      const entry =
        (list.firstElementChild?.clientHeight ?? 0) +
        parseFloat(paddingTop) +
        parseFloat(paddingBottom) +
        edges;
      const height = Math.max(room, entry);
      const over = height - room;
      setListRoom((last) =>
        last.height === height && last.over === over ? last : { height, over },
      );
    };
    measure();
    // The box also moves when what is around it grows or is scrolled.
    const observer = new ResizeObserver(measure);
    for (let part: Element | null = box; part; part = part.parentElement)
      observer.observe(part);
    window.addEventListener("scroll", measure, true);
    return () => {
      observer.disconnect();
      window.removeEventListener("scroll", measure, true);
    };
  }, [showSkillSuggestions]);
  useLayoutEffect(rememberBelowView, [listRoom, rememberBelowView]);
  const isComposerDisabled = disabled === true;
  const isMockThread = isMock === true;
  const composerLocked =
    isComposerDisabled || polishingInput || runInputSending;
  useLayoutEffect(() => {
    const request = stopFocusRequest.current;
    if (!request) return;
    if (request.threadId !== threadId) {
      stopFocusRequest.current = null;
      return;
    }
    if (status === "streaming" || composerLocked) return;

    stopFocusRequest.current = null;
    const { activeElement, body } = request.button.ownerDocument;
    if (activeElement !== body && activeElement !== request.button) return;

    if (inlineSkillTextRef.current) {
      focusContentEditableEnd(inlineSkillTextRef.current);
    } else {
      textareaRef.current?.focus({ preventScroll: true });
    }
  }, [composerLocked, status, threadId]);
  useLayoutEffect(() => {
    if (
      !onReadyFocus ||
      composerLocked ||
      earlyComposer ||
      status === "streaming"
    )
      return;
    const field = inlineSkillTextRef.current ?? textareaRef.current;
    if (!field) return;
    field.focus({ preventScroll: true });
    onReadyFocus();
  }, [composerLocked, earlyComposer, onReadyFocus, status]);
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
  const setup = useCompanySetupCopy();
  const speechRecognitionConstructor = useMemo(
    () =>
      typeof window === "undefined"
        ? null
        : getSpeechRecognitionConstructor(window),
    [],
  );
  const voiceInputSupported = speechRecognitionConstructor !== null;
  // A page that took long to come alive has shown its heading already. It stays
  // as it is and where it is, so this visit has neither a greeting nor rows.
  const [shownEarly, setShownEarly] = useState<{
    visit: string;
    top: number;
  } | null>(null);
  const headingTop = shownEarly?.visit === threadId ? shownEarly.top : null;
  const starters = useStarterRows({
    noModel,
    offered:
      offerStarterRows &&
      !!newChatHeading &&
      !earlyComposer &&
      headingTop === null,
    visit: threadId,
    speak: voiceInputSupported || showRecording,
    // Words kept from before are in the box only once the draft is read.
    ready: hydratedDraftKey === draftKey,
    // The greeting is part of what is shown at once with the rows, and no row
    // invites before it is known that something can answer.
    waiting: newPerson === null || !hasLoadedModels,
    occupied: () =>
      !!textInput.value || !!textareaRef.current?.value || !!selectedSlashSkill,
  });
  // The heading can also become visible while the server is still deciding
  // whether this visit gets a greeting. Keep that first visible heading.
  const pendingHeading =
    firstPage.data === undefined || (starters.on && newPerson === null);
  useLayoutEffect(() => {
    if (!offerStarterRows || headingTop !== null) return;
    if (!earlyComposer && (starters.held || !pendingHeading)) return;
    const heading = newChatStarterContent.current?.querySelector("h1");
    if (!heading || getComputedStyle(heading).visibility !== "visible") return;
    setShownEarly({
      visit: threadId,
      top: heading.getBoundingClientRect().top,
    });
  }, [
    earlyComposer,
    headingTop,
    offerStarterRows,
    pendingHeading,
    starters.held,
    threadId,
  ]);
  const hasServerRows =
    starters.rows.length > 0 ||
    starters.synths.length > 0 ||
    !!starters.company;
  const showsRows = !asked && starters.on && hasServerRows;
  const hello = starters.on && !!newPerson && !earlyComposer;
  useEffect(() => {
    if (textInput.value.trim()) return;
    dictated.current = false;
    writtenFrom.current = null;
  }, [textInput.value]);
  const placeholder = asked
    ? t.newChat.answerPlaceholder
    : t.composer.placeholder;
  // A row's question says what the box is asking for.
  const questionId = useId();
  const helpId = useId();
  const boxDescription =
    [asked && questionId, asked?.help && helpId, messageDescription]
      .filter(Boolean)
      .join(" ") || undefined;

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
        if (transcript.trim()) dictated.current = true;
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
      // While the skills load, the box is read again, so it must hold the choice.
      if (preserveNativeText && textareaRef.current)
        textareaRef.current.value = nextValue;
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
    [preserveNativeText, textInput],
  );

  const handleSkillSuggestionKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      if (!showSkillSuggestions) {
        return;
      }

      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const count = skillSuggestions.length;
        const step = event.key === "ArrowDown" ? 1 : count - 1;
        const next = (skillSuggestionIndex + step) % count;
        highlight(next);
        suggestionList.current?.children[next]?.scrollIntoView({
          block: "nearest",
        });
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
      highlight,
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
          personAttached.report(accepted);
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
    [attachments, updateInlineSkillTextInput, personAttached],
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
    status === "ready" &&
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
    if (followupTurn.current?.scope !== followupScope) {
      followupTurn.current = {
        scope: followupScope,
        awaiting: false,
        before: null,
        owner: null,
        stopped: false,
        carried: followupTurn.current !== null && streaming,
      };
    }
    const turn = followupTurn.current;
    if (streaming) {
      turn.awaiting = !turn.carried;
      turn.owner = null;
      return;
    }
    turn.carried = false;
    const stopped = turn.stopped;
    turn.stopped = false;
    if (!turn.awaiting) {
      // The person's next message can be on the page before its run is.
      if (followupOwner) turn.before = followupOwner;
      return;
    }

    // A stopped, interrupted or failed reply is not a basis for follow-ups.
    if (stopped || status !== "ready" || isMock || followupReply === null) {
      turn.awaiting = false;
      return;
    }

    // A newly admitted conversation can finish while its metadata is still
    // loading. Wait for the settled reply and composer before using the turn,
    // but never for a later reply than the one that finished it. The run can
    // end while the page still shows the reply before it.
    if (!followupOwner || followupOwner === turn.before) return;
    turn.owner ??= followupOwner;
    if (turn.owner !== followupOwner) {
      turn.awaiting = false;
      return;
    }
    if (disabled || !suggestionsConfigLoaded) return;
    turn.awaiting = false;
    // The next run can also end while the page still shows this reply.
    const before = turn.before;
    turn.before = followupOwner;
    if (followupOwner === lastFollowupOwner.current) return;
    lastFollowupOwner.current = followupOwner;

    const recent = messagesRef.current
      .filter((m) => m.type === "human" || m.type === "ai")
      .filter((m) => !isHiddenFromUIMessage(m))
      .filter(canQuoteForModel)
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
      return;
    }

    const controller = new AbortController();
    let settled = false;
    const settle = (items: string[]) => {
      if (controller.signal.aborted) return;
      settled = true;
      setFollowupResult({ owner: followupOwner, items });
    };
    setFollowupsHidden(false);
    setFollowupResult({ owner: followupOwner });

    fetch(`${getBackendBaseURL()}/api/threads/${threadId}/suggestions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        messages: recent,
        locale,
        n: maxFollowupSuggestions,
        // Suggestions authorize the name as given; an unlisted one is refused.
        model_name: listedPick,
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
        settle(suggestions);
      })
      .catch(() => settle([]));

    return () => {
      controller.abort();
      if (settled) return;
      // This reply is still owed its suggestions if it comes back unchanged.
      turn.awaiting = true;
      turn.before = before;
      lastFollowupOwner.current = null;
      setFollowupResult(null);
    };
  }, [
    listedPick,
    disabled,
    followupOwner,
    followupReply,
    followupScope,
    isMock,
    locale,
    maxFollowupSuggestions,
    status,
    suggestionsConfigLoaded,
    suggestionsEnabled,
    threadId,
  ]);

  const showNewChatNotice = Boolean(
    newChatHeading && !earlyComposer && extraHeader,
  );
  useLayoutEffect(() => {
    const viewport = newChatStarterViewport.current;
    const content = newChatStarterContent.current;
    const root = promptRootRef.current;
    if (!viewport || !content || !root) {
      newChatStarterScrollTop.current = 0;
      return;
    }
    const notice = newChatNotice.current;
    const pinned = headingTop === null ? null : content.querySelector("h1");

    const alignStarters = () => {
      const noticeSpace = notice
        ? notice.getBoundingClientRect().height +
          Number.parseFloat(getComputedStyle(root).rowGap)
        : 0;
      viewport.style.setProperty("--starter-notice-space", `${noticeSpace}px`);
      // A late Files warning takes space above the heading. Keep its position
      // unless a growing draft or a shorter screen leaves too little room.
      if (pinned && headingTop !== null) {
        const area = viewport.getBoundingClientRect();
        const room = area.height - pinned.getBoundingClientRect().height;
        const gap = Math.min(headingTop - area.top, room);
        content.style.paddingTop = `${Math.max(0, gap)}px`;
      } else {
        content.style.paddingTop = "";
      }
      // Preserve a scroll the reader made while the notice was visible.
      const scrollTop = newChatStarterScrollTop.current;
      const reserve = Math.max(
        0,
        Math.ceil(
          scrollTop - Math.max(0, content.offsetHeight - viewport.clientHeight),
        ),
      );
      viewport.style.setProperty("--starter-scroll-reserve", `${reserve}px`);
      if (viewport.scrollTop !== scrollTop) viewport.scrollTop = scrollTop;
    };

    alignStarters();
    if (notice || pinned) {
      const observer = new ResizeObserver(alignStarters);
      if (notice) observer.observe(notice);
      if (pinned) {
        observer.observe(viewport);
        observer.observe(pinned);
      }
      return () => observer.disconnect();
    }
    // Discovery can add or remove the Files warning on this render.
  }, [firstPage.status, headingTop, newChatHeading, showNewChatNotice]);

  const header = !earlyComposer && extraHeader && (
    <div
      className="flex shrink-0 justify-center"
      ref={showNewChatNotice ? newChatNotice : undefined}
    >
      {extraHeader}
    </div>
  );

  const pickStarterRow = (row: FirstPageRow, element: HTMLElement) => {
    switch (row.does) {
      case "ask":
        setAskedRow({ threadId, row });
        textareaRef.current?.focus();
        break;
      case "attach":
        newChatAttachmentStarter.current = element;
        setAttachmentsOpen(true);
        break;
      case "speak":
        if (showRecording) toggleRecording();
        else toggleVoiceInput();
        break;
      case "write": {
        // Words already there stay; the row's come after them.
        const words = wordsIn(locale, row.message);
        // Pressed twice, they are written once.
        const next = textInput.value.endsWith(words)
          ? textInput.value
          : textInput.value
            ? `${textInput.value}\n${words}`
            : words;
        writtenFrom.current = { row: row.id, words };
        setTextInput(next);
        requestAnimationFrame(() => {
          textareaRef.current?.focus();
          textareaRef.current?.setSelectionRange(next.length, next.length);
        });
        break;
      }
      case "chat_app": {
        const [only] = starters.apps;
        if (starters.apps.length > 1) openSettingsDialog("channels", element);
        else if (only?.id === "telegram")
          openTelegramSetup({ kind: "chat" }, element);
        else if (only) openChatApp(only.id);
        break;
      }
    }
  };

  return (
    <div
      ref={promptRootRef}
      className={cn(
        "relative flex min-w-0 flex-col",
        isWelcomeMode && !earlyComposer ? "gap-4" : "gap-2",
        newChatHeading && "min-h-0 grow",
        showNewChatNotice && "[@media(max-height:450px)]:gap-2",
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
      {newChatHeading ? (
        <div className="flex min-h-0 grow flex-col gap-[inherit] overflow-y-auto">
          <div
            className={cn(
              "min-h-0 grow basis-0 overflow-y-auto px-2 [overflow-anchor:none] md:px-5",
              !earlyComposer && showsRows && "min-h-[min(3.5rem,15%)]",
              showNewChatNotice &&
                showsRows &&
                "[@media(max-height:450px)]:min-h-[min(2.5rem,15%)]",
            )}
            ref={newChatStarterViewport}
            onScroll={(event) => {
              const viewport = event.currentTarget;
              const offset = viewport.scrollTop;
              const reserve = Number.parseFloat(
                viewport.style.getPropertyValue("--starter-scroll-reserve"),
              );
              if (reserve > 0 && offset < newChatStarterScrollTop.current) {
                const remaining = Math.max(
                  0,
                  reserve - (newChatStarterScrollTop.current - offset),
                );
                viewport.style.setProperty(
                  "--starter-scroll-reserve",
                  `${remaining}px`,
                );
              }
              newChatStarterScrollTop.current = offset;
            }}
          >
            {/* Keep alignment based on the space above the composer without the notice. */}
            <div
              ref={newChatStarterContent}
              className={cn(
                "flex min-h-[calc(100%+var(--starter-notice-space,0px))] flex-col",
                headingTop === null &&
                  "justify-end-safe md:justify-center-safe",
                // Before the page is alive nobody knows whether rows will come. It
                // waits as long as the page does, then shows without scripts too.
                earlyComposer
                  ? offerStarterRows && "show-late"
                  : starters.held && "invisible",
              )}
            >
              <h1
                id={questionId}
                className={cn(
                  "font-semibold",
                  // The new greeting grows with the reader's text.
                  hello ? "text-[1.375rem]" : "text-[22px]",
                )}
              >
                {asked
                  ? wordsIn(locale, asked.question)
                  : hello
                    ? setup.copy.hello(helloName(user?.name))
                    : newChatHeading}
              </h1>
              {hello && !asked && (
                <p className="text-muted-foreground mt-2">
                  {setup.copy.under(setup.product)}
                </p>
              )}
              {asked && (
                <>
                  {asked.help && (
                    <p id={helpId} className="text-muted-foreground mt-2">
                      {wordsIn(locale, asked.help)}
                    </p>
                  )}
                  <button
                    type="button"
                    className="control-target text-primary mt-2 self-start text-sm font-medium underline underline-offset-4"
                    onClick={() => {
                      setAskedRow(null);
                      // The button goes away; the rows take its place.
                      requestAnimationFrame(() => {
                        const first =
                          newChatStarterContent.current?.querySelector<HTMLElement>(
                            '[data-testid="new-chat-starters"] button:not(:disabled)',
                          );
                        (first ?? textareaRef.current)?.focus();
                      });
                    }}
                  >
                    {t.newChat.startAnother}
                  </button>
                </>
              )}
              {earlyComposer && (
                <p className="text-muted-foreground mt-3 pb-4" role="status">
                  {t.newChat.gettingReady(t.pages.appName)}
                </p>
              )}
              {!asked && hasServerRows && (
                <StarterRows
                  rows={starters.rows}
                  apps={starters.apps}
                  disabled={composerLocked}
                  canAttach={canAddAttachments}
                  onPick={pickStarterRow}
                  above={
                    <SynthRows
                      synths={starters.synths}
                      disabled={composerLocked}
                    />
                  }
                  below={
                    starters.company && (
                      <CompanyRowLink company={starters.company} />
                    )
                  }
                />
              )}
              {!asked && starters.on && (hello || hasServerRows) && (
                <button
                  type="button"
                  className="control-target text-primary mt-2 self-start text-sm font-medium underline underline-offset-4"
                  onClick={(event) =>
                    openPageOver("who", undefined, event.currentTarget)
                  }
                >
                  {setup.copy.whoLink}
                </button>
              )}
            </div>
            <div
              aria-hidden
              className="h-[var(--starter-scroll-reserve,0px)]"
            />
          </div>
          {header}
        </div>
      ) : (
        header
      )}
      <Dialog open={kept.ask} onOpenChange={() => kept.answer(false)}>
        <DialogContent onCloseAutoFocus={kept.back}>
          <DialogHeader>
            <DialogTitle>{keptCopy.title}</DialogTitle>
            <DialogDescription>{keptCopy.again}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => kept.answer(false)}>
              {t.common.cancel}
            </Button>
            <Button onClick={() => kept.answer(true)}>{keptCopy.go}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {over && (
        <StatusBlock
          kind="incomplete"
          className="mb-2 p-3"
          inlineTitle
          title={keptCopy.over}
          role="alert"
          action={
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                dismissOver();
                textareaRef.current?.focus();
              }}
            >
              {t.common.dismiss}
            </Button>
          }
        >
          {keptCopy.overAgain}
        </StatusBlock>
      )}
      {manageModels && !earlyComposer && <ModelNoticeLine />}
      <ComposerStatus
        failure={sendFailure}
        violations={uploadViolations}
        dismissFiles={(code) =>
          setUploadViolations((previous) =>
            previous.filter((violation) => violation.code !== code),
          )
        }
        nearlyFull={nearlyFull}
        newChatHref={newChatHref}
        retry={() => {
          const form =
            textareaRef.current?.form ??
            inlineSkillTextRef.current?.closest("form");
          form?.requestSubmit();
        }}
      />
      {busyComposer && textInput.value.trim() && (
        <fieldset className="bg-surface mb-2 grid gap-1 rounded-[var(--composer-radius)] border p-2 text-sm">
          <legend className="sr-only">{t.composer.timing}</legend>
          <label className="hover:bg-muted flex cursor-pointer items-start gap-3 rounded-lg px-1 py-2">
            <input
              type="radio"
              name="run-input-mode"
              className="mt-0.5"
              checked={runInputMode === "queue"}
              onChange={() => setRunInputMode("queue")}
            />
            <span>
              <span className="block font-medium">{t.composer.queue}</span>
              <span className="text-muted-foreground block text-xs">
                {t.composer.queueHelp}
              </span>
            </span>
          </label>
          {allowBusySteer && (
            <label className="hover:bg-muted flex cursor-pointer items-start gap-3 rounded-lg px-1 py-2">
              <input
                type="radio"
                name="run-input-mode"
                className="mt-0.5"
                checked={runInputMode === "steer"}
                onChange={() => setRunInputMode("steer")}
              />
              <span>
                <span className="block font-medium">{t.composer.steer}</span>
                <span className="text-muted-foreground block text-xs">
                  {t.composer.steerHelp}
                </span>
              </span>
            </label>
          )}
        </fieldset>
      )}
      <PromptInput
        className={cn(
          "bg-surface relative z-10 rounded-[var(--composer-radius)] transition-all duration-300 ease-out *:data-[slot='input-group']:rounded-[var(--composer-radius)]",
          newChatHeading
            ? "flex min-h-0 flex-col *:data-[slot='input-group']:min-h-0"
            : isWelcomeMode && "shrink-0",
          // Keep the editor, control row, padding and border inside the form.
          newChatHeading && !earlyComposer && "min-h-[min(8rem,128px)]",
          showNewChatNotice && "[@media(max-height:450px)]:min-h-28",
          !composerLocked && "cursor-text",
          polishingInput &&
            "shadow-primary/10 ring-primary/25 shadow-lg ring-1",
          className,
        )}
        disabled={earlyComposer || composerLocked}
        globalDrop={!earlyComposer && canAddAttachments}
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
        onPointerDown={(event) => {
          props.onPointerDown?.(event);
          const { currentTarget, target, clientX, clientY } = event;
          if (
            event.defaultPrevented ||
            earlyComposer ||
            event.button !== 0 ||
            !event.isPrimary ||
            !(target instanceof Element) ||
            !currentTarget.contains(target) ||
            target.closest(COMPOSER_PRESS_CONTROLS)
          ) {
            return;
          }
          // Disabled buttons can be transparent to hit testing. Their space
          // still belongs to the button.
          const pressedDisabledButton = Array.from(
            currentTarget.querySelectorAll("button:disabled"),
          ).some((button) => {
            const { left, top, right, bottom } = button.getBoundingClientRect();
            return (
              clientX >= left &&
              clientX < right &&
              clientY >= top &&
              clientY < bottom
            );
          });
          if (pressedDisabledButton) return;
          if (composerLocked) {
            event.preventDefault();
            return;
          }

          // Focus within the gesture. Presses that begin in an editor keep
          // the browser's native caret, word selection and drag behavior.
          const field = textareaRef.current;
          if (!field && !inlineSkillTextRef.current) return;
          event.preventDefault();
          if (inlineSkillTextRef.current) {
            focusContentEditableEnd(inlineSkillTextRef.current);
          } else if (field) {
            field.focus();
            field.setSelectionRange(field.value.length, field.value.length);
          }
        }}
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
        {/* Above the box itself: in a new chat the part around it fills the page. */}
        {showSkillSuggestions && (
          <div
            className="absolute right-0 bottom-full left-0 z-40 mb-2 px-1"
            style={{ transform: `translateY(${listRoom.over}px)` }}
          >
            <div
              aria-label="Skill suggestions"
              className="bg-popover/95 text-popover-foreground border-border overflow-y-auto rounded-xl border p-1 shadow-lg backdrop-blur-sm [overflow-anchor:none]"
              style={{ maxHeight: `min(18rem,40dvh,${listRoom.height}px)` }}
              onScroll={rememberBelowView}
              ref={suggestionList}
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
                    onMouseEnter={() => highlight(index)}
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
        {polishingInput && (
          <div
            aria-hidden="true"
            className="border-primary/30 bg-primary/5 pointer-events-auto absolute inset-0 z-20 animate-pulse cursor-wait rounded-2xl border opacity-80"
          />
        )}
        <PromptInputHeader
          className="max-h-[min(12rem,25dvh)] flex-wrap overflow-y-auto overscroll-contain px-3 pt-3 pb-0 empty:hidden"
          onClickCapture={(event) => {
            const button =
              event.target instanceof Element
                ? event.target.closest(
                    "button[data-remove-attachment], [data-device-attachment] > button",
                  )
                : null;
            if (!button || event.detail !== 0) return;
            const buttons = Array.from(
              event.currentTarget.querySelectorAll<HTMLButtonElement>(
                "button[data-remove-attachment], [data-device-attachment] > button",
              ),
            );
            const next =
              buttons[
                buttons.findIndex((candidate) => candidate === button) + 1
              ];
            (
              next ??
              inlineSkillTextRef.current ??
              textareaRef.current
            )?.focus();
          }}
        >
          {references.references.map((reference) => {
            const title =
              reference.title ?? t.inputBox.conversationReference.untitled;
            return (
              <span
                key={reference.id}
                className="bg-muted inline-flex max-w-full items-center gap-1 rounded-md px-2 text-sm"
                data-composer-chip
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
          {!earlyComposer && modelSubmitError && (
            <div
              role="status"
              className="text-muted-foreground flex w-full flex-wrap items-center gap-x-2 text-sm"
              data-testid="model-availability"
            >
              <span>{modelSubmitError}</span>
              {noModel && manageModels && <OpenAIModels />}
              {modelsError && !noModel && (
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
              data-theme-part="chip"
              key={chip.file.path}
              className="flex max-w-72 items-center gap-2 rounded border px-2 py-1 text-sm"
              data-composer-chip
            >
              <div className="min-w-0">
                <AttachmentName name={chip.file.filename} />
                <div className="text-muted-foreground truncate text-xs">
                  {t.inputBox.conversationFile.from(chip.sourceTitle)}
                </div>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                data-remove-attachment=""
                aria-label={t.composer.remove(chip.file.filename)}
                onClick={() => imports.remove([chip])}
              >
                <XIcon />
              </Button>
            </div>
          ))}
          {agentFiles?.content && (
            <div className="contents" data-composer-chip>
              {agentFiles.content}
            </div>
          )}
          <PromptInputAttachments className="contents p-0">
            {(attachment) =>
              (!agentFiles ||
                agentFiles.pendingPartIds.includes(attachment.id)) && (
                <div className="max-w-60">
                  <div className="relative">
                    <PromptInputAttachment
                      data={attachment}
                      data-device-attachment
                      className={
                        attachment.filename ? "[&>span]:opacity-0" : undefined
                      }
                      data-composer-chip
                      removeLabel={t.composer.remove(
                        attachment.filename ?? t.composer.attach,
                      )}
                    />
                    {attachment.filename && (
                      <div
                        aria-hidden
                        className="pointer-events-none absolute inset-y-0 right-[calc(var(--control-target-size)+6px)] left-[32px] flex items-center text-sm font-medium"
                      >
                        <AttachmentName name={attachment.filename} />
                      </div>
                    )}
                  </div>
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
          {sidecar && sidecar.conversationQuotes.length > 0 && (
            <div className="contents" data-composer-chip>
              <ReferenceAttachmentSummary
                references={sidecar.conversationQuotes}
                testId="conversation-quote-attachment"
                onClear={() => sidecar.clearConversationQuotes()}
              />
            </div>
          )}
        </PromptInputHeader>
        <PromptInputHeader className="flex-wrap px-3 pt-3 pb-0 empty:hidden">
          <VoiceInputStatus phase={recordingPhase} onCancel={abortRecording} />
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
        </PromptInputHeader>
        <div
          className={cn(
            // In pixels at most: large text must not crowd out the bar below.
            "relative min-h-[min(4rem,64px)] w-full min-w-0 px-3 py-[min(0.75rem,12px)]",
            newChatHeading && !earlyComposer && "flex flex-col",
            showNewChatNotice &&
              "[@media(max-height:450px)]:min-h-12 [@media(max-height:450px)]:basis-16",
          )}
          data-composer-field-area
        >
          {/* The native label also works before the composer scripts arrive. */}
          {earlyComposer && (
            <label
              aria-hidden="true"
              className="absolute inset-0 cursor-text"
              htmlFor={textareaId}
            />
          )}
          {selectedSlashSkill ? (
            <div
              className={cn(
                "min-h-6 w-full min-w-0 cursor-text overflow-y-auto text-base leading-6 break-all whitespace-pre-wrap md:text-sm",
                textRoom,
              )}
            >
              <SlashSkillChip
                name={selectedSlashSkill.name}
                className="mr-2 max-w-[min(11rem,45%)] align-top"
                onRemove={clearSelectedSlashSkill}
              />
              <span
                aria-label={t.composer.message}
                aria-multiline="true"
                contentEditable={!composerLocked}
                data-empty={textInput.value.length === 0}
                data-placeholder={placeholder}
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
                aria-placeholder={placeholder}
                ref={inlineSkillTextRef}
                role="textbox"
                aria-describedby={boxDescription}
                suppressContentEditableWarning
                className={cn(
                  "outline-none",
                  "before:text-muted-foreground before:pointer-events-none",
                  "data-[empty=true]:before:content-[attr(data-placeholder)]",
                  composerLocked && "cursor-not-allowed opacity-50",
                )}
                data-message-box
                tabIndex={composerLocked ? -1 : 0}
              />
            </div>
          ) : (
            <PromptInputTextarea
              data-message-box
              className={cn(
                "min-h-6! w-full min-w-0 p-0! leading-6!",
                textRoom,
                earlyComposer && "relative",
              )}
              id={textareaId}
              disabled={!earlyComposer && composerLocked}
              preserveNativeText={preserveNativeText}
              aria-label={t.composer.message}
              aria-describedby={boxDescription}
              placeholder={placeholder}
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
        <PromptInputFooter
          className={cn(
            "@container/bar min-w-0 shrink-0 flex-wrap gap-[min(0.125rem,2px)] px-[min(0.5rem,8px)] pb-[min(0.75rem,12px)] sm:gap-1",
            // The name of the model is cut before the bar wraps.
            "has-[[data-answers]]:flex-nowrap @max-[19.5rem]/bar:[&:has([data-answers])_[data-testid=add-attachments-button]]:gap-0! @max-[19.5rem]/bar:[&:has([data-answers])_[data-testid=add-attachments-button]]:text-[0px]! [&:has([data-answers])>div]:min-w-0 [&:has([data-answers])>div]:flex-nowrap [&:has([data-answers])>div:first-child]:shrink-0",
            // Where a named setting leaves no room for "Attach", it goes to its
            // icon; then the bar wraps. "Reasoning mode" is the longer name.
            "@max-[19.5rem]/bar:[&:has([data-named])_[data-testid=add-attachments-button]]:gap-0! @max-[19.5rem]/bar:[&:has([data-named])_[data-testid=add-attachments-button]]:text-[0px]!",
            "@max-[20.25rem]/bar:[&:has([data-named=thinking])_[data-testid=add-attachments-button]]:gap-0! @max-[20.25rem]/bar:[&:has([data-named=thinking])_[data-testid=add-attachments-button]]:text-[0px]!",
            // Large text on a phone: 44px icons. The chosen setting keeps its word.
            "@max-[16rem]/bar:[&_button:not([data-testid=composer-options])]:size-[44px]! @max-[16rem]/bar:[&_button:not([data-testid=composer-options])]:min-h-0! @max-[16rem]/bar:[&_button:not([data-testid=composer-options])]:min-w-0! @max-[16rem]/bar:[&_button:not([data-testid=composer-options])]:gap-0! @max-[16rem]/bar:[&_button:not([data-testid=composer-options])]:p-0! @max-[16rem]/bar:[&_button:not([data-testid=composer-options])]:text-[0px]!",
          )}
        >
          {earlyComposer ? (
            <div className="grow" />
          ) : (
            <PromptInputTools className="flex min-w-0 grow flex-wrap gap-[min(0.125rem,2px)] sm:gap-1">
              {allowAttachments && (
                <AddAttachmentsButton
                  triggerRef={attachButton}
                  open={attachmentsOpen}
                  onOpenChange={setAttachmentsOpen}
                  returnFocus={newChatAttachmentStarter}
                  className="px-2!"
                  disabled={!canAddAttachments}
                  unavailable={attachmentsUnavailable}
                  disabledReason={
                    steering ? t.inputBox.runInputSteerTextOnly : undefined
                  }
                  uploadLimits={configuredUploadLimits}
                  agentName={agentFiles?.name}
                  agentPrivate={agentFiles?.private}
                  openPicker={
                    !busyComposer &&
                    conversationFilePicker &&
                    user?.id &&
                    !isMockThread
                      ? (personal) =>
                          setOpenPicker((previous) => ({
                            owner: imports.owner,
                            personal,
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
                    agentReadAllowed={hasCeiling(
                      user.permissions,
                      "agents:read",
                    )}
                    openRequest={openPicker.request}
                    personal={openPicker.personal}
                    focusAfterClose={(saved) => {
                      const target = saved
                        ? (inlineSkillTextRef.current ?? textareaRef.current)
                        : attachButton.current;
                      target?.focus({ preventScroll: true });
                    }}
                    destination={destination}
                    maxBytes={
                      (!agentFiles || openPicker.personal) &&
                      uploadLimits &&
                      configuredUploadLimits
                        ? Math.min(
                            configuredUploadLimits.max_file_size,
                            Math.max(
                              0,
                              (agentFiles
                                ? configuredUploadLimits.max_total_size -
                                  (agentFiles.restoredBytes ?? 0)
                                : uploadLimits.max_total_size) -
                                attachmentParts.reduce(
                                  (total, part) =>
                                    total + (part.file?.size ?? 0),
                                  0,
                                ),
                            ),
                          )
                        : undefined
                    }
                    close={() => setOpenPicker(null)}
                    onSaved={(file, sourceTitle) => {
                      personAttached.reportSaved(file.filename);
                      if (agentFiles) {
                        agentFiles.restoreFiles([file]);
                      } else if (sourceTitle !== undefined) {
                        imports.add(file, sourceTitle);
                      }
                    }}
                  />
                )}
              {showRecording && (
                <RecordingButton
                  disabled={composerLocked}
                  phase={recordingPhase}
                  supported={recordingSupported}
                  onToggle={toggleRecording}
                />
              )}
              {!showRecording && voiceInputSupported && (
                <VoiceInputButton
                  disabled={composerLocked}
                  listening={voiceListening}
                  supported={voiceInputSupported}
                  onToggle={toggleVoiceInput}
                />
              )}
              {goalObjectiveCounter && (
                <span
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
            </PromptInputTools>
          )}
          <PromptInputTools className="ml-auto flex max-w-full flex-wrap justify-end gap-[min(0.125rem,2px)] sm:gap-1">
            {!earlyComposer && status === "streaming" && allowStop && (
              <Button
                type="button"
                variant="outline"
                className="min-h-11 gap-1 px-2 aria-disabled:opacity-50"
                // Its visible word comes first, so speech input finds it.
                aria-label={t.composer.stopCurrent}
                // Not `disabled`: that drops a keyboard reader's focus.
                aria-disabled={stopDisabled || polishingInput}
                onClick={polishingInput ? undefined : handleStopStreaming}
              >
                <SquareIcon /> {t.composer.stop}
              </Button>
            )}
            {!earlyComposer && status !== "streaming" && (
              <ComposerOptions
                selectedMode={
                  chatChoice
                    ? resolveChatMode(context.mode, selectedModel)
                    : (context.mode ?? "flash")
                }
                selectedModel={selectedModel}
                models={models}
                onMode={handleModeSelect}
                onModel={handleModelSelect}
                admin={user?.system_role === "admin"}
                currentEffort={displayedEffort}
                minimumEffort
                onEffort={
                  supportReasoningEffort
                    ? handleReasoningEffortSelect
                    : undefined
                }
                disabled={composerLocked || recording}
                polishDisabled={inputPolishDisabled}
                canUndoPolish={inputPolishUndoAvailable}
                onPolish={() => void handlePolishInput()}
                onUndoPolish={handleUndoInputPolish}
                kept={
                  chatChoice && {
                    chatChoice,
                    agent: defaultModelName
                      ? {
                          name: draftAgentName ?? defaultModelName,
                          model: defaultModelName,
                        }
                      : null,
                  }
                }
              />
            )}
            <PromptInputSubmit
              className="size-11 rounded-full"
              status={runInputSending || pressWaits ? "submitted" : "ready"}
              aria-label={t.inputBox.send}
              aria-describedby={
                earlyComposer ? "early-composer-explanation" : undefined
              }
              title={t.inputBox.send}
              disabled={
                earlyComposer ||
                recording ||
                composerLocked ||
                agentFiles?.uploading === true ||
                (status === "streaming" && !busyComposer) ||
                (steering &&
                  (attachmentParts.length > 0 || restoredFileCount > 0)) ||
                (!textInput.value.trim() &&
                  attachmentParts.length === 0 &&
                  restoredFileCount === 0) ||
                (status !== "streaming" &&
                  draftNeedsModel &&
                  !choiceWaits &&
                  Boolean(modelSubmitError))
              }
            />
          </PromptInputTools>
        </PromptInputFooter>
      </PromptInput>
      {!isWelcomeMode && (
        <div className="bg-background absolute right-0 -bottom-4 left-0 z-0 hidden h-4 print:block forced-colors:block" />
      )}

      {earlyComposer && (
        <p
          id="early-composer-explanation"
          className="text-muted-foreground text-center text-sm"
        >
          {t.newChat.waitingToSend(t.pages.appName)}
        </p>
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
  const label = listening ? t.inputBox.voiceInputStopLabel : t.composer.speak;

  return (
    <Tooltip content={<span className="block max-w-72">{tooltipContent}</span>}>
      <PromptInputButton
        aria-label={label}
        aria-pressed={listening}
        className={cn(
          "size-11 px-2!",
          listening && "text-primary bg-primary/10 hover:bg-primary/15",
        )}
        data-testid="voice-input-button"
        disabled={(disabled ?? false) || !supported}
        onClick={onToggle}
      >
        {listening ? (
          <SquareIcon className="size-3 fill-current" />
        ) : (
          <MicIcon />
        )}
      </PromptInputButton>
    </Tooltip>
  );
}

function AddAttachmentsButton({
  triggerRef,
  open,
  onOpenChange: setOpen,
  returnFocus,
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
  open: boolean;
  onOpenChange: (open: boolean) => void;
  returnFocus: React.RefObject<HTMLElement | null>;
  triggerRef: React.RefObject<HTMLButtonElement | null>;
  className?: string;
  disabled?: boolean;
  disabledReason?: string;
  uploadLimits?: UploadLimits;
  unavailable?: boolean;
  agentName?: string;
  agentPrivate?: boolean;
  openPicker?: (personal: boolean) => void;
  pickerFull?: boolean;
}) {
  const { t, locale } = useI18n();
  const attachments = usePromptInputAttachments();
  const label = agentName
    ? t.composer.attachFor(agentName)
    : t.composer.attachTitle;
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <PromptInputButton
          type="button"
          onClick={() => {
            returnFocus.current = null;
          }}
          aria-label={t.composer.attach}
          className={cn("min-h-11 gap-1 px-2!", className)}
          ref={triggerRef}
          data-testid="add-attachments-button"
          disabled={disabled}
          title={
            disabledReason ??
            (unavailable ? t.chat.filesUnavailable : undefined)
          }
        >
          <PaperclipIcon />
          {t.composer.attach}
        </PromptInputButton>
      </DialogTrigger>
      <DialogContent aria-describedby={undefined} returnFocus={returnFocus}>
        <DialogHeader>
          <DialogTitle>{label}</DialogTitle>
        </DialogHeader>
        {agentName && !agentPrivate && (
          <p className="text-sm">{t.inputBox.agentFile.hint(agentName)}</p>
        )}
        <div>
          <ConversationActionRow
            icon={<PaperclipIcon />}
            detail={
              uploadLimits
                ? t.composer.limits(
                    uploadLimits.max_files,
                    composerUploadSize(uploadLimits.max_file_size, locale),
                    composerUploadSize(uploadLimits.max_total_size, locale),
                  )
                : undefined
            }
            onClick={() => {
              setOpen(false);
              attachments.openFileDialog();
            }}
          >
            {t.composer.device}
          </ConversationActionRow>
          {openPicker && (
            <ConversationActionRow
              icon={<FolderOpenIcon />}
              disabled={pickerFull}
              onClick={() => {
                setOpen(false);
                openPicker(false);
              }}
            >
              {t.inputBox.conversationFile.menu}
            </ConversationActionRow>
          )}
          {openPicker && pickerFull && uploadLimits && (
            <p className="text-muted-foreground px-3 text-sm">
              {t.composer.attachmentLimit(uploadLimits.max_files)}
            </p>
          )}
          {openPicker && (
            <PersonalAttachmentAction
              disabled={pickerFull}
              open={() =>
                closeWorkspaceDialogThen(
                  () => setOpen(false),
                  () => openPicker(true),
                )
              }
            />
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
