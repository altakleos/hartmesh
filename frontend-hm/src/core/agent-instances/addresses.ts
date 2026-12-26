type Values = Record<string, string | string[] | undefined>;

function first(value: string | string[] | undefined) {
  return Array.isArray(value) ? value[0] : value;
}

/** Where a bookmark of one of the two former list pages leads. */
export function synthsAddress(search: Values): string {
  const query = new URLSearchParams();
  for (const key of ["deleted", "clearing"]) {
    const value = first(search[key]);
    if (value) query.set(key, value);
  }
  const suffix = query.toString();
  return suffix ? `/workspace/synths?${suffix}` : "/workspace/synths";
}

export type SynthTab = "conversations" | "files" | "work" | "settings";
export const SYNTH_TABS: readonly SynthTab[] = [
  "conversations",
  "files",
  "work",
  "settings",
];
export type SettingsSection =
  | "brief"
  | "people"
  | "connections"
  | "my-connections"
  | "memory"
  | "telegram";
const SECTIONS: readonly string[] = [
  "brief",
  "people",
  "connections",
  "my-connections",
  "memory",
  "telegram",
];
export type FilePlace = "library" | "conversations" | "before-upgrade";
export type AssignmentView = "new" | "edit" | "history" | "close";

export function readAssignmentView(search: {
  get(name: string): string | null;
}): AssignmentView | null {
  const view = search.get("assignment");
  if (view === "new") return view;
  return search.get("work") &&
    (view === "edit" || view === "history" || view === "close")
    ? view
    : null;
}

export interface SynthAddress {
  tab: SynthTab;
  section: SettingsSection | null;
  place: FilePlace;
  folder: string | undefined;
  added: boolean;
}

/** Reads a synth's page address, in its present and its former form. */
export function readSynthAddress(search: {
  get(name: string): string | null;
}): SynthAddress {
  const requested = search.get("work") ? "work" : search.get("tab");
  const section =
    requested === "access"
      ? "people"
      : requested === "memory"
        ? "memory"
        : search.get("section");
  const tab =
    requested === "access" || requested === "memory"
      ? "settings"
      : (SYNTH_TABS.find((value) => value === requested) ?? "conversations");
  const place = search.get("place");
  return {
    tab,
    section:
      tab === "settings" && section && SECTIONS.includes(section)
        ? (section as SettingsSection)
        : null,
    place:
      place === "conversations" || place === "before-upgrade"
        ? place
        : "library",
    folder: search.get("folder") ?? undefined,
    added: search.get("added") === "1",
  };
}

export function synthURL(
  id: string,
  options: {
    tab?: SynthTab;
    section?: SettingsSection;
    place?: FilePlace;
    folder?: string;
    work?: string;
    assignment?: AssignmentView;
    /** What the form for a new task starts with. */
    when?: "repeats";
  } = {},
): string {
  const query = new URLSearchParams({ instance: id });
  for (const [key, value] of Object.entries(options))
    if (value) query.set(key, value);
  return `/workspace/instances?${query}`;
}

/** The page that makes a shared copy of a private synth. */
export function synthCopyURL(id: string): string {
  return `/workspace/synths/copy?${new URLSearchParams({ instance: id })}`;
}
