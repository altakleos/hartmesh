import { useCallback, useEffect, useRef, useState } from "react";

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
  const [over, setOver] = useState<string>();
  const dismissOver = useCallback(() => setOver(undefined), []);
  // What was last focused or pressed: where the question was asked from.
  const focused = useRef<HTMLElement | null>(null);
  const opener = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!enabled) return;
    const note = ({ target }: FocusEvent) => {
      if (target instanceof HTMLElement) focused.current = target;
    };
    // Safari doesn't focus a button that is clicked: the press says which it was.
    const pressed = ({ target }: MouseEvent) => {
      const control =
        target instanceof Element && target.closest("button, a[href]");
      if (control instanceof HTMLElement) focused.current = control;
    };
    document.addEventListener("focusin", note);
    document.addEventListener("click", pressed, true);
    return () => {
      document.removeEventListener("focusin", note);
      document.removeEventListener("click", pressed, true);
    };
  }, [enabled]);

  useEffect(() => {
    if (!enabled || !ready || !owner) return;
    void takeKeptDraft(
      owner,
      draftKey,
      // What a synth's conversation holds waits until that synth is known.
      (kept) => kept === null || kept === agent,
    ).then((draft) => {
      if (draft === "over") setOver(draftKey);
      // Not by cancelling: the tab's own draft is gone from the database now.
      else if (draft && latest.current.draftKey === draftKey)
        latest.current.restore(draft);
    });
    const remove = beforeLeaving(async () => {
      const draft = latest.current.current();
      if (await keepDraft(owner, draftKey, draft)) return true;
      // Text stays with the tab; only files are lost by leaving.
      if (!draft.files.length && !draft.chips.length && !draft.saved.length)
        return true;
      opener.current = focused.current;
      const go = await new Promise<boolean>((answer) => setAsk({ answer }));
      // Who stays may change the box: what was kept in part would undo that.
      if (!go) await forgetKeptDraft(draftKey);
      return go;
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
    /** Files were left here, and the time they are kept for ran out. */
    over: over === draftKey,
    dismissOver,
    ask: !!ask,
    answer: (go: boolean) => {
      ask?.answer(go);
      setAsk(undefined);
    },
    /** For the dialog's ``onCloseAutoFocus``: back to where it was asked from. */
    back: (event: Event) => {
      const element = opener.current;
      if (!element?.isConnected) return;
      event.preventDefault();
      // The button may still be off while the sign-in it began winds down.
      let frames = 60;
      const focus = () => {
        element.focus();
        if (document.activeElement !== element && frames-- > 0)
          requestAnimationFrame(focus);
      };
      focus();
    },
  };
}
