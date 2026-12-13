import { expect, test, type Page } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";

import { agent, detail, setupAgents } from "./utils/compose-agents";

async function confirm(page: Page, action: string) {
  await page.getByRole("button", { name: action, exact: true }).click();
  const dialog = page.getByRole("dialog");
  if (action === "Delete") await dialog.getByRole("textbox").fill("Researcher");
  await dialog.getByRole("button", { name: action, exact: true }).click();
}

test("Pause, Resume and Delete show their texts for a private and a shared synth", async ({
  page,
}) => {
  const state = await setupAgents(page);
  for (const sharing of ["private", "shared"] as const) {
    state.instance = agent({ sharing });
    state.visible = true;
    await detail(page, "settings");
    await confirm(page, "Pause");
    const settings = page.getByRole("tabpanel", { name: "Settings" });
    const resume = settings.getByRole("button", {
      name: "Resume",
      exact: true,
    });
    await expect(resume).toBeEnabled();
    await resume.click();
    await expect(
      settings.getByRole("button", { name: "Pause", exact: true }),
    ).toBeEnabled();
    for (const name of ["Retire", "Bring back"])
      await expect(page.getByRole("button", { name, exact: true })).toHaveCount(
        0,
      );
    await confirm(page, "Delete");
    await expect(
      page.getByText("Researcher was deleted.", { exact: true }),
    ).toBeVisible();
  }
});

test("a synth can be created again after Delete", async ({ page }) => {
  const state = await setupAgents(page);
  state.feature.agent_instances!.synths!.per_user = 1;
  const creation = page.getByRole("button", {
    name: enUS.synths.list.new,
    exact: true,
  });
  await page.goto("/workspace/synths");
  await expect(creation).toBeDisabled();
  await detail(page, "settings");
  await confirm(page, "Delete");
  await expect(creation).toBeEnabled();
});
