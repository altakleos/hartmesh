"use client";

import type {
  ConversationKind,
  SynthView,
} from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";

/** The line under the message box: who reads here, and what the synth remembers. */
export function ConversationPrivacy({
  synth,
  kind,
}: {
  synth: Pick<SynthView, "name" | "sharing" | "memory_enabled">;
  kind: ConversationKind | null;
}) {
  const { t } = useI18n();
  if (kind === "assignment") return null;
  // Keep the notice above the composer background in print and forced colors.
  return (
    <p className="text-muted-foreground relative z-10 mt-2 text-center text-xs">
      {synth.sharing === "private"
        ? t.synths.privateNotice(synth.name)
        : synth.memory_enabled === false
          ? t.synths.conversation.privacyMemoryOff(synth.name)
          : t.synths.conversation.privacy(synth.name)}
    </p>
  );
}
