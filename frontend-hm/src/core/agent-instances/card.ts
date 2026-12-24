/** What a synth's owner saves on the card of its first conversation. */

import { instanceBaseURL, request, write } from "./api";

const address = (id: string, part: string) =>
  `${instanceBaseURL(id)}/job/${part}`;

export const keepFirstConversation = (id: string, threadId: string) =>
  write<{ conversation: string }>(address(id, "conversation"), "PUT", {
    thread_id: threadId,
  });
export const noteGivenFile = (id: string, number: number, name: string) =>
  write<void>(address(id, `files/${number}`), "PUT", { name });
export const forgetGivenFile = (id: string, number: number) =>
  request<void>(address(id, `files/${number}`), { method: "DELETE" });
export const hideCard = (id: string) =>
  request<void>(address(id, "hidden"), { method: "PUT" });
