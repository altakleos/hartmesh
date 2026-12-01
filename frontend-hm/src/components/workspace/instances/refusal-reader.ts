"use client";

import { usePersonName } from "@/components/workspace/person-name";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import { isOwner, type SynthView } from "@/core/agent-instances/synths";

/** Who reads a refusal, with the owner named as the reader knows them. */
export function useRefusalReader(
  synth: Pick<SynthView, "name" | "access" | "owner_id">,
): RefusalReader {
  const owner = usePersonName(synth.owner_id ?? "", true);
  return {
    name: synth.name,
    isOwner: isOwner(synth),
    owner: synth.owner_id === null ? null : (owner ?? "…"),
  };
}
