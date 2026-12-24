"use client";

import { UserRoundPlus, Users } from "lucide-react";
import { useId } from "react";

import { NoPlaceNotice } from "@/components/workspace/instances/no-place-notice";
import { useSharedCopy } from "@/components/workspace/instances/use-shared-copy";
import { mayCopy } from "@/core/agent-instances/copies";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { useSynthStart } from "@/core/features/synth-start";
import { useI18n } from "@/core/i18n/hooks";

import { ConversationActionRow } from "./conversation-action-row";

/** The menu's way to let colleagues use this synth: share it, or make a shared copy of a private one. */
export function SynthSharingRow(props: {
  synth: SynthDetail;
  share: () => void;
  go: (destination: string) => void;
}) {
  // Closed, the menu asks for nothing more than it did.
  return useSynthStart() ? <Row {...props} /> : null;
}

function Row({ synth, share, go }: Parameters<typeof SynthSharingRow>[0]) {
  const { t } = useI18n();
  const copy = useSharedCopy();
  const reason = useId();
  if (!copy.offered || !isOwner(synth)) return null;
  if (mayCopy(synth))
    return (
      <>
        <ConversationActionRow
          icon={<Users />}
          aria-describedby={copy.noPlace ? reason : undefined}
          onClick={() => copy.start(synth.id, go)}
        >
          {t.synths.page.makeCopy}
        </ConversationActionRow>
        {copy.noPlace && (
          <NoPlaceNotice id={reason} sentences={copy.noPlace} className="p-3" />
        )}
      </>
    );
  if (
    synth.sharing !== "shared" ||
    (synth.status !== "active" && synth.status !== "suspended")
  )
    return null;
  return (
    <ConversationActionRow icon={<UserRoundPlus />} onClick={share}>
      {t.chatHeader.shareSynth(synth.name)}
    </ConversationActionRow>
  );
}
