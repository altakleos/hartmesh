import { expect, test } from "@rstest/core";

import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";

test("distinguishes saved actions from work in progress in both languages", () => {
  for (const locale of ["en-US", "zh-CN"] as const) {
    const copy = assignmentPagesTranslations(locale);
    expect([
      copy.row.answered,
      copy.row.decided,
      copy.row.changes,
      copy.row.edited,
      copy.row.reopened,
      copy.row.didNotStart,
      copy.workingSince("10:30"),
    ]).toEqual(
      locale === "en-US"
        ? [
            "Answered · not resumed",
            "Decided · not resumed",
            "Changes requested · not resumed",
            "Edited · not resumed",
            "Reopened",
            "Did not start",
            "Working since 10:30",
          ]
        : [
            "已回答 · 尚未继续",
            "已决定 · 尚未继续",
            "已要求修改 · 尚未继续",
            "已编辑 · 尚未继续",
            "已重新打开",
            "未能启动",
            "从 10:30 开始工作",
          ],
    );
  }
});
