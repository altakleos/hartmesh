import type { WorkRecord } from "@/core/agent-instances/api";
import type { SynthDetail } from "@/core/agent-instances/synths";

import { synthDetail } from "./synth";

/** A shared synth that the person `reader` owns. */
export function workInstance(
  overrides: Partial<SynthDetail> = {},
): SynthDetail {
  return synthDetail({
    name: "Researcher",
    owner_id: "reader",
    owner_set_by: "reader",
    creator_id: "reader",
    home_id: "b".repeat(32),
    generation: 1,
    ...overrides,
  });
}
export function workRecord(): WorkRecord {
  return {
    id: "c".repeat(32),
    instance_id: "a".repeat(32),
    creator_id: "reader",
    definition_revision: "revision",
    objective: "Review the guide",
    success_criteria: "List gaps",
    priority: "normal",
    review_required: true,
    assignment_revision: 2,
    revision: 5,
    status: "open",
    progress: "",
    next_action: "",
    sources: [],
    review_state: "none",
    outcome: null,
    review: null,
    blocker: null,
    attempt: {
      id: "d".repeat(32),
      status: "running",
      thread_id: "work-chat",
      conversation_readable: true,
      run_id: "run",
      requester_id: "reader",
    },
    execution_available: true,
    availability: "explicit_activation",
    needs_mandate_reconciliation: false,
    current_contents: "not_checked",
    created_at: "2026-10-16T07:00:00Z",
    updated_at: "2026-10-16T07:00:00Z",
  };
}
