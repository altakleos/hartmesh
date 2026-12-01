import type { AgentInstance, AgentInstanceDetail } from "./api";
import type { SynthDetail, SynthView } from "./synths";

/**
 * The older shape of a synth, for screens that still read it. The owner held
 * every permission there, and a person it is shared with could use and read.
 */
export function legacyInstance(synth: SynthView): AgentInstance {
  return {
    id: synth.id,
    name: synth.name,
    principal: { kind: "nonhuman", subject_id: `agent:${synth.id}` },
    custody: synth.sharing === "private" ? "personal" : "company",
    owner_id: synth.owner_id,
    creator_id: synth.creator_id,
    supervisor: { kind: "human", subject_id: synth.owner_id ?? "" },
    definition_revision: synth.definition_revision,
    home_id: synth.home_id,
    status: synth.status,
    generation: synth.generation,
    permissions: synth.access === "owner" ? 7 : 3,
  };
}

export function legacyDetail(synth: SynthDetail): AgentInstanceDetail {
  return {
    ...legacyInstance(synth),
    home_generation: synth.home_generation,
    home: synth.home,
    execution: synth.execution,
    activity: {
      running_runs: synth.working ? 1 : 0,
      running: [],
      last_active_at: synth.activity.last_active_at,
      open_conversations: synth.activity.open_conversations,
    },
  };
}
