import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

import type {
  ClientSetup,
  Localized,
  Scope,
  ServiceCategory,
  ServiceView,
} from "@/core/connections/types";

const packPath = resolve("../deploy/compose/examples/product/connections");
function read<T>(file: string): T {
  return JSON.parse(readFileSync(resolve(packPath, file), "utf8")) as T;
}

const pack = read<{ categories: ServiceCategory[] }>("connections.json");
export const sampleCategories = pack.categories;

type ExampleService = {
  id: string;
  name: string;
  description: Localized;
  client_key: string;
  client?: ClientSetup["client"];
  scopes?: string[];
  kinds: ServiceView["offered"];
  tools: Record<Scope | "shared_synth", string[] | null>;
  key_fields?: NonNullable<ServiceView["key_fields"]>;
  display?: {
    category?: string;
    glyph?: string;
    picture?: string;
    note?: Localized;
    key_help?: Record<string, Localized>;
    limit_notes?: ServiceView["limit_notes"];
  };
};

type ExampleClient = {
  vendor?: string;
  guide?: {
    steps: (Pick<NonNullable<ClientSetup["guide"]>["steps"][number], "text"> &
      Partial<NonNullable<ClientSetup["guide"]>["steps"][number]>)[];
    note?: Localized;
  };
  disconnect_note?: ServiceView["disconnect_note"];
  approvals_address?: string;
};

const clients = new Set(readdirSync(resolve(packPath, "clients")));
const samples = readdirSync(resolve(packPath, "services")).map((file) =>
  read<ExampleService>(`services/${file}`),
);

export function exampleService(id: string): ServiceView {
  const entry = samples.find((item) => item.id === id);
  if (!entry) throw new Error(`Unknown example service: ${id}`);
  const { display } = entry;
  const clientFile = `${entry.client_key}.json`;
  const client = clients.has(clientFile)
    ? read<ExampleClient>(`clients/${clientFile}`)
    : undefined;
  const siblings = samples
    .filter((item) => item.client_key === entry.client_key)
    .map((item) => item.name);
  return {
    service_id: id,
    name: entry.name,
    category: display?.category ?? null,
    description: entry.description,
    note: display?.note,
    picture: display?.picture
      ? `/api/connections/services/${id}/picture`
      : null,
    glyph: display?.glyph,
    offered: entry.kinds,
    status: "on",
    limited: {
      personal: Array.isArray(entry.tools.personal),
      company: Array.isArray(entry.tools.company),
      shared_synth: Array.isArray(entry.tools.shared_synth),
    },
    personal: null,
    company: null,
    limit_notes: display?.limit_notes,
    disconnect_note: client?.disconnect_note,
    approvals_address: client?.approvals_address ?? null,
    shared:
      siblings.length > 1
        ? { vendor: client?.vendor ?? entry.name, services: siblings }
        : undefined,
    key_fields: entry.key_fields?.map(({ name, label, secret }) => ({
      name,
      label,
      secret,
      help: display?.key_help?.[name],
    })),
    setup: entry.client
      ? {
          client: entry.client,
          client_key: entry.client_key,
          state: "needed",
          set_at: null,
          set_by: null,
          scopes: entry.scopes ?? [],
          vendor: client?.vendor ?? entry.name,
          guide: client?.guide
            ? {
                note: client.guide.note ?? null,
                steps: client.guide.steps.map(
                  ({ text, return_address, link }) => ({
                    text,
                    return_address: return_address ?? false,
                    link: link ?? null,
                  }),
                ),
              }
            : null,
        }
      : null,
  };
}

export const exampleServices = samples.map(({ id }) => exampleService(id));
