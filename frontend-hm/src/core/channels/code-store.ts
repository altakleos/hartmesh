export type Ticket = {
  code: string;
  group?: string;
  previous: string[];
  attempt: string;
  until: number;
};
const key = "pendingChatCodes";
export function clearChatCodes() {
  try {
    sessionStorage.removeItem(key);
  } catch {
    /* Private storage may be unavailable. */
  }
}
export function loadTickets(owner: string): Record<string, Ticket> {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) ?? "null") as {
      owner: string;
      codes: Record<string, Ticket>;
    } | null;
    if (saved?.owner === owner) {
      for (const entry of Object.values(saved.codes)) {
        if (entry.until <= Date.now()) entry.code = "";
      }
      storeTickets(owner, saved.codes);
      return saved.codes;
    }
  } catch {
    /* The current page can still hold its own code. */
  }
  return {};
}
export function storeTickets(owner: string, codes: Record<string, Ticket>) {
  try {
    if (!Object.keys(codes).length) clearChatCodes();
    else sessionStorage.setItem(key, JSON.stringify({ owner, codes }));
  } catch {
    /* Keep the live page usable. */
  }
}
