import { synthURL } from "@/core/agent-instances/addresses";
import { InstanceApiError } from "@/core/agent-instances/api";
import { readRefusal, rememberRefusal } from "@/core/agent-instances/errors";

import type { Given } from "./api";

/** Where a person finds what was made. */
export function addressOf(given: Given) {
  switch (given.kind) {
    case "own":
      return `/workspace/scheduled-tasks?${new URLSearchParams({ task: given.task.id })}`;
    case "timed":
      return synthURL(given.task.instance_id, { tab: "work" });
    default:
      return synthURL(given.work.instance_id, {
        tab: "work",
        work: given.work.id,
      });
  }
}

/** Work that was made and not started says why on its own page, wherever it was given. */
export function rememberWhy(given: Given) {
  if (given.kind !== "start" || !given.refused) return;
  const { status } = given.refused;
  rememberRefusal(
    given.work.id,
    readRefusal(InstanceApiError.fromResponse(status, given.refused)) ?? {
      status,
      extra: {},
    },
  );
}
