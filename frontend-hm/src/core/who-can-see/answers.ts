import { z } from "zod";

import type { MessageGroup } from "@/core/messages/utils";

export const WHO_CAN_SEE_TOOL = "who_can_see_what";

const artifact = z.object({
  who_can_see: z.object({ part: z.enum(["people", "models"]) }),
});

export type AskedAbout = "people" | "models";

/** For each reply that answers from the page, what was asked about: once, at the end of the reply. */
export function askedAboutByGroupIndex(
  groups: readonly MessageGroup[],
): Map<number, AskedAbout> {
  const found = new Map<number, AskedAbout>();
  let asked: AskedAbout | undefined;
  let last = -1;
  const endTurn = () => {
    if (asked) found.set(last, asked);
    asked = undefined;
  };
  groups.forEach((group, index) => {
    if (group.type === "human") return endTurn();
    last = index;
    for (const message of group.messages) {
      if (message.type !== "tool" || message.name !== WHO_CAN_SEE_TOOL)
        continue;
      const read = artifact.safeParse(message.artifact);
      if (read.success) asked = read.data.who_can_see.part;
    }
  });
  endTurn();
  return found;
}
