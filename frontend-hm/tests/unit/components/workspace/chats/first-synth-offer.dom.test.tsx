import { expect, test, rs } from "@rstest/core";
import { fireEvent, render, screen } from "@testing-library/react";

import { FirstSynthOffer } from "@/components/workspace/chats/first-synth-offer";
import { canOfferFirstSynth } from "@/core/agent-instances/presentation";
import type { AgentInstancesFeature } from "@/core/features/api";
import { I18nProvider } from "@/core/i18n/context";

const ready: AgentInstancesFeature = {
  known: true,
  enabled: true,
  execution: "ready",
  reason: null,
  synths: { mine: 0, perUser: 2, inUse: 2, allowed: 5 },
};

test.each([
  ["existing synth", { synths: { ...ready.synths, mine: 1 } }],
  ["zero personal capacity", { synths: { ...ready.synths, perUser: 0 } }],
  ["company at capacity", { synths: { ...ready.synths, inUse: 5 } }],
  ["company above capacity", { synths: { ...ready.synths, inUse: 6 } }],
  ["unknown features", { known: false }],
  ["disabled synths", { enabled: false }],
  ["synths not offered", { reason: "agents-none" }],
  ["operator pause", { reason: "operator-hold", execution: "unavailable" }],
  [
    "execution unavailable",
    { reason: "storage-unavailable", execution: "unavailable" },
  ],
] satisfies [string, Partial<AgentInstancesFeature>][])(
  "hides the offer with %s",
  (_, feature) => {
    expect(
      canOfferFirstSynth({ ...ready, ...feature }, [
        "agents:read",
        "agents:write",
      ]),
    ).toBe(false);
  },
);

test("requires both permissions and offers again when no synth is owned", () => {
  expect(canOfferFirstSynth(ready, ["agents:read"])).toBe(false);
  expect(canOfferFirstSynth(ready, ["agents:write"])).toBe(false);
  expect(canOfferFirstSynth(ready, ["agents:read", "agents:write"])).toBe(true);
});

test("explains a synth by its work where creating one begins with a job", () => {
  const { unmount } = render(
    <I18nProvider initialLocale="en-US">
      <FirstSynthOffer start create={rs.fn()} dismiss={rs.fn()} />
    </I18nProvider>,
  );
  expect(
    screen.getByTestId("first-synth-offer").querySelector("p")?.textContent,
  ).toBe(
    "Do you ask for this kind of thing often? A synth is an AI colleague for one kind of work. It has a name and its own instructions, and it remembers.",
  );
  unmount();
});

test("reads the offer in order without announcing its decorative icon or a status", () => {
  const create = rs.fn();
  const dismiss = rs.fn();
  render(
    <I18nProvider initialLocale="en-US">
      <FirstSynthOffer create={create} dismiss={dismiss} />
    </I18nProvider>,
  );
  const box = screen.getByTestId("first-synth-offer");
  expect(box.querySelector("strong")?.textContent).toBe(
    "Do you ask for this kind of thing often?",
  );
  expect(box.querySelector("p")?.textContent).toBe(
    "Do you ask for this kind of thing often? A synth is an AI colleague with a name, instructions, a memory and its own files. It remembers from one conversation to the next.",
  );
  expect(box.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  const [primary, quiet] = screen.getAllByRole("button");
  expect([primary?.textContent, quiet?.textContent]).toEqual([
    "Create a synth",
    "Not now",
  ]);
  fireEvent.click(primary!);
  fireEvent.click(quiet!);
  expect(create).toHaveBeenCalledTimes(1);
  expect(dismiss).toHaveBeenCalledTimes(1);
});
