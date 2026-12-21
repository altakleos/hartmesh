import { describe, expect, it } from "@rstest/core";

import {
  blockNotices,
  lastSentence,
  leftOutByAnswer,
  readServiceNotice,
} from "@/core/connections/service-notices";

const leftOut = (en: string, zh = "zh " + en) => ({
  kind: "left_out",
  service_id: "sample-mail",
  vendor: "Sample Suite",
  lines: [{ en, zh }],
  admin: { en: "Admin sentence.", zh: "管理员句子。" },
});
const tool = (notice: unknown, id = Math.random().toString()) => ({
  type: "tool",
  id,
  artifact: { service_notice: notice },
});

describe("service notices", () => {
  it("ignores control messages when finding the visible answer", () => {
    const hidden = { hide_from_ui: true };
    const notice = leftOut("Three omitted.");
    const byAnswer = leftOutByAnswer([
      tool(notice),
      { type: "human", id: "control", additional_kwargs: hidden },
      { type: "ai", id: "reply" },
      { type: "ai", id: "internal", name: "summary" },
      tool(leftOut("Not yet answered.")),
    ]);
    expect([...byAnswer]).toEqual([["reply", [notice]]]);
  });

  it("reads only a well-formed notice", () => {
    expect(readServiceNotice(tool(leftOut("One.")))?.lines).toEqual([
      { en: "One.", zh: "zh One." },
    ]);
    for (const bad of [
      { ...leftOut("x"), kind: "other" },
      { ...leftOut("x"), lines: [{ en: "only english" }] },
      { ...leftOut("x"), admin: "text" },
      { ...leftOut("x"), service_id: 7 },
      null,
    ])
      expect(readServiceNotice(tool(bad))).toBeNull();
  });

  it("puts a turn's left-out lines under its last answer only", () => {
    const messages = [
      { type: "human", id: "h1" },
      { type: "ai", id: "a1" },
      tool(leftOut("First.")),
      { type: "ai", id: "a2" },
      tool(leftOut("Second.")),
      tool({ ...leftOut("Blocked."), kind: "blocked" }),
      { type: "ai", id: "a3" },
      { type: "human", id: "h2" },
      { type: "ai", id: "a4" },
    ];
    const byAnswer = leftOutByAnswer(messages);
    expect([...byAnswer.keys()]).toEqual(["a3"]);
    expect(byAnswer.get("a3")!.map((n) => n.lines[0]!.en)).toEqual([
      "First.",
      "Second.",
    ]);
  });

  it("gives every list without a left-out notice the same empty map", () => {
    const plain = () => [
      { type: "human", id: "h1" },
      tool({ ...leftOut("Blocked."), kind: "blocked" }),
      { type: "ai", id: "a1" },
    ];
    expect(leftOutByAnswer(plain())).toBe(leftOutByAnswer(plain()));
    expect(leftOutByAnswer([]).size).toBe(0);
  });

  it("keeps one block card per service, the latest", () => {
    const first = { ...leftOut("x"), kind: "blocked", lines: [] };
    const later = { ...first, vendor: "Later" };
    expect(
      blockNotices([tool(first), tool(leftOut("y")), tool(later)]).map(
        (n) => n.vendor,
      ),
    ).toEqual(["Later"]);
  });

  it("ends with the administrator's sentence only for an administrator", () => {
    const notice = readServiceNotice(tool(leftOut("x")))!;
    expect(lastSentence(notice, false, "en", "Ask.")).toBe("Ask.");
    expect(lastSentence(notice, true, "zh", "Ask.")).toBe("管理员句子。");
    expect(lastSentence(notice, null, "en", "Ask.")).toBeNull();
    expect(
      lastSentence({ ...notice, admin: null }, true, "en", "Ask."),
    ).toBeNull();
  });
});
