import { expect, test } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";
import { inputRequest } from "../fixtures/attention";

import { MOCK_THREAD_ID, setupAgents } from "./utils/compose-agents";

test("the chat is read-only and the synth is gone from the list, Recent chats and Attention counts", async ({
  page,
}) => {
  const state = await setupAgents(page);
  state.humanInputs = [
    inputRequest({ id: "e".repeat(32), instance_id: state.instance.id }),
  ];
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByRole("textbox").first()).toBeEnabled();
  await expect(
    page.getByRole("link", { name: /Attention/ }).locator("[title]"),
  ).toHaveAttribute("title", "1 waiting for your reply");
  await expect(
    page.getByRole("link", { name: /Guide discussion/ }),
  ).toBeVisible();
  state.withdrawn = true;
  await page.reload();
  await expect(
    page.getByText(enUS.synths.conversation.unavailable, { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("textbox").first()).toBeDisabled();
  await page.goto("/workspace/synths");
  await expect(
    page.getByText(enUS.synths.list.mineEmpty, { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: /Researcher/ })).toHaveCount(0);
  await expect(
    page.getByRole("link", { name: /Guide discussion/ }),
  ).toHaveCount(0);
  const attention = page.getByRole("link", { name: "Attention", exact: true });
  await expect(attention).toBeVisible();
  await expect(attention.locator("[title]")).toHaveCount(0);
});
