import type {
  SearchOffer,
  SearchRow,
  Searches,
} from "@/core/ai-models/web-search";

export const offer: SearchOffer = {
  id: "index",
  name: "Brook Index",
  picture: null,
  found: { en: "Under Billing.", zh: "在账单下。" },
  page: "https://brook.invalid/keys",
  web_fetch: true,
  verified: "2026-11-03",
};
export const own: SearchRow = {
  ...offer,
  id: "company:index",
  source: "company",
  state: "working",
  since: null,
  added_at: "2026-11-04",
  added_by: null,
  last_four: "AB12",
};
export function builtIn(): Searches {
  return {
    chosen: "builtin",
    version: 1,
    by: null,
    at: null,
    provider_keeps_keys: false,
    problem: null,
    after_removal: "builtin",
    rows: [
      {
        id: "builtin",
        source: "builtin",
        name: "Native",
        picture: null,
        state: "working",
        since: null,
      },
    ],
    offers: [],
  };
}
/** What the Gateway answers once the company's key is saved, and so chosen. */
export function chosenOwn(version = 2): Searches {
  const data = builtIn();
  return {
    ...data,
    version,
    chosen: own.id,
    rows: [...data.rows, own],
  };
}
