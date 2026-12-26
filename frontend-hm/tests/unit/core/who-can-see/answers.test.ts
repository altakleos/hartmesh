import { expect, it } from "@rstest/core";

import type { MessageGroup } from "@/core/messages/utils";
import { askedAboutByGroupIndex } from "@/core/who-can-see/answers";

const group = (type: string, ...messages: object[]) =>
  ({ id: type, type, messages }) as unknown as MessageGroup;
const told = (artifact: unknown, name = "who_can_see_what", type = "tool") => ({
  type,
  name,
  artifact,
});
const about = (part: string) => ({ who_can_see: { part } });
const human = group("human", { type: "human" });
const answer = group("assistant", { type: "ai" });

it("gives each reply one part, at its end: that of its last question", () => {
  const found = askedAboutByGroupIndex([
    human,
    group("assistant:processing", told(about("people"))),
    answer,
    human,
    group("assistant:processing", told(about("people")), told(about("models"))),
    answer,
    human,
    answer,
  ]);
  expect([...found]).toEqual([
    [2, "people"],
    [5, "models"],
  ]);
});

it("takes it from nothing but the tool's own artifact", () => {
  for (const message of [
    told(null),
    told(about("elsewhere")),
    told(about("models"), "bash"),
    told(about("models"), undefined, "ai"),
    { type: "ai", content: JSON.stringify(about("models")) },
  ])
    expect(
      askedAboutByGroupIndex([human, group("assistant:processing", message)])
        .size,
    ).toBe(0);
});
