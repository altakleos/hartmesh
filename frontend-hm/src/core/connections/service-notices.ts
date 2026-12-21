import type { Localized } from "./types";

/**
 * A note the Gateway attached to a tool message's artifact (`service_notice`):
 * items a company's service held back (`left_out`), or a refusal by the
 * vendor's administrator (`blocked`). The pack supplies the sentences in both
 * languages, already filled; `admin` is the closing sentence for an
 * administrator.
 */
export interface ServiceNotice {
  kind: "left_out" | "blocked";
  service_id: string;
  vendor: string;
  lines: Localized[];
  admin: Localized | null;
}

function object(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function localized(value: unknown): Localized | null {
  const text = object(value);
  return typeof text?.en === "string" && typeof text.zh === "string"
    ? { en: text.en, zh: text.zh }
    : null;
}

export function readServiceNotice(message: unknown): ServiceNotice | null {
  const value = object(object(object(message)?.artifact)?.service_notice);
  if (
    (value?.kind !== "left_out" && value?.kind !== "blocked") ||
    typeof value.service_id !== "string" ||
    typeof value.vendor !== "string" ||
    !Array.isArray(value.lines)
  )
    return null;
  const lines = value.lines.map(localized);
  if (lines.some((line) => line === null)) return null;
  const admin = value.admin == null ? null : localized(value.admin);
  if (value.admin != null && admin === null) return null;
  return {
    kind: value.kind,
    service_id: value.service_id,
    vendor: value.vendor,
    lines: lines as Localized[],
    admin,
  };
}

/** One block card per service in a group of tool messages, the latest kept. */
export function blockNotices(messages: readonly unknown[]) {
  const seen = new Map<string, ServiceNotice>();
  for (const message of messages) {
    if (object(message)?.type !== "tool") continue;
    const notice = readServiceNotice(message);
    if (notice?.kind === "blocked") {
      seen.delete(notice.service_id);
      seen.set(notice.service_id, notice);
    }
  }
  return [...seen.values()];
}

/**
 * The left-out notices of the turn `answerId` ends, in the order the calls
 * returned. Only the turn's last assistant message carries them, so a turn
 * shows its lines once, under the answer.
 */
export function leftOutNotices(
  messages: readonly unknown[],
  answerId: string | undefined,
) {
  if (!answerId) return [];
  const index = messages.findIndex((m) => object(m)?.id === answerId);
  if (index < 0) return [];
  for (let next = index + 1; next < messages.length; next++) {
    const type = object(messages[next])?.type;
    if (type === "human") break;
    if (type === "ai") return [];
  }
  const notices: ServiceNotice[] = [];
  for (let prev = index - 1; prev >= 0; prev--) {
    const message = messages[prev];
    if (object(message)?.type === "human") break;
    if (object(message)?.type !== "tool") continue;
    const notice = readServiceNotice(message);
    if (notice?.kind === "left_out") notices.unshift(notice);
  }
  return notices;
}

/**
 * The sentence a notice ends with. An administrator reads the pack's own
 * sentence (none where the pack has none); anyone else is told to ask one.
 * `admin` is `null` while the viewer's role is not known yet.
 */
export function lastSentence(
  notice: ServiceNotice,
  admin: boolean | null,
  language: keyof Localized,
  askAdmin: string,
) {
  if (admin === null) return null;
  if (!admin) return askAdmin;
  return notice.admin ? notice.admin[language] : null;
}
