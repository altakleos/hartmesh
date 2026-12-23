import { z } from "zod";

import { AUTH_REQUEST_TIMEOUT_MS } from "./constants";

// Hashing a password takes the server a while, and others may be before it.
const CHOOSE_TIMEOUT_MS = 30_000;

declare global {
  interface Window {
    /** Between the head's script and the page: a key nobody has taken yet. */
    passwordLink?: { key?: string; entry?: unknown };
  }
}

// Compiled on the server and run in the head, before anything can make a
// request or copy the address: only the page itself ever holds the key.
function start() {
  if (location.pathname !== "/start") return;
  const link: NonNullable<Window["passwordLink"]> = (window.passwordLink = {});
  // The framework wraps this function later, and would take the address along.
  const replace = history.replaceState.bind(history);
  function take() {
    const key = location.hash.slice(1);
    if (!key || key === "auth-content") return;
    link.key = key;
    replace(link.entry ?? null, "", "/start");
  }
  take();
  // Another link pressed in the same tab loads nothing.
  addEventListener("hashchange", take);
}

export function passwordLinkScript() {
  return `(${start.toString()})();`;
}

let held: string | null = null;

/** The key of the link that was opened last. */
export function currentKey(): string | null {
  const link = window.passwordLink;
  if (link?.key) held = link.key;
  if (link) {
    delete link.key;
    // Going back over a second link then stays on this page.
    link.entry = window.history.state;
  }
  return held;
}

export function forgetKey() {
  held = null;
}

const lookSchema = z.object({
  kind: z.enum(["first", "new"]),
  address: z.string().min(1),
  signed_in: z
    .object({ name: z.string().nullable(), address: z.string() })
    .nullable(),
});
const refusalSchema = z.object({ detail: z.object({ code: z.string() }) });

export type Look =
  | { at: "choose"; kind: "first" | "new"; address: string }
  | { at: "somebodyElse"; address: string; signedIn: string }
  | { at: "dead" | "noKey" | "missing" | "unreachable" | "tooMany" };

export type Problem = "tooShort" | "tooCommon" | "notSaved" | "tooMany";
/** What was typed, while nobody knows whether it was saved. */
export type Sent = { address: string; password: string; refused?: boolean };
export type Outcome =
  | { signedIn: true }
  | { problem: Problem; look?: Look }
  | { look: Look; unsettled?: Sent };

type Answer = { status: number; code?: string; data?: unknown };

/** Undefined when no answer came. The reason is dropped: nobody may print it. */
async function post(
  path: string,
  body: object | URLSearchParams | undefined,
  timeout = AUTH_REQUEST_TIMEOUT_MS,
): Promise<Answer | undefined> {
  try {
    const form = body instanceof URLSearchParams;
    const response = await fetch(`/api/v1/auth/${path}`, {
      method: "POST",
      headers:
        body && !form ? { "Content-Type": "application/json" } : undefined,
      body: form ? body : body && JSON.stringify(body),
      cache: "no-store",
      credentials: "include",
      signal: AbortSignal.timeout(timeout),
    });
    const data: unknown = await response.json().catch(() => undefined);
    const refusal = refusalSchema.safeParse(data);
    return {
      status: response.status,
      code: refusal.data?.detail.code,
      data,
    };
  } catch {
    return undefined;
  }
}

/** Whose link it is. Without a key only whether there are links at all. */
export async function look(key: string | null): Promise<Look> {
  const answer = await post("links/check", key === null ? {} : { key });
  if (answer?.status === 404) return { at: "missing" };
  if (key === null) return { at: "noKey" };
  const found =
    answer?.status === 200 ? lookSchema.safeParse(answer.data).data : undefined;
  if (found) {
    const { kind, address, signed_in: other } = found;
    return other
      ? { at: "somebodyElse", address, signedIn: other.name ?? other.address }
      : { at: "choose", kind, address };
  }
  if (answer?.status === 429) return { at: "tooMany" };
  return { at: opensNothing(answer) ? "dead" : "unreachable" };
}

const opensNothing = (answer?: Answer) =>
  answer?.code === "link_dead" ||
  answer?.code === "not_understood" ||
  answer?.code === "sign_on_required";

export async function choose(
  key: string,
  { address, password }: Sent,
  rememberMe: boolean,
): Promise<Outcome> {
  const answer = await post(
    "links/choose",
    { key, password, remember_me: rememberMe },
    CHOOSE_TIMEOUT_MS,
  );
  if (answer?.status === 200) return { signedIn: true };
  switch (answer?.code) {
    case "password_too_short":
      return { problem: "tooShort" };
    case "password_too_common":
      return { problem: "tooCommon" };
    case "not_understood":
      return { problem: "notSaved" };
    case "link_dead":
    case "sign_on_required":
      return { look: { at: "dead" } };
    case "signed_in_as_other":
      return { look: await look(key) };
  }
  if (answer?.status === 404) return { look: { at: "missing" } };
  if (answer?.status === 429) return { problem: "tooMany" };
  const sent = { address, password };
  // A server that says it is busy has most likely saved nothing.
  if (answer?.code === "busy") return settle(key, sent, rememberMe);
  return signIn(sent, rememberMe, () => settle(key, sent, rememberMe));
}

async function signIn(
  sent: Sent,
  rememberMe: boolean,
  otherwise: () => Promise<Outcome>,
): Promise<Outcome> {
  const answer = await post(
    "login/local",
    new URLSearchParams({
      username: sent.address,
      password: sent.password,
      remember_me: String(rememberMe),
    }),
    CHOOSE_TIMEOUT_MS,
  );
  if (answer?.status === 200) return { signedIn: true };
  if (answer?.status === 429)
    return { look: { at: "tooMany" }, unsettled: sent };
  if (!answer || answer.status >= 500)
    return { look: { at: "unreachable" }, unsettled: sent };
  sent.refused = true;
  return otherwise();
}

/**
 * Find out whether a password was saved whose answer never came. A link that
 * still works says no; one that is used up is worth a try with the password,
 * unless that try was made before.
 */
export async function settle(
  key: string,
  sent: Sent,
  rememberMe: boolean,
): Promise<Outcome> {
  const now = await look(key);
  if (now.at === "choose") return { problem: "notSaved", look: now };
  if (now.at === "unreachable" || now.at === "tooMany")
    return { look: now, unsettled: sent };
  if (now.at !== "dead" || sent.refused) return { look: now };
  return signIn(sent, rememberMe, () => Promise.resolve({ look: now }));
}

export async function signOut(): Promise<boolean> {
  return (await post("logout", undefined))?.status === 200;
}
