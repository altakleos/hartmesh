import { expect, test } from "@playwright/test";

import { providerOnly } from "../fixtures/ai-models";

import { mockAIModels } from "./utils/ai-models";
import { mockLangGraphAPI } from "./utils/mock-api";

test("adding, replacing and removing a web search credential @phone", async ({
  page,
}) => {
  mockLangGraphAPI(page, { threads: [] });
  const search = { provider: "tavily", kind: "tools" as const, source: "none" };
  await mockAIModels(page, { read: providerOnly(), search: [search] });
  const writes: string[] = [];
  await page.route("**/api/provider-keys/tavily", (route) => {
    const request = route.request();
    if (request.method() === "PUT") {
      writes.push((request.postDataJSON() as { key: string }).key);
      search.source = "product";
    } else {
      expect(request.method()).toBe("DELETE");
      search.source = "none";
      writes.push("removed");
    }
    return route.fulfill({ json: { provider: search } });
  });
  await page.goto("/workspace/chats/new?settings=aiModels");
  const dialog = page.locator("[role=dialog].settings-navigation");
  await dialog.locator('[data-lead="search"]').click();
  const item = dialog.getByTestId("provider-key-tavily");
  const button = (name: string) =>
    item.getByRole("button", { name, exact: true });
  for (const [action, value] of [
    ["Add key", "sample-one"],
    ["Replace key", "sample-two"],
  ] as const) {
    await button(action).click();
    await item.getByLabel("Tavily key").fill(value);
    await expect(button("Test key")).toHaveCount(0);
    await button("Save key").click();
    await expect(item).toContainText("Your key");
    await expect(button("Replace key")).toBeEnabled();
  }
  page.once("dialog", (message) => message.accept());
  await button("Remove").click();
  await expect(button("Add key")).toBeEnabled();
  await expect(item).toContainText("No key");
  expect(writes).toEqual(["sample-one", "sample-two", "removed"]);
});
