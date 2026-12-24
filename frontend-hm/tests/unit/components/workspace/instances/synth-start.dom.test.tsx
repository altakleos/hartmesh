import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { useRef, useState } from "react";

const state = rs.hoisted(() => ({ phone: false, lines: 9 }));
rs.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => state.phone }));
rs.mock("@/core/connections/hooks", () => ({
  useConnections: (enabled: boolean) => ({
    isError: false,
    data: enabled
      ? { services: [{ service_id: "calendar", name: "Hill Calendar" }] }
      : undefined,
  }),
}));

import { AddedSentence } from "@/components/workspace/instances/added-sentence";
import { SynthInstructions } from "@/components/workspace/instances/synth-instructions";
import { WhatItCannotSee } from "@/components/workspace/instances/what-it-cannot-see";
import { ADDED_SENTENCE } from "@/core/agent-instances/added-sentence";
import type { SynthNeed } from "@/core/agent-instances/synths";
import { synthStartEn } from "@/core/i18n/locales/synth-start-en";
import { synthStartZh } from "@/core/i18n/locales/synth-start-zh";

import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const copy = synthStartEn;
const english = ADDED_SENTENCE["en-US"];
const OWN = "One.\nTwo.\nThree.\nFour.\nFive.\nSix.";
const height = Object.getOwnPropertyDescriptor(
  Element.prototype,
  "scrollHeight",
)!;
const visible = Object.getOwnPropertyDescriptor(
  HTMLElement.prototype,
  "clientHeight",
)!;

function Instructions({
  start,
  sentence = false,
}: {
  start: string;
  sentence?: boolean;
}) {
  const [value, setValue] = useState(start);
  const field = useRef<HTMLTextAreaElement>(null);
  return (
    <>
      <SynthInstructions
        value={value}
        onChange={setValue}
        help="What it reads first."
        field={field}
      />
      {sentence && <AddedSentence value={value} onChange={setValue} />}
    </>
  );
}
const box = () =>
  screen.queryByRole<HTMLTextAreaElement>("textbox", {
    name: copy.instructions,
  });
const open = () => screen.queryByRole("button", { name: copy.readRest });

beforeEach(() => {
  state.phone = false;
  state.lines = 9;
  Object.defineProperty(Element.prototype, "scrollHeight", {
    configurable: true,
    get: () => state.lines * 20,
  });
  Object.defineProperty(HTMLElement.prototype, "clientHeight", {
    configurable: true,
    get: () => 80,
  });
});
afterEach(() => {
  cleanSynth();
  Object.defineProperty(Element.prototype, "scrollHeight", height);
  Object.defineProperty(HTMLElement.prototype, "clientHeight", visible);
});

test("a wide screen shows the box at once, with its help", () => {
  renderSynth(<Instructions start={OWN} />);
  expect(box()!.value).toBe(OWN);
  expect(open()).toBeNull();
  expect(box()!.getAttribute("aria-describedby")).toBe(
    screen.getByText("What it reads first.").id,
  );
});

test("a phone shows the beginning, and one press opens the box for good", async () => {
  state.phone = true;
  const view = renderSynth(<Instructions start={`${english}\n\n${OWN}`} />);
  expect(box()).toBeNull();
  // The sentence is told on its own; the four lines are for what the person knows.
  expect(screen.getByRole("group").textContent).toContain("One.\nTwo.");
  expect(screen.getByRole("group").textContent).not.toContain(english);
  fireEvent.click(open()!);
  expect(box()!.value).toBe(`${english}\n\n${OWN}`);
  await waitFor(() => expect(document.activeElement).toBe(box()));
  fireEvent.change(box()!, { target: { value: "Short." } });
  view.show(<Instructions start={OWN} />);
  expect(open()).toBeNull();
  expect(box()!.value).toBe("Short.");
});

test("a person's own words are open on a phone too, however many they are", () => {
  state.phone = true;
  const field = { current: null };
  renderSynth(
    <SynthInstructions
      value={OWN}
      onChange={() => undefined}
      help="What it reads first."
      placeholder="In a few words."
      field={field}
      open
    />,
  );
  expect(box()!.value).toBe(OWN);
  expect(box()!.placeholder).toBe("In a few words.");
});

test("four lines or fewer need no press", () => {
  state.phone = true;
  state.lines = 4;
  renderSynth(<Instructions start={OWN} />);
  expect(box()!.value).toBe(OWN);
  expect(open()).toBeNull();
  // Opened by the page itself, it takes nobody's place on the page.
  expect(document.activeElement).toBe(document.body);
});

test("instructions that are too long show the box and what is wrong", () => {
  state.phone = true;
  renderSynth(<Instructions start={"x".repeat(65_537)} />);
  expect(box()!.getAttribute("aria-invalid")).toBe("true");
  expect(screen.getByRole("alert")).toBeDefined();
});

test("the sentence is told, taken out with one press and offered again", () => {
  renderSynth(<Instructions start={`${english}\n\n${OWN}`} sentence />);
  expect(screen.getByText(copy.sentence.quoted(english))).toBeDefined();
  expect(screen.getByText(copy.sentence.canSlip)).toBeDefined();
  const press = screen.getByRole("button", { name: copy.sentence.takeOut });
  press.focus();
  fireEvent.click(press);
  expect(box()!.value).toBe(OWN);
  expect(screen.getByText(copy.sentence.missing)).toBeDefined();
  const add = screen.getByRole("button", { name: copy.sentence.add });
  expect(document.activeElement).toBe(add);
  fireEvent.click(add);
  expect(box()!.value).toBe(`${english}\n\n${OWN}`);
  expect(screen.queryByText(copy.sentence.missing)).toBeNull();
});

test("the sentence is quoted in the language it was added in", () => {
  renderSynth(
    <Instructions start={ADDED_SENTENCE["zh-CN"]} sentence />,
    "en-US",
  );
  expect(
    screen.getByText(copy.sentence.quoted(ADDED_SENTENCE["zh-CN"])),
  ).toBeDefined();
});

const NEEDS: SynthNeed[] = [
  { file: { en: "a seed list", zh: "一份种子清单" }, for: "library" },
  { service: "calendar" },
  { service: "gone" },
  { time: "every Monday" },
  { file: { en: "A map", zh: "一张地图" }, for: "message" },
];
test("names the files and services the work is best done with, and no time", () => {
  const view = renderSynth(<WhatItCannotSee needs={NEEDS} />);
  expect(view.container.textContent).toBe(
    `${copy.cannotSee} ${copy.worksBest("a seed list, Hill Calendar, and a map")}`,
  );
});
test.each([
  ["A map", "a map"],
  ["An old map", "an old map"],
  ["The map", "the map"],
  ["Your map", "your map"],
  ["Annual figures", "Annual figures"],
  ["Theatre plan", "Theatre plan"],
  ["VAT rates", "VAT rates"],
])("%s stands inside the sentence as %s", (en, inside) => {
  const view = renderSynth(
    <WhatItCannotSee
      needs={[{ file: { en, zh: "一张地图" }, for: "message" }]}
    />,
  );
  expect(view.container.textContent).toContain(copy.worksBest(inside));
});
test("names them in Chinese", async () => {
  await act(async () => {
    renderSynth(<WhatItCannotSee needs={NEEDS} />, "zh-CN");
  });
  expect(document.body.textContent).toBe(
    `${synthStartZh.cannotSee}${synthStartZh.worksBest("一份种子清单、Hill Calendar和一张地图")}`,
  );
});
test("says only the first half when nothing is needed", () => {
  const view = renderSynth(
    <WhatItCannotSee needs={[{ time: "every Monday" }, { service: "gone" }]} />,
  );
  expect(view.container.textContent).toBe(copy.cannotSee);
});
