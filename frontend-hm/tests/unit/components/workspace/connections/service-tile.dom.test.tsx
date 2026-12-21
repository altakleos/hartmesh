import { afterEach, describe, expect, it } from "@rstest/core";
import { cleanup, fireEvent, render as mount } from "@testing-library/react";
import type { ReactElement } from "react";

import { ServiceTile } from "@/components/workspace/connections/parts";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

function render(element: ReactElement) {
  return mount(
    <I18nContext.Provider
      value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
    >
      {element}
    </I18nContext.Provider>,
  );
}

afterEach(cleanup);

describe("ServiceTile", () => {
  it("prefers an explicit initial", () => {
    const { container } = render(<ServiceTile name="ändern" letter="Q" />);
    expect(container.textContent).toBe("Q");
  });

  it("keeps its own first letter without one", () => {
    const { container } = render(<ServiceTile name="relay" />);
    expect(container.textContent).toBe("R");
  });

  it("preserves tile dimensions when a broken image becomes an initial", () => {
    const { container } = render(
      <ServiceTile name="Lumen" picture="/broken.png" letter="K" />,
    );
    const tile = container.firstElementChild!;
    const before = tile.className;
    fireEvent.error(container.querySelector("img")!);
    expect(container.querySelector("img")).toBeNull();
    expect(tile.textContent).toBe("K");
    expect(tile.className).toBe(before);
  });
});
