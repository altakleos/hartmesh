import { useEffect, useRef } from "react";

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
 */
export function useKeptDraft({
  owner,
  draftKey,
  ready,
  current,
  restore,
}: {
  owner: string | undefined;
  draftKey: string;
  ready: boolean;
  current: () => Draft;
  restore: (draft: Draft) => void;
}) {
  const enabled = useAgentInstances().start === true;
  const latest = useRef({ draftKey, current, restore });
  latest.current = { draftKey, current, restore };

  useEffect(() => {
    if (!enabled || !ready || !owner) return;
    void takeKeptDraft(owner, draftKey).then((draft) => {
      // Not by cancelling: the draft is gone from the database by now.
      if (draft && latest.current.draftKey === draftKey)
        latest.current.restore(draft);
    });
    const remove = beforeLeaving(() =>
      keepDraft(owner, draftKey, latest.current.current()),
    );
    // Back from the service's page with this one still in memory.
    const shown = (event: PageTransitionEvent) => {
      if (event.persisted) void forgetKeptDraft(draftKey);
    };
    window.addEventListener("pageshow", shown);
    return () => {
      remove();
      window.removeEventListener("pageshow", shown);
    };
  }, [enabled, ready, owner, draftKey]);
}
