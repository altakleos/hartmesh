import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { act, cleanup, render, screen } from "@testing-library/react";

import { ActionDialog } from "@/components/workspace/connections/parts";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

let measures: (() => void)[] = [];
let titleHeight = 0;

beforeEach(() => {
  measures = [];
  rs.stubGlobal(
    "ResizeObserver",
    class {
      constructor(measure: () => void) {
        measures.push(measure);
      }
      observe() {
        /* The test says when the window changes. */
      }
      unobserve() {
        /* Nothing is watched. */
      }
      disconnect() {
        /* Nothing is watched. */
      }
    },
  );
  rs.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(
    () => titleHeight,
  );
});
afterEach(() => {
  cleanup();
  rs.restoreAllMocks();
  rs.unstubAllGlobals();
});

const screenHeight = (height: number) =>
  Object.defineProperty(window, "innerHeight", {
    configurable: true,
    value: height,
  });

describe("the layout of a window with a title", () => {
  it.each([
    ["stays in view", 844, 500, false],
    ["scrolls away", 500, 844, true],
  ])(
    "is decided when the window opens: a title that %s does so until it closes",
    (_, opened, later, scrolls) => {
      titleHeight = 200;
      screenHeight(opened);
      render(
        <I18nContext.Provider
          value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
        >
          <ActionDialog
            title="Set up Sample Mail"
            confirm="Save"
            busy={false}
            onConfirm={() => undefined}
            onClose={() => undefined}
          >
            <input aria-label="Client ID" />
          </ActionDialog>
        </I18nContext.Provider>,
      );
      const title = screen.getByRole("heading").parentElement!;
      expect(title.classList.contains("static!")).toBe(scrolls);
      screenHeight(later);
      act(() => measures.forEach((measure) => measure()));
      expect(title.classList.contains("static!")).toBe(scrolls);
    },
  );
});
