import type {
  Connection,
  Connections,
  ServiceView,
} from "@/core/connections/types";

import { exampleService, sampleCategories } from "./connection-catalogue";

export const connection = (changes: Partial<Connection> = {}): Connection => ({
  state: "connected",
  state_reason: null,
  account_label: null,
  connected_at: "2026-12-03T12:00:00Z",
  connected_by: "default",
  agent_count: 0,
  can_cancel_at_service: false,
  method: "sign-in",
  ...changes,
});

/** One service as an administrator's answer carries it, with its number of connections. */
export function adminService(
  id: string,
  count: number | undefined,
  changes: Partial<ServiceView> = {},
): ServiceView {
  const example = exampleService(id);
  const registered = example.setup?.client === "registered";
  return {
    ...example,
    enabled_by: "default",
    enabled_at: "2026-12-03T12:00:00Z",
    unverified: false,
    setup: example.setup && {
      ...example.setup,
      state: registered ? "registered" : "ready",
      set_by: registered ? null : "default",
      set_at: registered ? null : "2026-12-02T12:00:00Z",
    },
    connection_count: count,
    ...changes,
  } as ServiceView;
}

/** The same service as everybody else's answer carries it. */
export const memberService = (
  id: string,
  changes: Partial<ServiceView> = {},
): ServiceView => ({
  ...exampleService(id),
  setup: undefined,
  key_fields: undefined,
  ...changes,
});

/** What the server says of a service that left the catalogue. */
export const withdrawn = (
  id: string,
  count: number | undefined,
  changes: Partial<ServiceView> = {},
) =>
  adminService(id, count, {
    name: id,
    status: "no-longer-offered",
    offered: { personal: null, company: null },
    limited: { personal: false, company: false, shared_synth: false },
    picture: null,
    glyph: null,
    note: null,
    description: null,
    disconnect_note: undefined,
    setup: null,
    key_fields: null,
    ...changes,
  });

export const answer = (
  services: ServiceView[],
  changes: Partial<Connections> = {},
): Connections => ({
  services,
  catalogue: "ready",
  categories: sampleCategories,
  reason: null,
  sign_in: true,
  administrator: true,
  returned: null,
  return_address: "https://work.example/api/connections/callback",
  ...changes,
});
