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
  synth: Pick<SynthView, "name" | "sharing">;
  kind: ConversationKind | null;
}) {
  const { t } = useI18n();
  if (kind === "assignment") return null;
  // The composer's background extends below its border. Paint the line over it.
  return (
    <p className="text-muted-foreground relative z-10 mt-2 text-center text-xs">
      {synth.sharing === "private"
        ? t.synths.privateNotice(synth.name)
        : t.synths.conversation.privacy(synth.name)}
    </p>
  );
}
