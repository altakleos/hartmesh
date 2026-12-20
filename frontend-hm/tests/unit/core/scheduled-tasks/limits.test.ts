import { expect, test } from "@rstest/core";

import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { explainFailure } from "@/core/scheduled-tasks/failure";

test.each([
  ["1 hour", "1小时"],
  ["15 minutes", "15分钟"],
  ["45 seconds", "45秒"],
])("writes the limit %s in the selected language", (duration, localized) => {
  const error =
    "the task did not finish within " +
    duration +
    "; execution retirement was unconfirmed at timeout";
  const translated = explainFailure(
    error,
    scheduledTaskOverviewTranslations("zh-CN"),
    "Depot",
    undefined,
    "zh-CN",
  );
  expect(translated.sentence.replaceAll(" ", "")).toContain(localized);
  expect(
    explainFailure(
      error,
      scheduledTaskOverviewTranslations("en-US"),
      "Depot",
      undefined,
      "en-US",
    ).sentence,
  ).toContain(duration);
});
