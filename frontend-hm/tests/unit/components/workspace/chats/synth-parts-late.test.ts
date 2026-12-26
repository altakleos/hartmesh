import { expect, rs, test } from "@rstest/core";

import { useSynthParts } from "@/components/workspace/chats/synth-parts";

// React is stood in for, to run one hook's effect after another has loaded the
// parts: the order a render and its effect can fall in, which a renderer under
// test does not leave open.
const effects: (() => void)[] = [];
const told: unknown[][] = [];
rs.mock("@/components/workspace/chats/synth-parts-bundle", () => ({}));
rs.mock("react", () => ({
  useState: () => {
    const calls: unknown[] = [];
    told.push(calls);
    return [null, (value: unknown) => calls.push(value)];
  },
  useEffect: (effect: () => void) => effects.push(effect),
}));

test("tells a page whose parts arrived between its render and its effect", async () => {
  // Two pages drawn before the parts are there.
  expect(useSynthParts(true)).toBeNull();
  expect(useSynthParts(true)).toBeNull();
  const [first, late] = effects.splice(0);
  const lateArrived = told[2]!;

  first!();
  await rs.waitFor(() => expect(useSynthParts(true)).not.toBeNull());

  late!();
  expect(lateArrived).toContain(true);
});
