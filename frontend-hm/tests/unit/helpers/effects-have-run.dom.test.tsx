import { afterEach, expect, it, rs } from "@rstest/core";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { useEffect, useRef, useState } from "react";

afterEach(() => {
  cleanup();
  rs.restoreAllMocks();
});

/** Takes the focus to its field after it has shown why it was refused. */
function Refused() {
  const [refused, setRefused] = useState(false);
  const field = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const answer = setTimeout(() => setRefused(true), 10);
    return () => clearTimeout(answer);
  }, []);

  useEffect(() => {
    if (refused) field.current?.focus();
  }, [refused]);

  return (
    <>
      <input aria-label="Name" ref={field} />
      {refused && <p role="alert">Refused</p>}
    </>
  );
}

function spin(milliseconds: number) {
  const until = Date.now() + milliseconds;
  while (Date.now() < until);
}

/**
 * Stands in for a loaded machine, the same way on every machine. React's
 * scheduler sees each of its tasks overrun its time slice, so it puts the
 * passive effects off to a later turn of the event loop. The short timer on
 * which testing-library waits before it returns is made to be due by then.
 */
function busyMachine() {
  let clock = performance.now();
  rs.spyOn(performance, "now").mockImplementation(() => (clock += 10));

  const arm = globalThis.setTimeout;
  rs.spyOn(globalThis, "setTimeout").mockImplementation(((
    ...args: Parameters<typeof arm>
  ) => {
    const timer = arm(...args);
    if (!args[1]) spin(5);
    return timer;
  }) as typeof arm);
}

it("has run the effects of what findBy found", async () => {
  busyMachine();
  render(<Refused />);

  await screen.findByRole("alert");

  expect(document.activeElement).toBe(screen.getByLabelText("Name"));
});

it("has run the effects of what waitFor saw", async () => {
  busyMachine();
  render(<Refused />);

  await waitFor(() => screen.getByRole("alert"));

  expect(document.activeElement).toBe(screen.getByLabelText("Name"));
});
