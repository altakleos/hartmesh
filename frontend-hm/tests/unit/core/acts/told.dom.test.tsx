import { afterEach, describe, expect, test } from "@rstest/core";
import { act, cleanup, renderHook } from "@testing-library/react";

import { useTold, type Page, type Told } from "@/core/acts/told";

afterEach(cleanup);

interface Seen extends Page {
  open: boolean;
}
const before: Seen = { of: "one", open: true, attempt: "first" };
const close = {
  of: "one",
  attempt: "first",
  wished: ({ open }: Seen) => !open,
  said: "Try again",
};
const show = (page: Seen | undefined, busy = false) =>
  renderHook(
    (props: { page: Seen | undefined; busy: boolean }) =>
      useTold<string, Seen>(props.page, { busy: props.busy }),
    { initialProps: { page, busy } },
  );

describe.each([
  ["refused", false],
  ["without an answer", true],
])("an act that went out %s", (_, lost) => {
  const told: Told<string, Seen> = { ...close, lost };
  test.each<[string, Partial<Seen> | undefined, boolean, boolean]>([
    ["looks as it did", {}, true, true],
    ["cannot be read", undefined, true, true],
    ["shows it done", { open: false }, false, false],
    ["shows the work over", { over: true }, false, false],
    ["shows newer work", { attempt: "second" }, false, false],
    ["shows no work", { attempt: null }, true, true],
    ["is that of another one", { of: "two" }, false, true],
    ["is general", { of: "", general: true, attempt: null }, lost, true],
    ["is another one's, done", { of: "two", open: false }, false, true],
  ])("while the page %s", (_name, change, shown, back) => {
    const { result, rerender } = show(before);
    act(() => result.current.tell(told));
    expect(result.current.said).toBe("Try again");
    rerender({ page: change && { ...before, ...change }, busy: false });
    expect(result.current.said).toBe(shown ? "Try again" : null);
    // What went does not come back when things are as they were.
    rerender({ page: before, busy: false });
    expect(result.current.said).toBe(back ? "Try again" : null);
  });

  test("gives way to a newer act", () => {
    const { result } = show(before);
    act(() => result.current.tell(told));
    act(() => result.current.tell({ ...told, of: "two", said: "Other" }));
    expect(result.current.said).toBeNull();
    act(() => result.current.tell({ ...told, said: "Newer" }));
    expect(result.current.said).toBe("Newer");
    act(() => result.current.tell(null));
    expect(result.current.said).toBeNull();
  });

  test("is not judged while an act is under way", () => {
    const { result, rerender } = show(before, true);
    act(() => result.current.tell(told));
    rerender({ page: { ...before, open: false }, busy: true });
    expect(result.current.said).toBe("Try again");
    rerender({ page: before, busy: false });
    expect(result.current.said).toBe("Try again");
  });
});

test("the focus of what went stays near, and that of anything else stays where it is", () => {
  document.body.innerHTML = `<button id="again"></button><button id="else"></button>
    <div data-told-next tabindex="-1"><button id="off" disabled></button><button id="next"></button></div>`;
  const by = (id: string) => document.getElementById(id)!;
  const go = (from: string) => {
    const { result, unmount } = show(before);
    act(() => result.current.tell({ ...close, lost: true }));
    const place = by(from);
    place.focus();
    if (from === "again") place.remove();
    act(() => result.current.tell(null));
    unmount();
    return document.activeElement;
  };
  expect(go("else")).toBe(by("else"));
  expect(go("again")).toBe(by("next"));
  // Without a button that can be pressed it is the box itself.
  by("next").remove();
  by("else").insertAdjacentHTML("afterend", '<button id="again"></button>');
  expect(go("again")).toBe(document.querySelector("[data-told-next]"));
  document.body.innerHTML = "";
});

test("an act on what is over is told there", () => {
  const { result } = show({ ...before, over: true });
  act(() => result.current.tell({ ...close, lost: false, onOver: true }));
  expect(result.current.said).toBe("Try again");
});

test("a refusal goes with how things stood, and a lost answer does not", () => {
  for (const lost of [false, true]) {
    const { result, rerender } = show({ ...before, stands: "paused" });
    act(() => result.current.tell({ ...close, lost }));
    expect(result.current.said).toBe("Try again");
    rerender({ page: { ...before, stands: "on" }, busy: false });
    expect(result.current.said).toBe(lost ? "Try again" : null);
  }
});

test.each<[string, Partial<Seen>, string | null]>([
  ["over", { over: true }, "It is over"],
  ["replaced", { attempt: "second" }, "It is replaced"],
  ["done", { open: false }, null],
  ["unchanged", {}, "Try again"],
])(
  "what went without being done is answered with how things are: %s",
  (_, change, said) => {
    const { result, rerender } = renderHook(
      ({ page }: { page: Seen }) =>
        useTold<string, Seen>(page, {
          instead: (told, why) =>
            told.said === "Try again"
              ? {
                  of: "one",
                  lost: false,
                  onOver: true,
                  said: `It is ${why}`,
                  wished: ({ attempt }) => attempt === null,
                }
              : undefined,
        }),
      { initialProps: { page: before } },
    );
    act(() => result.current.tell({ ...close, lost: true }));
    rerender({ page: { ...before, ...change } });
    expect(result.current.said).toBe(said);
    // The answer has an end of its own.
    rerender({ page: { ...before, ...change } });
    expect(result.current.said).toBe(said);
    rerender({ page: { ...before, ...change, attempt: null } });
    expect(result.current.said).toBe(said === "Try again" ? said : null);
  },
);
