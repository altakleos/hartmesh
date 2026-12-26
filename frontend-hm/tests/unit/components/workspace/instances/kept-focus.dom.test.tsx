import { afterEach, expect, rs, test } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { createPortal } from "react-dom";

import { useKeptFocus } from "@/components/workspace/instances/kept-focus";

function Part({ place = "one", asks = false }) {
  const part = useRef<HTMLElement>(null);
  const onFocus = useKeptFocus(place, part);
  return (
    <section ref={part} onFocus={onFocus}>
      <button aria-label="Connect: Shop">Connect</button>
      <button>Hide</button>
      {asks && createPortal(<button>Cancel</button>, document.body)}
    </section>
  );
}
const focused = () => document.activeElement?.textContent;
const button = (name: string) => screen.getByRole("button", { name });
afterEach(() => {
  rs.useRealTimers();
  cleanup();
});

test("a part that is built again gives the focus back to the same control", () => {
  const view = render(<Part key="phone" />);
  expect(document.activeElement).toBe(document.body);
  button("Hide").focus();
  view.rerender(<Part key="wide" />);
  expect(focused()).toBe("Hide");
});

test("where a window of the part had the focus, what opened it gets it", () => {
  const view = render(<Part key="phone" asks />);
  button("Connect: Shop").focus();
  button("Cancel").focus();
  view.rerender(<Part key="wide" />);
  expect(focused()).toBe("Connect");
});

test("a focus elsewhere, another part and a later visit get nothing", () => {
  const other = <input aria-label="elsewhere" />;
  const view = render([<Part key="phone" />, other]);
  button("Hide").focus();
  screen.getByRole("textbox").focus();
  view.rerender([<Part key="wide" />, other]);
  expect(document.activeElement).toBe(screen.getByRole("textbox"));

  button("Hide").focus();
  view.rerender([<Part key="two" place="two" />]);
  expect(document.activeElement).toBe(document.body);

  button("Hide").focus();
  view.rerender([]);
  rs.useFakeTimers({ now: Date.now() + 5000 });
  view.rerender([<Part key="later" place="two" />]);
  expect(document.activeElement).toBe(document.body);
});
