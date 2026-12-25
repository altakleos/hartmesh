import {
  getSettingsDialogSnapshot,
  openPageOver,
  openSectionOver,
} from "./settings-dialog-store";

/** The part of "Who can see what" somebody was led to. Not in the address: a reload starts at the top. */
let wanted: string | null = null;

/** *part*: the `id` the server gives it; without one the page opens at its top. */
export function openWhoCanSee(opener: HTMLElement, part?: string) {
  wanted = part ?? null;
  if (getSettingsDialogSnapshot().open) openSectionOver("who");
  else openPageOver("who", undefined, opener);
}

export function takeWantedPart(): string | null {
  const part = wanted;
  wanted = null;
  return part;
}
