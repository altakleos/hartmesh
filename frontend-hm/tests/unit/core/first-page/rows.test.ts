import { describe, expect, test } from "@rstest/core";

import {
  chooseRows,
  localDay,
  millisecondsToTomorrow,
  wordsIn,
  type FirstPageRow,
} from "@/core/first-page/rows";

const row = (id: string, does: FirstPageRow["does"]): FirstPageRow => ({
  key: `pack:${id}`,
  id,
  does,
});
const LIST = [
  row("a", "ask"),
  row("b", "speak"),
  row("c", "chat_app"),
  row("d", "write"),
  row("e", "attach"),
];
const ids = (rows: FirstPageRow[]) => rows.map((item) => item.id);

describe("the rows a new chat shows", () => {
  test("are the first three that this browser and person can use", () => {
    const slack = [{ id: "slack", name: "Slack" }];
    expect(ids(chooseRows(LIST, { speak: true, chatApps: slack }))).toEqual([
      "a",
      "b",
      "c",
    ]);
    expect(ids(chooseRows(LIST, { speak: false, chatApps: slack }))).toEqual([
      "a",
      "c",
      "d",
    ]);
    expect(ids(chooseRows(LIST, { speak: false, chatApps: [] }))).toEqual([
      "a",
      "d",
      "e",
    ]);
  });

  test("take the person's language and date", () => {
    expect(wordsIn("zh-CN", { en: "one", zh: "一" })).toBe("一");
    expect(wordsIn("en-US", { en: "one", zh: "一" })).toBe("one");
    const lateEvening = new Date(2026, 0, 5, 23, 59, 30);
    expect(localDay(lateEvening)).toBe("2026-01-05");
    expect(millisecondsToTomorrow(lateEvening)).toBe(30_000);
  });
});
