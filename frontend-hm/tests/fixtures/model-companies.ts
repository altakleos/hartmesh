/** Made-up answers on where each model's text goes. Every company, model and place is invented. */

type Place = { code: string; name: string; in_text: string };
export const place = (code: string, name: string, in_text = name): Place => ({
  code,
  name,
  in_text,
});
export const BAY = place("BV", "The Bay", "the Bay");
export const ICE = place("AQ", "Farshore");

export type CompanyFixture = {
  id: string;
  kind: string;
  name: string | null;
  based_in: Place | null;
  owner_in: Place | null;
  handles_in: {
    places: Place[];
    mostly: boolean;
    note: string | null;
  } | null;
  trains: string | null;
  trains_note: string | null;
  read: string | null;
};
export function company(
  id: string,
  extra: Partial<CompanyFixture> = {},
): CompanyFixture {
  return {
    id: `company:${id}`,
    kind: "company",
    name: id,
    based_in: null,
    owner_in: null,
    handles_in: null,
    trains: null,
    trains_note: null,
    read: null,
    ...extra,
  };
}

export const RELAY = company("Relayco", {
  based_in: BAY,
  trains: "no",
  read: "2026-02-03",
});
export const STEADY = company("Steady Works", {
  based_in: ICE,
  read: "2026-01-02",
});
export const NEWCOMER = company("Newcomer", { based_in: BAY });
export const ONWARD = company("onward", {
  id: "unknown:onward",
  kind: "unknown_onward",
  name: null,
});

type Cost =
  | { billed_by: string }
  | {
      step: string;
      times: string;
      costly: boolean;
      prices_of: string | null;
    };
export type ModelCompanies = {
  /** One for each key: who gets the text first, then who gets it from there. */
  ways: CompanyFixture[][];
  passes_on?: boolean;
  adds?: CompanyFixture[];
  drops?: CompanyFixture[];
  /** Who built it, where it is one of those in *ways*. */
  maker?: CompanyFixture;
  maker_left_out?: boolean;
  cost?: Cost | null;
};

/** The administrator's answer, with refs of its own as the server gives them. */
export function whereAnswer(
  models: Record<string, ModelCompanies>,
  extra: Partial<{
    state: string | null;
    included: string | null;
    budget: boolean;
    model_providers: Record<string, CompanyFixture & { passes_on: boolean }>;
  }> = {},
) {
  const met: CompanyFixture[] = [];
  const ref = (one: CompanyFixture) => {
    if (!met.includes(one)) met.push(one);
    return String(met.indexOf(one) + 1);
  };
  const told = Object.entries(models).map(([name, model]) => ({
    name,
    display_name: name,
    on: true,
    starts_off: false,
    ways: model.ways.map(([first, ...onward]) => ({
      key: null,
      first: ref(first!),
      runs: (onward.length ? onward : [first!]).map(ref),
      passes_on: model.passes_on ?? false,
    })),
    adds: (model.adds ?? []).map(ref),
    drops: (model.drops ?? []).map(ref),
    maker: model.maker ? ref(model.maker) : null,
    maker_left_out: model.maker_left_out ?? false,
    cost: model.cost ?? null,
  }));
  return {
    handling: { state: extra.state ?? "countries", places: [] },
    companies: met.map((one, index) => ({ ref: String(index + 1), ...one })),
    models: told,
    model_providers: extra.model_providers ?? {},
    web_search: [],
    included: extra.included ?? null,
    budget: extra.budget ?? false,
  };
}
