import type { SynthDetail, SynthView } from "@/core/agent-instances/synths";

export const SYNTH_ID = "a".repeat(32);

/** A shared synth owned by `owner-1`, as its owner receives it. */
export function synthView(overrides: Partial<SynthView> = {}): SynthView {
  return {
    id: SYNTH_ID,
    name: "Nova",
    status: "active",
    generation: 3,
    home_id: "home-1",
    definition_revision: "revision-1",
    creator_id: "owner-1",
    owner_id: "owner-1",
    sharing: "shared",
    access: "owner",
    shared_count: 2,
    memory_enabled: true,
    ownerless_since: null,
    working: false,
    shared_by: null,
    shared_at: null,
    owner_since: "2026-11-01T09:00:00Z",
    owner_set_by: "owner-1",
    owner_set_how: "created",
    is_new: false,
    before_upgrade: false,
    ...overrides,
  };
}

export function synthDetail(overrides: Partial<SynthDetail> = {}): SynthDetail {
  return {
    ...synthView(),
    home_generation: 4,
    activity: { assignments: [], last_active_at: null, open_conversations: 0 },
    home: { state: "available", workspace: "absent" },
    execution: { execution: "ready", reason: null },
    ...overrides,
  };
}
