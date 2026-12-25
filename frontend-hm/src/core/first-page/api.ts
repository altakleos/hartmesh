import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

import type { FirstPage } from "./rows";

function address(path = "") {
  return `${getBackendBaseURL()}/api/first-page${path}`;
}

export async function fetchFirstPage(
  account: string,
  day: string,
  signal?: AbortSignal,
): Promise<FirstPage> {
  const response = await fetch(address(`?day=${day}`), {
    headers: { "X-Expected-User-Id": account },
    signal,
  });
  if (!response.ok) throw new Error("The new chat's rows are unavailable");
  const { rows, synths, company } =
    (await response.json()) as Partial<FirstPage>;
  return {
    rows: Array.isArray(rows) ? rows : [],
    synths: Array.isArray(synths) ? synths : [],
    company: company ?? null,
  };
}

export async function reportSeen(
  account: string,
  day: string,
  keys: string[],
): Promise<void> {
  const response = await fetch(address("/seen"), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Expected-User-Id": account,
    },
    body: JSON.stringify({ day, keys }),
  });
  if (!response.ok) throw new Error(`Not taken: ${response.status}`);
}

/** What the page for setting up needs beside the released pages' own answers. */
export interface CompanyPage {
  away: boolean;
  people: number | null;
}

export async function fetchCompanyPage(
  account: string,
  signal?: AbortSignal,
): Promise<CompanyPage> {
  const response = await fetch(address("/company"), {
    headers: { "X-Expected-User-Id": account },
    signal,
  });
  if (!response.ok) throw new Error("The page for setting up is unavailable");
  return (await response.json()) as CompanyPage;
}

export async function putCompanyPageAway(
  account: string,
  away: boolean,
): Promise<void> {
  const response = await fetch(address("/company/away"), {
    method: away ? "PUT" : "DELETE",
    headers: { "X-Expected-User-Id": account },
  });
  if (!response.ok) throw new Error(`Not taken: ${response.status}`);
}
