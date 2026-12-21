/**
 * Made-up answers of the AI models routes, for unit tests and the browser's
 * mock gateway. Makers and model providers are invented.
 */

type Asked =
  | { kind: "provider" }
  | {
      kind: "company";
      key: string;
      model_provider: string | null;
      model_id?: string;
    };

export type RowFixture = {
  name: string;
  display_name: string | null;
  model_provider: string | null;
  logo: { picture: string | null; letter: string };
  asked: Asked[];
  on: boolean;
  switched_off: { by: string | null; at: string | null } | null;
  default: boolean;
  answering: boolean;
  people_last_30_days: number;
  custom_agents: number;
  subagents: number;
};

export const PROVIDER: Asked = { kind: "provider" };
export const key = (id: string, model_provider: string | null): Asked => ({
  kind: "company",
  key: id,
  model_provider,
});

export function row(name: string, extra: Partial<RowFixture> = {}): RowFixture {
  return {
    name,
    display_name: name,
    model_provider: "relayco",
    logo: { picture: null, letter: name.slice(0, 1).toUpperCase() },
    asked: [PROVIDER],
    on: true,
    switched_off: null,
    default: false,
    answering: true,
    people_last_30_days: 0,
    custom_agents: 0,
    subagents: 0,
    ...extra,
  };
}

export const MODEL_PROVIDERS = {
  relayco: { name: "Relayco", picture: null, letter: "R" },
  quillworks: { name: "Quillworks", picture: null, letter: "Q" },
  tallmast: { name: "Tallmast", picture: null, letter: "T" },
};

export type CompanyKeyFixture = {
  id: string;
  provider: string | null;
  address: string | null;
  last_four: string | null;
};

export function read(
  rows: RowFixture[],
  extra: Partial<{
    keys: { id: string; state: string }[];
    notices: { id: string; kind: string; asks: boolean }[];
    provider_keeps_keys: boolean;
    problem: string | null;
    default: Record<string, unknown> | null;
  }> = {},
) {
  const chosen = rows.find((candidate) => candidate.default);
  return {
    rows,
    default: chosen
      ? {
          name: chosen.name,
          source: "administrator",
          by: "Robin Vale",
          at: "2026-12-03T10:00:00Z",
          answering: chosen.answering,
          answered_by: chosen.answering ? chosen.name : null,
        }
      : null,
    switched_on: rows.filter((candidate) => candidate.on).length,
    asks_for_administrator: false,
    provider_keeps_keys: false,
    problem: null,
    notices: [],
    model_providers: MODEL_PROVIDERS,
    ...extra,
    keys: (extra.keys ?? []).map((item) => ({
      people_last_30_days: 0,
      custom_agents: 0,
      subagents: 0,
      ...item,
    })),
  };
}

/** All seven choices start enabled, with no company keys. */
export function providerOnly() {
  return read([
    row("lumen-4-flash", {
      display_name: "Lumen 4 Flash",
      default: true,
      logo: { picture: null, letter: "L" },
    }),
    row("orbit-5", { display_name: "Orbit 5" }),
    row("quarry-max", {
      display_name: "Quarry Max",
      people_last_30_days: 4,
      custom_agents: 1,
    }),
    row("glaze-5-4", { display_name: "Glaze 5.4" }),
    row("kestrel-pro", { display_name: "Kestrel Pro" }),
    row("glaze-5-3-flash", { display_name: "Glaze 5.3 Flash" }),
    row("heron-flash", { display_name: "Heron Flash" }),
  ]);
}
