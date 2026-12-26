import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type RefObject,
} from "react";

import * as api from "@/core/agent-instances/api";
import {
  createSynth,
  type CreateSynth,
  type SynthView,
} from "@/core/agent-instances/synths";
import {
  clearCreation,
  earlierCreationID,
  rememberCreation,
} from "@/core/agent-instances/unfinished";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import type { CreationFailure } from "./creation-failure";
import { useSynthCreationPause } from "./synth-creation-pause";

/** Creates a synth and opens its first conversation. `request` gives nothing while the form cannot be sent. */
export function useSynthCreation({
  request,
  submitButton,
  onCreated,
}: {
  request: () => Omit<CreateSynth, "creation_id"> | null;
  submitButton: RefObject<HTMLButtonElement | null>;
  onCreated?: () => void;
}) {
  const { user } = useAuth();
  const { markNoRoom } = useSynthCreationPause();
  const captureSignal = useSpaceActionSignal();
  const queryClient = useQueryClient();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [slow, setSlow] = useState(false);
  const [failure, setFailure] = useState<CreationFailure>();
  // The same request is sent again until its outcome is known.
  const pending = useRef<CreateSynth | null>(null);
  const conversationID = useRef<string | null>(null);
  const [sentName, setSentName] = useState("");

  useEffect(() => {
    if (!busy) {
      setSlow(false);
      return;
    }
    const timer = setTimeout(() => setSlow(true), 10_000);
    return () => clearTimeout(timer);
  }, [busy]);

  function refresh() {
    void queryClient.invalidateQueries({ queryKey: ["features"] });
    void queryClient.invalidateQueries({ queryKey: ["agent-instances"] });
  }
  async function submit() {
    if (busyRef.current || !user) return;
    if (!pending.current) {
      const body = request();
      if (!body) return;
      // A reload forgets the press, not the request that was remembered.
      const creation_id =
        earlierCreationID(user.id, body) ?? api.operationID();
      pending.current = { creation_id, ...body };
      setSentName(body.name);
      rememberCreation(user.id, pending.current);
    }
    submitButton.current?.focus({ preventScroll: true });
    busyRef.current = true;
    setBusy(true);
    setFailure(undefined);
    const signal = captureSignal();
    let created: SynthView | undefined;
    try {
      created = await awaitAbortable(
        createSynth(pending.current, signal),
        signal,
      );
      signal.throwIfAborted();
      clearCreation(user.id);
      onCreated?.();
      pending.current = null;
      refresh();
      conversationID.current ??= api.operationID();
      const chat = await awaitAbortable(
        api.createInstanceConversation(
          created.id,
          conversationID.current,
          signal,
        ),
        signal,
      );
      signal.throwIfAborted();
      router.replace(
        `/workspace/chats/${encodeURIComponent(chat.thread_id)}?welcome=1`,
      );
    } catch (error) {
      if (signal.aborted) return;
      if (created) {
        router.replace(`/workspace/instances?instance=${created.id}&added=1`);
      } else if (error instanceof api.InstanceApiError) {
        clearCreation(user.id);
        pending.current = null;
        setFailure({ type: "refused", error });
        if (error.reason === "synth-none-free") markNoRoom();
        refresh();
      } else setFailure({ type: "unconfirmed" });
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }
  /** Takes a refusal off the page. A request whose outcome is unknown stays. */
  const forget = useCallback(
    () =>
      setFailure((known) => (known?.type === "refused" ? undefined : known)),
    [],
  );
  return { submit, busy, busyRef, slow, failure, forget, sentName };
}
