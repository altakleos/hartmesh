import { useAuth } from "@/core/auth/AuthProvider";
import {
  useChannelProviders,
  useFollowDirectory,
  useStartingApps,
} from "@/core/channels/hooks";
import { needsAdministrator } from "@/core/channels/provider-state";
import {
  type FeaturesResponse,
  selectAIModelsAttention,
} from "@/core/features/api";
import {
  useAgentInstances,
  useFeatures,
  useTelegram,
} from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { useTelegramBots, useTelegramClock } from "@/core/telegram-bots/hooks";
import { useTelegramInstanceDetails } from "@/core/telegram-bots/instance-hooks";
import {
  needsAttention,
  rowOf,
  synthExecution,
} from "@/core/telegram-bots/rows";

/** How often a standing fault is read again, so that its mark goes by itself. */
const AGAIN_MS = 15_000;
/** Without a pack each read of the apps also tries to start a stopped one. */
const UNMANAGED_MS = 60_000;
/** Takes counts from these rows; their sentences go unused. */
const NOBODY = { admin: false, provider: "" };

const NO_NAMES: string[] = [];
const servicesOf = (features?: FeaturesResponse) =>
  features?.connection_sign_in?.attention_services ?? NO_NAMES;

/** The person's own bots that wait for them. One that cannot be judged does not. */
function useBotsToCheck(enabled: boolean): number {
  const feature = useTelegram(enabled);
  const agents = useAgentInstances(enabled);
  // Every reason why Telegram does not run is the provider's to repair.
  const ready =
    enabled && feature.known && feature.enabled && feature.bots === "ready";
  const list = useTelegramBots({ enabled: ready });
  const now = useTelegramClock();
  const bots = ready ? (list.data?.bots ?? []) : [];
  const synths = bots.flatMap((bot) =>
    bot.agent_kind === "instance" && bot.agent_ref !== null
      ? [bot.agent_ref]
      : [],
  );
  const details = useTelegramInstanceDetails(synths.map((id) => ({ id })));
  const count = bots.filter((bot) => {
    const at = synths.indexOf(bot.agent_ref ?? "");
    const synth = bot.agent_kind === "instance" ? details[at] : undefined;
    // Only the synth tells a pause from lost access.
    if (
      bot.health === "agent_unavailable" &&
      (synth?.isLoading || synth?.isError)
    )
      return false;
    const instance = synth?.data;
    const execution = synthExecution(agents, instance?.execution);
    const input = { name: "", bot, feature, reader: NOBODY, now };
    return needsAttention(rowOf({ ...input, instance, execution }).row);
  }).length;
  // Beside the first read, so that it goes on after an answer that failed.
  useTelegramBots({
    enabled: ready,
    refetchInterval: count > 0 && AGAIN_MS,
  });
  return list.isError ? 0 : count;
}

/** Administrators see chat apps that should be running but have stopped. */
function useStoppedApps(
  enabled: boolean,
  shown: boolean,
  administrator: boolean,
): string[] {
  const { providers, error, dataUpdatedAt } = useChannelProviders(enabled);
  const { isStarting } = useStartingApps();
  const stopped = administrator
    ? providers.filter(
        (p) =>
          p.provider !== "telegram" &&
          // The provider's app stays in use when it is not offered any more.
          (p.enabled || !!p.shared_app) &&
          needsAdministrator(p) &&
          p.running === false &&
          // The server still offers an app whose state it could not read.
          p.connectable === false,
      )
    : [];
  const failedAt = useFollowDirectory(
    shown && stopped.length > 0,
    stopped.some((p) => p.switched_on === undefined) ? UNMANAGED_MS : AGAIN_MS,
  );
  if (error || failedAt > dataUpdatedAt) return [];
  return stopped
    .filter((p) => !isStarting(p.provider))
    .map((p) => p.display_name);
}

/**
 * What needs this person, for the red dot at the account name, its window and
 * the rows of Settings. Nobody is told of what they cannot repair, and a read
 * that failed says nothing. Only where the answer is shown are the bots read
 * and a fault read again; `enabled` is false where nothing may be read at all.
 */
export function useAttention({ enabled = true, shown = true } = {}) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const administrator = user?.system_role === "admin";
  const modelsIn = (features?: FeaturesResponse) =>
    administrator && !!features && selectAIModelsAttention(features);
  const features = useFeatures(
    (answer) => ({ services: servicesOf(answer), models: modelsIn(answer) }),
    {
      enabled,
      refetchInterval: ({ state: { data } }) =>
        shown && (servicesOf(data).length > 0 || modelsIn(data)) && AGAIN_MS,
    },
  );
  const bots = useBotsToCheck(shown);
  const channels = [
    ...(bots ? ["Telegram"] : []),
    ...useStoppedApps(enabled, shown, administrator),
  ];
  const faults = features.isError ? undefined : features.data;
  const services = faults?.services ?? NO_NAMES;
  // Slack, for example, can stand in both lists; then the section is added.
  const apart = (list: string[], other: string[], section: string) =>
    list.map((name) =>
      other.includes(name) ? t.workspace.inSection(name, section) : name,
    );
  const names = [
    ...apart(channels, services, t.settings.sections.channels),
    ...apart(services, channels, t.connections.section),
    ...(faults?.models ? [t.aiModels.section] : []),
  ];
  const say = (list: string[]) =>
    list.length
      ? t.workspace.toCheck(new Intl.ListFormat(locale).format(list))
      : undefined;
  return {
    count: names.length,
    names: say(names),
    channels: say(channels),
    connections: say(services),
    bots,
  };
}
