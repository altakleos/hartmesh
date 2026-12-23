import { queryOptions, type QueryClient } from "@tanstack/react-query";

import { InstanceApiError, request, write } from "@/core/agent-instances/api";
import { getBackendBaseURL } from "@/core/config";
import { signInTarget } from "@/core/connections/api";

const base = () => getBackendBaseURL() + "/api/channels/slack/app";

/** An app that stands in another workspace than the accounts belong to. */
export interface SlackQuestion {
  id: string;
  workspace: string;
  expires_at: string;
}
export interface SlackReturned {
  /** What came of the last way to Slack. The server tells it once. */
  returned: { outcome: string } | null;
  /** Told until it is answered or its hour is over. */
  question: SlackQuestion | null;
}

const OUTCOMES = [
  "added",
  "other-workspace",
  "workspace-taken",
  "organisation",
  "approval",
  "declined",
  "state-expired",
  "state-invalid",
  "sign-in-unreachable",
  "sign-in-stopped",
  "way-not-offered",
  "not-administrator",
  "app-changed",
] as const;
export type SlackOutcome = (typeof OUTCOMES)[number];
/** A word that a newer server may send reads as the most general refusal. */
export const slackOutcome = (word: string | undefined): SlackOutcome =>
  OUTCOMES.find((known) => known === word) ?? "sign-in-unreachable";
/** Why the server refused; undefined where no answer of its own came. */
export const slackRefusal = (error: unknown) =>
  error instanceof InstanceApiError && error.reason
    ? slackOutcome(error.reason)
    : undefined;

export const slackReturnKey = (account: string | undefined) => [
  "slackAppReturn",
  account,
];
export const slackReturnQuery = (
  client: QueryClient,
  account: string | undefined,
) =>
  queryOptions({
    queryKey: slackReturnKey(account),
    // Never aborted: an outcome that is not read here is lost.
    queryFn: async (): Promise<SlackReturned> => {
      const now = await request<SlackReturned>(base() + "/return");
      const before = client.getQueryData<SlackReturned>(
        slackReturnKey(account),
      );
      return { ...now, returned: now.returned ?? before?.returned ?? null };
    },
    retry: 1,
    staleTime: 30_000,
    refetchOnWindowFocus: false,
  });

export async function slackSignInAddress(signal: AbortSignal) {
  const { authorize_url } = await request<{ authorize_url: string }>(
    base() + "/sign-in",
    { method: "POST", signal },
  );
  return signInTarget(authorize_url);
}
export const takeOtherWorkspace = (id: string) =>
  write<{ outcome: "added" }>(base(), "PUT", { use: "held", id });
export const leaveOtherWorkspace = (id: string) =>
  request<void>(`${base()}/held/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
