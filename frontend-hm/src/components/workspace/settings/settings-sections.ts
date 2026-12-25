export type SettingsSectionId =
  | "account"
  | "appearance"
  | "channels"
  | "memory"
  | "connections"
  | "subagents"
  | "skills"
  | "notification"
  | "customAgents"
  | "who"
  | "about"
  | "people"
  | "aiModels";

const SECTION_IDS = new Set<string>([
  "account",
  "appearance",
  "channels",
  "memory",
  "connections",
  "subagents",
  "skills",
  "notification",
  "customAgents",
  "who",
  "about",
  "people",
  "aiModels",
]);

export function isSettingsSection(
  value: string | null,
): value is SettingsSectionId {
  return value !== null && SECTION_IDS.has(value);
}

type AdditionalSection = Extract<
  SettingsSectionId,
  "people" | "aiModels" | "skills" | "subagents" | "customAgents"
>;

/**
 * The sections a person is offered beside their own.
 *
 * Offering them is presentation, not authorization: `system_role` is what
 * limits a person. The technical ones wait for the server's answer, so they
 * come last, where their arrival moves no other row.
 */
export function offeredSections({
  administrator,
  technicalScreens,
  privateSkills,
  customAgents,
}: {
  administrator: boolean;
  technicalScreens: boolean;
  privateSkills: boolean;
  /** Whether there are custom agents to open. */
  customAgents: boolean;
}): { more: AdditionalSection[]; administration: AdditionalSection[] } {
  if (!administrator)
    return { more: privateSkills ? ["skills"] : [], administration: [] };
  const administration: AdditionalSection[] = ["people", "aiModels", "skills"];
  if (technicalScreens) {
    administration.push("subagents");
    if (customAgents) administration.push("customAgents");
  }
  return { more: [], administration };
}
