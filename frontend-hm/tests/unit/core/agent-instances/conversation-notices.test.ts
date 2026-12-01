import type { Message } from "@langchain/langgraph-sdk";
import { expect, test } from "@rstest/core";

import {
  additionsOf,
  placeNotices,
} from "@/core/agent-instances/conversation-notices";

const at = (minute: number) =>
  new Date(Date.UTC(2026, 10, 1, 9, minute)).toISOString();
const group = (id: string) => ({
  messages: [{ id, type: "human", content: id } as Message],
});
const times = (...minutes: number[]) =>
  new Map(
    minutes.map((minute, index) => [`m${index}`, Date.parse(at(minute))]),
  );
const groups = [group("m0"), group("m1"), group("m2")];

test("each person somebody added has one line, and adding them again replaces it", () => {
  const people = [
    { user_id: "ana", added_by: null, added_at: at(0) },
    { user_id: "lee", added_by: "ben", added_at: at(9) },
    { user_id: "ben", added_by: "ana", added_at: at(5) },
  ];
  expect(additionsOf(people).map((line) => [line.adder, line.person])).toEqual([
    ["ana", "ben"],
    ["ben", "lee"],
  ]);
  const again = additionsOf([
    { user_id: "ben", added_by: "lee", added_at: at(20) },
  ]);
  expect(again).toHaveLength(1);
  expect(again[0]).toMatchObject({ adder: "lee", time: Date.parse(at(20)) });
});
test("a line stands where the conversation was when the person was added", () => {
  const notices = additionsOf([
    { user_id: "ben", added_by: "ana", added_at: at(15) },
    { user_id: "lee", added_by: "ana", added_at: at(40) },
  ]);
  const placed = placeNotices(groups, times(10, 20, 30), notices, false);
  expect(placed.before.get(1)?.map((line) => line.person)).toEqual(["ben"]);
  expect(placed.after.map((line) => line.person)).toEqual(["lee"]);
});
test("a line from before the loaded history waits for it", () => {
  const notices = additionsOf([
    { user_id: "ben", added_by: "ana", added_at: at(5) },
  ]);
  const part = placeNotices(groups, times(10, 20, 30), notices, true);
  expect(part.before.size + part.after.length).toBe(0);
  const whole = placeNotices(groups, times(10, 20, 30), notices, false);
  expect(whole.before.get(0)).toHaveLength(1);
});
test("a message without a recorded time does not move a line", () => {
  const notices = additionsOf([
    { user_id: "ben", added_by: "ana", added_at: at(15) },
  ]);
  const known = new Map([
    ["m0", Date.parse(at(10))],
    ["m2", Date.parse(at(30))],
  ]);
  expect([
    ...placeNotices(groups, known, notices, false).before.keys(),
  ]).toEqual([2]);
});
