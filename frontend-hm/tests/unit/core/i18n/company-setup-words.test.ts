import { describe, expect, test } from "@rstest/core";

import { companySetupEn } from "@/core/i18n/locales/company-setup-en";

describe("sentences that begin with the provider", () => {
  test("an installation without a provider's name starts them with a capital", () => {
    const { keptByProvider, chose } = companySetupEn.who;

    expect(keptByProvider("your service provider")).toBe(
      "On a server that your service provider runs for your company alone. Your service provider can read what is kept there, chats included.",
    );
    expect(chose("your service provider")).toBe(
      "Your service provider chose the models.",
    );
  });

  test("a provider's own name is written as it is", () => {
    expect(companySetupEn.who.chose("acme IT")).toBe(
      "acme IT chose the models.",
    );
  });
});
