import { useEffect, useRef, useState } from "react";

import { useAgentInstances } from "@/core/features/hooks";
import {
  beforeLeaving,
  forgetKeptDraft,
  keepDraft,
  takeKeptDraft,
  type Draft,
} from "@/core/threads/kept-draft";

/**
 * Keeps what is in one message box across a sign-in at a service, and puts it
 * back when the box is there again. ``ready`` says that the box holds its own
 * draft, so that nothing restored is overwritten by it afterwards.
 *
 * Where files can't be kept, ``ask`` is set: the person is told before the page
 * is left, and ``answer`` says whether to leave all the same.
 */
export function useKeptDraft({
  owner,
  draftKey,
  agent,
  ready,
  current,
  restore,
}: {
  owner: string | undefined;
  draftKey: string;
  agent: string | null;
  ready: boolean;
  current: () => Draft;
  restore: (draft: Draft) => void;
}) {
  const enabled = useAgentInstances().start === true;
  const latest = useRef({ draftKey, current, restore });
  latest.current = { draftKey, current, restore };
  const [ask, setAsk] = useState<{ answer: (go: boolean) => void }>();

  useEffect(() => {
    if (!enabled || !ready || !owner) return;
    void takeKeptDraft(
      owner,
      draftKey,
      // What a synth's conversation holds waits until that synth is known.
      (kept) => kept === null || kept === agent,
    ).then((draft) => {
      // Not by cancelling: the tab's own draft is gone from the database now.
      if (draft && latest.current.draftKey === draftKey)
        latest.current.restore(draft);
    });
    const remove = beforeLeaving(async () => {
      const draft = latest.current.current();
      if (await keepDraft(owner, draftKey, draft)) return true;
      // Text stays with the tab; only files are lost by leaving.
      if (!draft.files.length) return true;
      return new Promise<boolean>((answer) => setAsk({ answer }));
    });
    // Back from the service's page with this one still in memory.
    const shown = (event: PageTransitionEvent) => {
      if (event.persisted) void forgetKeptDraft(draftKey);
    };
    window.addEventListener("pageshow", shown);
    return () => {
      remove();
      window.removeEventListener("pageshow", shown);
    };
  }, [enabled, ready, owner, draftKey, agent]);

  return {
    ask: !!ask,
    answer: (go: boolean) => {
      ask?.answer(go);
      setAsk(undefined);
    },
  };
}
