import type { Translations } from "@/core/i18n/locales/types";

import { creationRefusal } from "./refusals";
import { isOwner, type SynthDetail } from "./synths";

const NAME_LIMIT = 128;

/** The copy's name, with the end of a long one cut so that what is added to it still fits. */
export function suggestedName(
  name: string,
  named: (name: string) => string,
): string {
  const added = Array.from(named("")).length;
  return named(
    Array.from(name)
      .slice(0, NAME_LIMIT - added)
      .join("")
      .trimEnd(),
  );
}

/** One's own private synth, as long as it is finished and not deleted. */
export function mayCopy(
  synth: Pick<SynthDetail, "access" | "sharing" | "status">,
): boolean {
  return (
    isOwner(synth) &&
    synth.sharing === "private" &&
    (synth.status === "active" || synth.status === "suspended")
  );
}

/** Why this person can create no further synth now, or null while there is a place. */
export function noPlaceFor(
  t: Translations,
  synths: { allowed: number; inUse: number; perUser: number; mine: number },
  { noRoom, provider }: { noRoom: boolean; provider: string | null },
): string[] | null {
  const { allowed, inUse, perUser, mine } = synths;
  if (mine > perUser) return [t.synths.list.overAllowance(mine, perUser)];
  if (mine === perUser)
    return creationRefusal(
      t,
      "synth-owner-limit",
      { mine, per_user: perUser },
      provider,
    );
  if (inUse >= allowed)
    return creationRefusal(
      t,
      "synth-limit",
      { allowed, in_use: inUse, mine, administrator: provider !== null },
      provider,
    );
  if (!noRoom) return null;
  return provider
    ? creationRefusal(t, "synth-none-free", {}, provider)
    : [t.synths.list.noStorageMember];
}
