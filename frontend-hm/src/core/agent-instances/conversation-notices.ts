import type { Message } from "@langchain/langgraph-sdk";

import type { Participant } from "./synths";

/** A line about the conversation. It is no message, and the synth never sees it. */
export interface ConversationNotice {
  key: string;
  time: number;
  adder: string;
  person: string;
}

/** One line for each person somebody added; adding them again replaces it. */
export function additionsOf(
  people: readonly Participant[],
): ConversationNotice[] {
  return people
    .flatMap((person) => {
      const time = Date.parse(person.added_at);
      return person.added_by && Number.isFinite(time)
        ? [
            {
              key: person.user_id,
              time,
              adder: person.added_by,
              person: person.user_id,
            },
          ]
        : [];
    })
    .sort((a, b) => a.time - b.time);
}

/**
 * Where each line stands among the groups of messages, by time: before the
 * first group recorded after it, or at the end. A line from before the loaded
 * part of the history stays away until that part is loaded.
 */
export function placeNotices(
  groups: readonly { messages: readonly Message[] }[],
  times: ReadonlyMap<string, number>,
  notices: readonly ConversationNotice[],
  hasMoreHistory: boolean,
): { before: Map<number, ConversationNotice[]>; after: ConversationNotice[] } {
  const before = new Map<number, ConversationNotice[]>();
  const after: ConversationNotice[] = [];
  const recorded = groups.flatMap((group, index) => {
    const time = group.messages
      .map((message) => (message.id ? times.get(message.id) : undefined))
      .find((value) => value !== undefined);
    return time === undefined ? [] : [{ index, time }];
  });
  for (const notice of notices) {
    const next = recorded.find((group) => group.time > notice.time);
    if (!next) after.push(notice);
    else if (next !== recorded[0] || !hasMoreHistory)
      before.set(next.index, [...(before.get(next.index) ?? []), notice]);
  }
  return { before, after };
}
