import { synthURL } from "@/core/agent-instances/addresses";

/** What a bot is connected to. The server names the same thing by `serverTargetOf`. */
export type AgentTarget =
  | { kind: "chat" }
  | { kind: "custom_agent"; name: string }
  | {
      kind: "agent";
      id: string;
      name: string;
      /** Absent while the person has no access to the synth. */
      access?: "owner" | "shared";
    };

const WEB_PAGE_KEYS = [
  "files",
  "memory",
  "conversations",
  "work",
  "agentSettings",
  "addSynth",
  "telegram",
  "scheduled",
  "account",
  "timezone",
] as const;

export type WebPageKey = (typeof WEB_PAGE_KEYS)[number];

export function isWebPageKey(value: unknown): value is WebPageKey {
  return WEB_PAGE_KEYS.some((key) => key === value);
}

/** A dot and not a colon: the sign-in return refuses an address that holds a colon. */
export function telegramTargetOf(target: AgentTarget): string {
  if (target.kind === "chat") {
    return "chat";
  }
  return target.kind === "custom_agent"
    ? `custom_agent.${target.name}`
    : `agent.${target.id}`;
}

/** The pair every request and every match of a `Bot` with a target uses. */
export function serverTargetOf(target: AgentTarget): {
  agent_kind: "lead_agent" | "custom_agent" | "instance";
  agent_ref: string;
} {
  if (target.kind === "chat") {
    return { agent_kind: "lead_agent", agent_ref: "lead_agent" };
  }
  return target.kind === "custom_agent"
    ? { agent_kind: "custom_agent", agent_ref: target.name }
    : { agent_kind: "instance", agent_ref: target.id };
}

function pageOf(key: WebPageKey, target: AgentTarget): string | null {
  const synth =
    target.kind === "agent" && target.access !== undefined ? target : null;
  switch (key) {
    case "agentSettings":
      return synth && synthURL(synth.id, { tab: "settings" });
    case "files":
      return synth && synthURL(synth.id, { tab: "files" });
    case "work":
      return synth && synthURL(synth.id, { tab: "work" });
    case "memory":
      return target.kind === "chat"
        ? "?settings=memory"
        : synth?.access === "owner"
          ? synthURL(synth.id, { tab: "settings", section: "memory" })
          : null;
    case "conversations":
      return target.kind === "agent"
        ? synthURL(target.id, { tab: "conversations" })
        : "/workspace/chats";
    case "addSynth":
      return "/workspace/synths";
    case "telegram":
      return `?settings=channels&telegram=${telegramTargetOf(target)}`;
    case "timezone":
      return "?settings=channels";
    case "scheduled":
      return "/workspace/scheduled-tasks";
    case "account":
      return "?settings=account";
  }
}

/** An address that opens the settings is added to the current path, over the conversation. */
export function webPageHref(
  key: WebPageKey,
  target: AgentTarget,
  pathname: string,
): string | null {
  const page = pageOf(key, target);
  return page?.startsWith("?") ? `${pathname}${page}` : page;
}
