import {
  type Account,
  type AccountRefusal,
  AccountRefused,
  DAY,
  readAccounts,
  request,
  wait,
} from "./accounts";

/**
 * A link that was just made. Its key opens the account to whoever has it, so
 * it is handed from one component to the next, and never to the query cache,
 * an address, the history, the storage, a log or an error.
 */
export interface MadeLink {
  /** Whether it is for somebody new or in place of a password. */
  kind: "first" | "new";
  person: Pick<Account, "id" | "name" | "email">;
  key: string;
  /** A plain day, as 2026-01-31. */
  lastDay: string;
  /** One made before has stopped working. */
  another: boolean;
}

export type LinkOutcome =
  | { kind: "made"; link: MadeLink }
  | { kind: "refused"; code: AccountRefusal }
  /** No answer came, and the address has an account. */
  | { kind: "here" }
  /** The link was made, and its answer lost. */
  | { kind: "unseen" }
  /** The list says that nothing was done. */
  | { kind: "unsaved" }
  /** The list gave no answer either. */
  | { kind: "unread" };

const today = () => {
  const now = new Date();
  const two = (part: number) => `${part}`.padStart(2, "0");
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
};

/** Sends once. Without an answer, `look` finds out what became of it. */
async function send(
  path: string,
  body: Record<string, unknown>,
  linkOf: (
    answer: Record<string, unknown>,
  ) => Omit<MadeLink, "key" | "lastDay">,
  look: (signal: AbortSignal) => Promise<LinkOutcome | null>,
): Promise<LinkOutcome> {
  try {
    const answer = (await request(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...body, today: today() }),
    })) as Record<string, unknown> | null;
    const { key, last_day: lastDay } = answer ?? {};
    if (
      answer &&
      typeof key === "string" &&
      key &&
      typeof lastDay === "string" &&
      DAY.test(lastDay)
    )
      return { kind: "made", link: { ...linkOf(answer), key, lastDay } };
  } catch (error) {
    if (error instanceof AccountRefused)
      return { kind: "refused", code: error.code };
  }
  let read = false;
  const limit = AbortSignal.timeout(8_000);
  // A slow request can arrive after the first look.
  for (const pause of [0, 2_000, 3_000]) {
    await wait(pause);
    if (limit.aborted) break;
    try {
      const found = await look(limit);
      if (found) return found;
      read = true;
    } catch {
      read = false;
    }
  }
  return { kind: read ? "unsaved" : "unread" };
}

const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

/** Somebody new, with a link to choose the first password. */
export function addPerson(address: string, name: string) {
  const email = address.trim();
  const called = name.trim() || null;
  return send(
    "/api/v1/auth/users",
    { email, name: called },
    ({ id, address: stored }) => ({
      kind: "first",
      person: {
        id: String(id),
        name: called,
        email: typeof stored === "string" ? stored : email,
      },
      another: false,
    }),
    async (signal) => {
      const { people } = await readAccounts(undefined, signal);
      return people.some((row) => same(row.email, email))
        ? { kind: "here" }
        : null;
    },
  );
}

/** A link in place of the password, which stops working. */
export function makeLink(
  { id, name, email }: MadeLink["person"],
  actId: string,
  ownPassword?: string,
) {
  return send(
    `/api/v1/people/${encodeURIComponent(id)}/new-link`,
    { act_id: actId, ...(ownPassword && { own_password: ownPassword }) },
    ({ instead_of_another: another }) => ({
      kind: "new",
      person: { id, name, email },
      another: another === true,
    }),
    async (signal) =>
      (await readAccounts(actId, signal)).act?.done ? { kind: "unseen" } : null,
  );
}
