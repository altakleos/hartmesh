import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { selectChatModelChoice } from "@/core/features/api";
import { useFeatures } from "@/core/features/hooks";

import {
  NOTHING,
  chatsFromBrowser,
  choiceContext,
  choiceFromBrowser,
  choiceKey,
  dropDraft,
  dropHeld,
  generalFromBrowser,
  getHeld,
  giveUpSent,
  hasHandedOver,
  holdDraft,
  holdSent,
  markHandedOver,
  newChatsFromBrowser,
  sameChoice,
  save,
  subscribeToHeld,
  type ChoiceContext,
  type Held,
} from "./chat-choice";
import { handOverChoices, loadChoice, type Choice } from "./chat-choice-api";
import { MODELS_QUERY_KEY, loadModelsSortingPicks, useModels } from "./hooks";

/** How often the server is asked whether it keeps what a message went with. */
const ASKS = 5;
const ASK_AGAIN_MS = 1000;
/** After this long without an answer a choice counts as one that can't be read, until the answer comes. */
const WAIT_MS = 5000;

export interface ChatChoicePlace {
  /** The chat isn't on the server yet. */
  isNew: boolean;
  /** A model fixed by the agent. It disables the initial values. */
  agentModel?: string | null;
  /** The agent is still being read. */
  isLoading?: boolean;
  /** The agent could not be read. */
  isUnread?: boolean;
  isOff?: boolean;
}

export interface ChatChoice {
  /** Not known yet. */
  isLoading: boolean;
  /** Could not be read. A message goes with what the server keeps, and nothing can be chosen. */
  isUnread: boolean;
  /** What the next message goes with; says nothing while it isn't known. */
  choice: Choice;
  context: ChoiceContext;
  /** What the person set for new chats; null where that doesn't count or isn't known. */
  newChats: Choice | null;
  /** Whether that is known; `failed`: what was set last is not on the server. */
  newChatsState: "known" | "loading" | "unread" | "failed";
  /** Of the chat, or of the setting for new chats: not on the server. */
  unsaved: "saving" | "failed" | null;
  choose: (change: Partial<Choice>) => void;
  setNewChats: (choice: Choice) => void;
  /** Save, or read, once more what failed. */
  retry: () => void;
  /**
   * The server has taken a message for the chat, which went with `sent`; not
   * given for a run that this page did not send by itself.
   */
  admitted: (chat: string, sent?: ChoiceContext["model_choice"]) => void;
}

/** "Nothing chosen" is a choice; these two are none, and never treated as one. */
type NotKnown = "loading" | "unread";

function isKnown(one: Choice | NotKnown): one is Choice {
  return typeof one !== "string";
}

function useHeld(account: string | undefined, chat: string | null) {
  return useSyncExternalStore(
    subscribeToHeld,
    () => (account ? getHeld(account, chat) : undefined),
    () => undefined,
  );
}

function worst(...states: (Held | undefined)[]): ChatChoice["unsaved"] {
  const of = (state: Held["state"]) =>
    states.some((one) => one?.state === state);
  return of("failed") ? "failed" : of("saving") ? "saving" : null;
}

/** True once something, told apart by `what`, has been waited for too long. */
function useTooLong(waits: boolean, what: string): boolean {
  const [late, setLate] = useState(false);
  useEffect(() => {
    if (!waits) return;
    const timer = setTimeout(() => setLate(true), WAIT_MS);
    return () => {
      clearTimeout(timer);
      setLate(false);
    };
  }, [waits, what]);
  return waits && late;
}

/** Null while choices are not kept by the server: then the browser's own settings hold. */
export function useChatChoice(
  threadId: string,
  {
    isNew,
    agentModel,
    isLoading = false,
    isUnread = false,
    isOff = false,
  }: ChatChoicePlace,
): ChatChoice | null {
  const account = useAuth(true)?.user?.id;
  const client = useQueryClient();
  const { data: ready } = useFeatures(selectChatModelChoice, {
    enabled: !isOff && !!account,
  });
  // Until the server has answered, a browser that has handed over knows it.
  const open = !isOff && !!account && (ready ?? hasHandedOver(account));
  const { models } = useModels({ enabled: open });
  const heldChat = useHeld(account, threadId);
  const heldSetting = useHeld(account, null);

  const handover = useQuery({
    queryKey: ["model-choices-handed-over", account],
    enabled: open,
    staleTime: Infinity,
    retry: 1,
    refetchOnWindowFocus: false,
    queryFn: async () => {
      if (!account || hasHandedOver(account)) return true;
      // Loading the list also sorts the names that older versions stored.
      const list = await client.ensureQueryData({
        queryKey: MODELS_QUERY_KEY,
        queryFn: ({ signal }) => loadModelsSortingPicks(signal),
      });
      await handOverChoices(
        chatsFromBrowser(),
        generalFromBrowser(list.models),
        newChatsFromBrowser(list.models),
      );
      markHandedOver(account);
      // What was read before says "nothing kept" of chats that have a row now.
      await client.resetQueries({ queryKey: ["model-choice", account] });
      return true;
    },
  });

  const chat = useQuery({
    queryKey: choiceKey(account ?? "", threadId),
    enabled: open && !isNew,
    queryFn: ({ signal }) => loadChoice(threadId, signal),
    retry: 1,
    refetchInterval: heldChat?.state === "sent" ? ASK_AGAIN_MS : false,
  });
  const setting = useQuery({
    queryKey: choiceKey(account ?? "", null),
    enabled: open && !agentModel,
    queryFn: ({ signal }) => loadChoice(null, signal),
    retry: 1,
  });

  const row = isNew ? undefined : chat.data;
  const begins = (isNew || !!row?.begins) && heldChat?.state !== "sent";
  const missing = (query: { isError: boolean }): NotKnown =>
    query.isError ? "unread" : "loading";

  /** Initial values for a new chat. */
  const fresh = ((): Choice | NotKnown => {
    if (heldSetting?.choice) return heldSetting.choice;
    if (!setting.data) return missing(setting);
    if (setting.data.kept || handover.isSuccess) return setting.data;
    return handover.isError ? newChatsFromBrowser(models) : "loading";
  })();
  const holds = ((): Choice | NotKnown => {
    if (heldChat?.choice) return heldChat.choice;
    if (heldChat) return missing(chat);
    if (isLoading) return "loading";
    if (row?.kept) return row;
    if (!isNew && !row) return missing(chat);
    if (begins) {
      if (isUnread) return "unread";
      return agentModel ? NOTHING : fresh;
    }
    if (handover.isPending) return "loading";
    // Past its first message and without a record.
    return handover.isError ? choiceFromBrowser(threadId, models) : NOTHING;
  })();
  const waits = open && holds === "loading";
  const late = useTooLong(waits, threadId);
  const settingLate = useTooLong(
    open && !agentModel && fresh === "loading",
    account ?? "",
  );
  const state = isKnown(holds) ? "known" : late ? "unread" : holds;
  const newChatsState =
    heldSetting?.state === "failed"
      ? "failed"
      : agentModel || isKnown(fresh)
        ? "known"
        : settingLate
          ? "unread"
          : fresh;
  const known = state === "known";
  const { model_name, mode } = isKnown(holds) ? holds : NOTHING;
  const choice = useMemo<Choice>(
    () => ({ model_name, mode }),
    [model_name, mode],
  );
  const chosen = heldChat?.state === "draft" || heldChat?.state === "failed";
  // Before the import the server is unaware of the local values.
  const copy =
    known || !account || handover.isSuccess || hasHandedOver(account)
      ? null
      : choiceFromBrowser(threadId, models);
  const copyName = copy?.model_name;
  const copyMode = copy?.mode;
  const context = useMemo<ChoiceContext>(
    () =>
      known
        ? choiceContext(choice, chosen)
        : {
            model_name: undefined,
            mode: undefined,
            model_choice:
              copyName === undefined || copyMode === undefined
                ? {}
                : { model_name: copyName, mode: copyMode },
          },
    [known, choice, chosen, copyName, copyMode],
  );
  const setName = isKnown(fresh) ? fresh.model_name : undefined;
  const setMode = isKnown(fresh) ? fresh.mode : undefined;
  const newChats = useMemo<Choice | null>(
    () =>
      agentModel || setName === undefined || setMode === undefined
        ? null
        : { model_name: setName, mode: setMode },
    [agentModel, setName, setMode],
  );

  const now = useRef({ choice, known, row, begins, heldChat, heldSetting });
  now.current = { choice, known, row, begins, heldChat, heldSetting };

  // A chat left without a message keeps nothing.
  useEffect(
    () => () => {
      if (account) dropDraft(account, threadId);
    },
    [account, threadId],
  );

  // What a message went with is held until the server is seen to keep it.
  const asked = useRef<{ one?: Held; times: number }>({ times: 0 });
  const { data: answer, dataUpdatedAt: answeredAt } = chat;
  useEffect(() => {
    if (!account || isNew || heldChat?.state !== "sent") return;
    if (!answer || answeredAt < heldChat.at) return;
    if (asked.current.one !== heldChat)
      asked.current = { one: heldChat, times: 0 };
    asked.current.times += 1;
    if (!answer.kept && asked.current.times < ASKS) return;
    const { choice, own } = heldChat;
    // What is there now counts, also when it is another choice: it may have
    // been made elsewhere since. The page never writes over it by itself.
    if (own && choice && !answer.kept)
      giveUpSent(account, threadId, choice, heldChat);
    else dropHeld(account, threadId, heldChat);
  }, [account, answer, answeredAt, heldChat, isNew, threadId]);

  const keep = useCallback(
    (next: Choice) => {
      if (!account) return;
      if (now.current.begins) holdDraft(account, threadId, next);
      else void save(client, account, threadId, next);
    },
    [account, client, threadId],
  );
  const choose = useCallback(
    (change: Partial<Choice>) => {
      // Half of a choice beside something unknown would be a guess.
      if (now.current.known) keep({ ...now.current.choice, ...change });
    },
    [keep],
  );
  const setNewChats = useCallback(
    (next: Choice) => {
      if (!account) return;
      // This chat goes on as it is, whatever new ones start with from now on.
      if (now.current.begins && now.current.known) keep(now.current.choice);
      void save(client, account, null, next);
    },
    [account, client, keep],
  );
  // Also what has no answer yet: it is asked anew.
  const { refetch: readChat } = chat;
  const { refetch: readSetting } = setting;
  const { refetch: handOver } = handover;
  const chatUnread = open && !isNew && !chat.data;
  const settingUnread = open && !agentModel && !setting.data;
  const notHandedOver = open && !handover.data;
  const retry = useCallback(() => {
    /** A read without an answer is given up first; else it would only be waited for. */
    const anew = async (queryKey: readonly unknown[], read: () => unknown) => {
      await client.cancelQueries({ queryKey, exact: true });
      read();
    };
    if (!account) return;
    const { heldChat, heldSetting } = now.current;
    if (heldChat?.state === "failed")
      void save(client, account, threadId, heldChat.choice);
    if (heldSetting?.state === "failed")
      void save(client, account, null, heldSetting.choice);
    if (chatUnread) void anew(choiceKey(account, threadId), readChat);
    if (settingUnread) void anew(choiceKey(account, null), readSetting);
    if (notHandedOver)
      void anew(["model-choices-handed-over", account], handOver);
    if (isUnread) void client.invalidateQueries({ queryKey: ["agents"] });
  }, [
    account,
    chatUnread,
    client,
    handOver,
    isUnread,
    notHandedOver,
    readChat,
    readSetting,
    settingUnread,
    threadId,
  ]);
  const admitted = useCallback(
    (chatId: string, sent?: ChoiceContext["model_choice"]) => {
      if (!account || !sent) return;
      const { row, heldChat } = now.current;
      if (heldChat?.state === "saving") return;
      const { model_name, mode, chosen = false } = sent;
      const went =
        model_name === undefined || mode === undefined
          ? null
          : { model_name, mode };
      const waits =
        heldChat?.state === "draft" || heldChat?.state === "failed"
          ? heldChat
          : null;
      if (chatId !== threadId) dropDraft(account, threadId);
      if (waits && !(chosen && went && sameChoice(waits.choice, went))) {
        // Chosen after the message had gone: the chat is there now, so it can be saved.
        if (waits.state === "draft")
          void save(client, account, chatId, waits.choice);
        return;
      }
      if (!waits && !heldChat && row?.kept) return;
      const before = heldChat?.state === "sent" && heldChat.own;
      holdSent(account, chatId, went, chosen || before);
      void client.invalidateQueries({ queryKey: choiceKey(account, chatId) });
    },
    [account, client, threadId],
  );

  const unsaved = worst(heldChat, heldSetting);
  return useMemo(
    () =>
      open
        ? {
            isLoading: state === "loading",
            isUnread: state === "unread",
            choice,
            context,
            newChats,
            newChatsState,
            unsaved,
            choose,
            setNewChats,
            retry,
            admitted,
          }
        : null,
    [
      open,
      state,
      choice,
      context,
      newChats,
      newChatsState,
      unsaved,
      choose,
      setNewChats,
      retry,
      admitted,
    ],
  );
}
