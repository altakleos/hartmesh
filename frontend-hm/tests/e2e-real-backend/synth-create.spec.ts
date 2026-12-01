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
    const dialog = page.getByRole("dialog");
    const submit = dialog.getByRole("button", {
      name: copy.submit,
      exact: true,
    });
    await expect(submit).toBeDisabled();
    await dialog.getByRole("button", { name: /Research Explore/ }).click();
    await dialog.getByLabel(copy.name, { exact: true }).fill("Researcher");
    const brief = "Research carefully. Ask before changing files.";
    await dialog.getByLabel(copy.brief, { exact: true }).fill(brief);
    await expect(submit).toBeDisabled();
    await dialog
      .getByRole("radio", { name: new RegExp(copy.sharing[sharing].label) })
      .check();
    await submit.click();
    await expect(page).toHaveURL(
      new RegExp(`/workspace/chats/${MOCK_THREAD_ID}`),
    );
    await expect(
      page.getByRole("heading", { name: "Researcher is ready" }),
    ).toBeVisible();
    await expect(page.getByRole("textbox").first()).toHaveValue(
      /Hello Researcher/,
    );
    expect(state.creations[0]).toMatchObject({
      name: "Researcher",
      sharing,
      brief,
    });
    expect(state.runs).toBe(0);
    expect(state.executionStarts).toEqual([]);
  });
