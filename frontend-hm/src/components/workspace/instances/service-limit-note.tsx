import type { NeededService } from "@/core/agent-instances/needed-services";
import type { SynthView } from "@/core/agent-instances/synths";
import { useConnectionCopy } from "@/core/connections/hooks";
import { entryText, fillEntry } from "@/core/connections/presentation";

/** That the provider holds back a part of what the service offers. */
export function ServiceLimitNote({
  synth,
  row,
}: {
  synth: Pick<SynthView, "name" | "sharing">;
  row: Pick<NeededService, "name" | "limited" | "limit_note">;
}) {
  const { t, language } = useConnectionCopy();
  if (!row.limited) return null;
  const text =
    entryText(row.limit_note, language) ??
    (synth.sharing === "shared"
      ? t.connections.limit.sharedSynth
      : t.connections.limit.personal);
  return (
    <p>
      {fillEntry(text, {
        name: synth.name,
        service: row.name,
        product: t.pages.appName,
      })}
    </p>
  );
}
