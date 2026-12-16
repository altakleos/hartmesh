import { getBackendBaseURL } from "@/core/config";

import type { AppearanceRecord } from "./paint";

export type Label = { en: string; zh: string };
export type Option = {
  id: string;
  name: Label;
  versions: ("light" | "dark")[];
};
export type Catalogue = {
  default: string | null;
  categories: { id: string; name: Label; themes: Option[] }[];
};
export function validId(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^[a-z0-9][a-z0-9-]{0,39}$/.test(value) &&
    value !== "default" &&
    value !== "fonts"
  );
}
async function request(suffix: string, signal?: AbortSignal) {
  return fetch(getBackendBaseURL() + "/api/v1/themes" + suffix, {
    credentials: "include",
    signal,
  });
}
export async function loadCatalogue(signal: AbortSignal) {
  const response = await request("", signal);
  if (!response.ok) return;
  const data = (await response.json()) as Catalogue;
  const label = (name: Label) =>
    typeof name?.en === "string" && typeof name.zh === "string";
  if (
    !Array.isArray(data?.categories) ||
    !data.categories.every(
      (c) =>
        validId(c?.id) &&
        label(c.name) &&
        Array.isArray(c.themes) &&
        c.themes.every(
          (t) =>
            validId(t?.id) &&
            label(t.name) &&
            Array.isArray(t.versions) &&
            t.versions.includes("dark"),
        ),
    )
  )
    return;
  return data;
}
export async function loadRecord(
  id: string,
  signal?: AbortSignal,
): Promise<AppearanceRecord | null> {
  if (id !== "default" && !validId(id)) throw Error("Invalid theme");
  const response = await request("/" + id, signal);
  if (response.status === 404) return null;
  if (response.ok) {
    const record: unknown = await response.json();
    if (
      window.appearance.valid(record) &&
      (id === "default" || record.id === id)
    ) {
      await window.appearance.styles();
      return record;
    }
  }
  throw Error("Theme unavailable");
}
