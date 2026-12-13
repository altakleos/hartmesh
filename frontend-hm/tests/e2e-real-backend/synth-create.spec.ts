import { expect, test } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";

import { MOCK_THREAD_ID, setupAgents } from "./utils/compose-agents";

const copy = enUS.synths.create;

for (const sharing of ["private", "shared"] as const)
  test(`a name, the choice of a ${sharing} synth and a brief in one step lead to a first conversation with the welcome`, async ({
    page,
  }) => {
    const state = await setupAgents(page, { empty: true });
    await page.goto("/workspace/synths");
    await page
      .getByRole("button", { name: enUS.synths.list.new, exact: true })
      .first()
      .click();
    await expect(page).toHaveURL(/\/workspace\/synths\/new$/);
    await expect(page.getByRole("dialog")).toHaveCount(0);
    const submit = page.getByRole("button", {
      name: copy.submit,
      exact: true,
    });
    await expect(submit).toBeEnabled();
    await submit.click();
    await expect(page.getByText(copy.nameRequired)).toBeVisible();
    await expect(page.getByText(copy.sharingRequired)).toBeVisible();
    await page.getByRole("button", { name: copy.examples }).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: /Research Explore/ })
      .click();
    await page.getByLabel(copy.name, { exact: true }).fill("Researcher");
    const brief = "Research carefully. Ask before changing files.";
    await page.getByLabel(copy.brief, { exact: true }).fill(brief);
    await submit.click();
    await expect(page.getByText(copy.sharingRequired)).toBeVisible();
    expect(state.creations).toHaveLength(0);
    await page
      .getByRole("radio", { name: new RegExp(copy.sharing[sharing].label) })
      .check();
    await submit.click();
    await expect(page).toHaveURL(
      new RegExp(`/workspace/chats/${MOCK_THREAD_ID}`),
    );
    await expect(
      page.getByRole("heading", { name: "Researcher is ready" }),
    ).toBeVisible();
    const message = page.getByRole("textbox").first();
    await expect(message).toHaveValue(/Hello Researcher/);
    await expect(message).toBeFocused();
    expect(state.creations[0]).toMatchObject({
      name: "Researcher",
      sharing,
      brief,
    });
    expect(state.runs).toBe(0);
    expect(state.executionStarts).toEqual([]);
    await page.goBack();
    await expect(page).toHaveURL(/\/workspace\/synths$/);
  });
