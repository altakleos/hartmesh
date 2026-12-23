import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";

let search = "";

rs.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
}));

import { Welcome } from "@/components/workspace/welcome";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

function renderWelcome() {
  return render(
    <I18nContext.Provider
      value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
    >
      <Welcome />
    </I18nContext.Provider>,
  );
}

afterEach(() => {
  cleanup();
  search = "";
});

describe("Welcome", () => {
  it("puts nothing on Home, and asks the server nothing", () => {
    // Without a query client, a read of the technical screens would throw.
    expect(renderWelcome().container.firstChild).toBeNull();
  });

  it("keeps the instructions on the skill creation route", () => {
    search = "mode=skill";

    renderWelcome();

    expect(
      screen.getByText(`✨ ${enUS.welcome.createYourOwnSkill} ✨`),
    ).toBeTruthy();
    expect(
      screen.getByText(
        enUS.welcome.createYourOwnSkillDescription.replace(/\s+/g, " "),
      ),
    ).toBeTruthy();
  });
});
