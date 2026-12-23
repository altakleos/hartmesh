import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { act, cleanup, fireEvent, render } from "@testing-library/react";

import { ConfirmButton } from "@/components/workspace/confirm-button";

const press = rs.fn();
let now: number;
let frames: FrameRequestCallback[];
beforeEach(() => {
  press.mockReset();
  now = 1_000;
  frames = [];
  rs.spyOn(performance, "now").mockImplementation(() => now);
  rs.spyOn(window, "requestAnimationFrame").mockImplementation((frame) =>
    frames.push(frame),
  );
});
afterEach(() => {
  cleanup();
  rs.restoreAllMocks();
});
const paint = (at: number) =>
  act(() => {
    now = at;
    frames.splice(0).forEach((frame) => frame(at));
  });
/** Two frames: by the second one the first has been on screen. */
function shown(at: number) {
  const view = render(<ConfirmButton onClick={press}>Remove</ConfirmButton>);
  paint(at - 16);
  paint(at);
  return view.getByRole("button");
}
function dispatch(
  button: HTMLElement,
  type: string,
  at: number,
  detail: number,
) {
  now = at;
  const event = new MouseEvent(type, {
    bubbles: true,
    cancelable: true,
    detail,
  });
  Object.defineProperty(event, "timeStamp", { value: at });
  fireEvent(button, event);
  return event;
}
const pointer = (button: HTMLElement, from: number, to = from + 40) => {
  dispatch(button, "pointerdown", from, 0);
  const down = dispatch(button, "mousedown", from, 1);
  dispatch(button, "click", to, 1);
  return down;
};

it("counts from when it is on screen, not from when it was made", () => {
  const button = shown(3_000);
  pointer(button, 3_480);
  expect(press).not.toHaveBeenCalled();
  pointer(button, 3_520);
  expect(press).toHaveBeenCalledTimes(1);
});

it("takes nothing before it is on screen", () => {
  const view = render(<ConfirmButton onClick={press}>Remove</ConfirmButton>);
  pointer(view.getByRole("button"), 9_000);
  expect(press).not.toHaveBeenCalled();
});

it("does not count an early press, however long it is held", () => {
  const button = shown(3_000);
  pointer(button, 3_100, 9_000);
  expect(press).not.toHaveBeenCalled();
});

it("does not count the end of a press that began elsewhere", () => {
  const button = shown(3_000);
  dispatch(button, "click", 9_000, 1);
  expect(press).not.toHaveBeenCalled();
});

it("leaves the focus alone in an early press, and only then", () => {
  const button = shown(3_000);
  expect(pointer(button, 3_100).defaultPrevented).toBe(true);
  expect(pointer(button, 3_600).defaultPrevented).toBe(false);
});

it("takes the keyboard at once, and looks and reads as any button", () => {
  const button = shown(3_000);
  dispatch(button, "click", 3_010, 0);
  expect(press).toHaveBeenCalledTimes(1);
  expect(button.hasAttribute("disabled")).toBe(false);
  expect(button.hasAttribute("aria-disabled")).toBe(false);
});

it("does not send its form in an early press", () => {
  const sent = rs.fn((event: React.FormEvent) => event.preventDefault());
  const view = render(
    <form onSubmit={sent}>
      <ConfirmButton type="submit">Remove</ConfirmButton>
    </form>,
  );
  paint(2_984);
  paint(3_000);
  const button = view.getByRole("button");
  pointer(button, 3_100);
  expect(sent).not.toHaveBeenCalled();
  pointer(button, 3_600);
  expect(sent).toHaveBeenCalledTimes(1);
});
