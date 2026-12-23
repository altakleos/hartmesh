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
// Whether a password was tried at the sign-in for this key without success.
let tried = false;

/** The key of the link that was opened last. */
export function currentKey(): string | null {
  const link = window.passwordLink;
  if (link?.key && link.key !== held) {
    held = link.key;
    tried = false;
  }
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
export type Sent = { address: string; password: string };
export type Outcome =
  | { signedIn: true }
  | { problem: Problem; look?: Look }
  | { look: Look; unsettled?: Sent };

type Answer = { status: number; code?: string; data?: unknown };

/**
 * Undefined when no answer came. The reason is dropped: nobody may print it.
 * Throws once ``signal`` is aborted, so that nothing more is sent either.
 */
async function send(
  path: string,
  init: RequestInit,
  signal: AbortSignal,
  timeout = AUTH_REQUEST_TIMEOUT_MS,
): Promise<Answer | undefined> {
  let answer: Answer | undefined;
  try {
    const response = await fetch(`/api/v1/auth/${path}`, {
      ...init,
      cache: "no-store",
      credentials: "include",
      signal: AbortSignal.any([signal, AbortSignal.timeout(timeout)]),
    });
    const data: unknown = await response.json().catch(() => undefined);
    const refusal = refusalSchema.safeParse(data);
    answer = { status: response.status, code: refusal.data?.detail.code, data };
  } catch {
    // Answered below.
  }
  signal.throwIfAborted();
  return answer;
}

const json = (body: object): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

/** Whose link it is. Without a key only whether there are links at all. */
export async function look(
  key: string | null,
  signal: AbortSignal,
): Promise<Look> {
  const answer = await send(
    "links/check",
    json(key === null ? {} : { key }),
    signal,
  );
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
  sent: Sent,
  rememberMe: boolean,
  signal: AbortSignal,
): Promise<Outcome> {
  const answer = await send(
    "links/choose",
    json({ key, password: sent.password, remember_me: rememberMe }),
    signal,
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
      return { look: await look(key, signal) };
  }
  if (answer?.status === 404) return { look: { at: "missing" } };
  if (answer?.status === 429) return { problem: "tooMany" };
  const ask = () => settle(key, sent, rememberMe, signal);
  // A server that says it is busy has most likely saved nothing.
  if (answer?.code === "busy" || tried) return ask();
  return signIn(sent, rememberMe, signal, ask);
}

/** One try for each link: a wrong one brings the account closer to its lock. */
async function signIn(
  sent: Sent,
  rememberMe: boolean,
  signal: AbortSignal,
  otherwise: () => Promise<Outcome>,
): Promise<Outcome> {
  tried = true;
  const answer = await send(
    "login/local",
    {
      method: "POST",
      body: new URLSearchParams({
        username: sent.address,
        password: sent.password,
        remember_me: String(rememberMe),
      }),
    },
    signal,
    CHOOSE_TIMEOUT_MS,
  );
  if (answer?.status === 200) return { signedIn: true };
  if (answer?.status === 429) {
    // Turned away before anybody looked at the password.
    tried = false;
    return { look: { at: "tooMany" }, unsettled: sent };
  }
  if (!answer || answer.status >= 500)
    return { look: { at: "unreachable" }, unsettled: sent };
  return otherwise();
}

/**
 * Find out whether a password was saved whose answer never came. A link that
 * still works says no; one that is used up is worth the one try.
 */
export async function settle(
  key: string,
  sent: Sent,
  rememberMe: boolean,
  signal: AbortSignal,
): Promise<Outcome> {
  const now = await look(key, signal);
  if (now.at === "choose") return { problem: "notSaved", look: now };
  if (now.at === "unreachable" || now.at === "tooMany")
    return { look: now, unsettled: sent };
  if (now.at !== "dead" || tried) return { look: now };
  return signIn(sent, rememberMe, signal, () => Promise.resolve({ look: now }));
}

export async function signOut(signal: AbortSignal): Promise<boolean> {
  return (await send("logout", { method: "POST" }, signal))?.status === 200;
}

const personSchema = z.object({
  name: z.string().nullish(),
  email: z.string(),
});

/** Null also when nobody can tell. */
export async function whoIsSignedIn(
  signal: AbortSignal,
): Promise<string | null> {
  const answer = await send("me", {}, signal);
  const person =
    answer?.status === 200
      ? personSchema.safeParse(answer.data).data
      : undefined;
  return person ? (person.name ?? person.email) : null;
}
