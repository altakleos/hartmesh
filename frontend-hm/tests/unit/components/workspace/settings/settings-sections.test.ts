import { describe, expect, it } from "@rstest/core";

import {
  isSettingsSection,
  offeredSections,
} from "@/components/workspace/settings/settings-sections";

const colleague = {
  administrator: false,
  technicalScreens: false,
  privateSkills: false,
  customAgents: true,
};
const administrator = { ...colleague, administrator: true };

describe("offeredSections", () => {
  it("offers a colleague nothing beyond their own pages", () => {
    expect(offeredSections(colleague)).toEqual({
      more: [],
      administration: [],
    });
  });

  it("offers private skills to a colleague who manages them", () => {
    expect(offeredSections({ ...colleague, privateSkills: true })).toEqual({
      more: ["skills"],
      administration: [],
    });
  });

  it("keeps Skills with administrators whatever the switch says", () => {
    expect(offeredSections(administrator).administration).toEqual([
      "people",
      "aiModels",
      "skills",
    ]);
  });

  it("adds the technical screens at the end, so that no row moves", () => {
    const off = offeredSections(administrator).administration;
    const on = offeredSections({ ...administrator, technicalScreens: true });
    expect(on.administration).toEqual([...off, "subagents", "customAgents"]);
    expect(on.more).toEqual([]);
  });

  it("offers Custom agents only while there are any to open", () => {
    expect(
      offeredSections({
        ...administrator,
        technicalScreens: true,
        customAgents: false,
      }).administration,
    ).not.toContain("customAgents");
  });
});

it("has no page Integrations", () => {
  expect(isSettingsSection("integrations")).toBe(false);
  expect(isSettingsSection("subagents")).toBe(true);
});
