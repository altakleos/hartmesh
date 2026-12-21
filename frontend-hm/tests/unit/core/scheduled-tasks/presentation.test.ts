import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { expect, test } from "@rstest/core";

import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import { scheduledTaskError } from "@/core/scheduled-tasks/presentation";

const contract = JSON.parse(
  readFileSync(
    resolve(process.cwd(), "../contracts/scheduled_goal_notes_contract.json"),
    "utf-8",
  ),
) as {
  host_run_errors: Record<string, string>;
  web_outcome_errors: Record<string, string>;
  web_outcome_error_prefixes: Record<string, string>;
  web_outcome_error_templates: { service_asked_nobody: string };
  auto_pause_last_error: string;
  agent_stop_last_error_prefix: string;
};

const errors = [
  ...Object.values(contract.host_run_errors),
  ...Object.values(contract.web_outcome_errors),
  ...Object.values(contract.web_outcome_error_prefixes).map(
    (prefix) => `${prefix}sample detail`,
  ),
  `${contract.agent_stop_last_error_prefix}sample-run`,
  contract.auto_pause_last_error,
];

for (const [locale, translations] of [
  ["en-US", enUS],
  ["zh-CN", zhCN],
] as const) {
  test("localized model errors", () => {
    expect(
      scheduledTaskError("task message rejected by: Gold", translations),
    ).toEqual({
      sentence: translations.chatModels.notAccepted("Gold"),
      detail: undefined,
    });
    expect(
      scheduledTaskError("model unavailable during task", translations)
        .sentence,
    ).toBe(
      locale === "en-US"
        ? "No AI model could answer when this task ran. Ask an administrator, then run it again."
        : "此任务运行时没有 AI 模型可以回答。请联系管理员，然后重新运行。",
    );
  });
  test.each(errors)(
    `${locale} gives a specific explanation for %s`,
    (error) => {
      const copy = scheduledTaskError(error, translations);
      expect(copy.sentence.trim()).not.toBe("");
      expect(copy.sentence).not.toBe(
        translations.scheduledTasks.outcome.unknownFailure,
      );
      expect(copy.sentence).not.toContain(error);
      expect(copy.detail).toBeUndefined();
    },
  );

  test(`${locale} names the vendor whose question nobody answered`, () => {
    const template = contract.web_outcome_error_templates.service_asked_nobody;
    const copy = scheduledTaskError(
      template.replace("{vendor}", "Sample Suite"),
      translations,
    );
    expect(copy).toEqual({
      sentence:
        locale === "en-US"
          ? "Sample Suite asks a person to approve this, and nobody was there to answer, so it was not done."
          : "Sample Suite 要求由人来批准此操作，但当时无人回答，因此未执行。",
      detail: undefined,
    });
  });

  test(`${locale} keeps other errors as details with a plain explanation`, () => {
    const failure = "Synthetic error from the run";
    expect(scheduledTaskError(failure, translations)).toEqual({
      sentence: translations.scheduledTasks.outcome.unknownFailure,
      detail: failure,
    });
  });
}
