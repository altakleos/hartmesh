import { afterEach, test, expect } from "@rstest/core";
import { render, cleanup, fireEvent, screen } from "@testing-library/react";

import { channelHeading } from "@/components/workspace/channels/labels";
import { LowRow } from "@/components/workspace/settings/low-row";

afterEach(cleanup);
test("app-specific names and warnings stay with a single settings item", () => {
  let clicks = 0;
  render(
    <LowRow
      linkSubject="Example"
      name="Example"
      state="Ready"
      mark="Pending"
      warning="Check"
      links={[
        {
          label: "Change setup",
          onClick: () => {
            clicks++;
          },
        },
        {
          label: "Details",
          onClick: () => {
            clicks++;
          },
        },
      ]}
      control={
        <button role="switch" aria-checked="true" aria-label="Example" />
      }
    />,
  );
  fireEvent.click(
    screen.getByRole("button", { name: "Change setup: Example" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Details: Example" }));
  expect(clicks).toBe(2);
  expect(screen.getByRole("switch").getAttribute("aria-checked")).toBe("true");
  for (const text of ["Ready", "Pending", "Check"])
    expect(screen.getByText(text)).toBeTruthy();
});
test("legacy company links resolve to the app list", () => {
  const groups = new Map([
    [
      "slack",
      {
        connections: [],
        provider: {
          provider: "slack",
          display_name: "Slack",
          enabled: true,
          configured: true,
          auth_mode: "",
          connection_status: "",
          credential_fields: [],
        },
      },
    ],
  ]);
  expect(channelHeading("company/slack", groups, false, true, "Harbor")).toBe(
    "Apps for the company",
  );
  expect(channelHeading("company/telegram", groups, true, true, "Harbor")).toBe(
    "公司的 Telegram",
  );
  expect(
    channelHeading("company/slack", groups, false, false, "Harbor"),
  ).toBeUndefined();
});
