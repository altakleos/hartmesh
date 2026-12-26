import type { Locale } from "../locale";

import { taskPageTranslations } from "./task-page";

/** What Attention says where synths have tasks. */
const english = {
  stopped: "Stopped",
  stoppedBy: (person: string) => `By ${person}`,
  workingFor: (name: string, giver: string) => `${name}, working for ${giver}`,
};
const chinese: typeof english = {
  stopped: "已停止",
  stoppedBy: (person) => `由 ${person} 停止`,
  workingFor: (name, giver) => `${name}，正在为 ${giver} 工作`,
};

export function attentionTasksTranslations(locale: Locale) {
  const page = taskPageTranslations(locale);
  return {
    ...(locale === "zh-CN" ? chinese : english),
    /** The sentence of the task's page, where it is short enough for a row. */
    why(state: string, name: string) {
      const told =
        state === "error"
          ? page.error(name)[0]
          : state === "time_limit"
            ? page.tooLong
            : state === "paused"
              ? page.interrupted(name)[0]
              : undefined;
      return told?.replace(/[.。]$/, "");
    },
  };
}
