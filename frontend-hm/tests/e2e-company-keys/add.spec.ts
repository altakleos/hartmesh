import { expect, test } from "@playwright/test";

import { mockLangGraphAPI } from "../e2e/utils/mock-api";

test("the selected models persist through the Gateway", async ({
  context,
  page,
}) => {
  const admin = await context.request.post("/api/v1/auth/initialize", {
    data: { email: "admin@example.com", password: "Demo-Only-Model-Pass92!" },
  });
  expect(admin.status()).toBe(201);
  mockLangGraphAPI(page, { threads: [] });
  // Use the account that owns the Gateway's extension descriptors.
  await page.unroute("**/api/v1/auth/me");
  const warnings: string[] = [];
  page.on("console", (message) => {
    const text = message.text();
    if (
      /key.*spread into JSX|descriptor belongs to another account/i.test(text)
    )
      warnings.push(text);
  });
  const connections = page.waitForResponse("**/api/connections");
  await page.goto("/workspace/chats/new?settings=aiModels");
  expect.soft((await connections).status()).toBe(200);
  const panel = page.locator("[role=dialog].settings-navigation");
  const press = (name: string | RegExp) =>
    panel.getByRole("button", { name, exact: true }).click();
  await press(/Your company's own keys/);
  await press("Add a key");
  await press("Relayco");
  await panel
    .locator('input[type="password"]')
    .fill("sample-token-for-testing-XQ51");
  await press("Check the key");
  await panel.getByRole("checkbox", { name: "Blue" }).check();
  await panel.getByRole("checkbox", { name: "Amber" }).check();
  await press("Add 2 models");
  await expect(panel.getByText(/ends in XQ51/)).toBeVisible();
  await press("Back to AI models");
  for (const name of ["Blue", "Amber"])
    await expect(panel.getByRole("switch", { name })).toBeVisible();
  const saved = await context.request.get("/api/company-model-keys");
  expect(await saved.json()).toMatchObject({
    keys: [
      { provider: "relayco", models: ["blue", "amber"], last_four: "XQ51" },
    ],
  });
  const probes = await context.request.get(
    "http://127.0.0.1:" +
      (process.env.MODEL_FIXTURE_PORT ?? "3923") +
      "/fixture",
  );
  expect(await probes.json()).toEqual({ blue: 1, amber: 1 });
  await press(/Your company's own keys/);
  await press(/Relayco key ending in XQ51/);
  const submit = async (value: string) => {
    await press("Replace key");
    await panel.locator('input[type="password"]').fill(value);
    await press("Replace");
  };
  await submit("sample-token-for-testing-RQ91");
  await expect(panel.getByText(/ends in RQ91/)).toBeVisible();
  await submit("sample-token-for-testing-blue-only");
  await expect(panel.getByText(/Amber can't be used/)).toBeVisible();
  const inventory = async () =>
    (await context.request.get("/api/company-model-keys")).json();
  expect(await inventory()).toMatchObject({
    keys: [{ models: ["blue", "amber"], last_four: "RQ91" }],
  });
  await press("Use the new key");
  await expect(panel.getByText(/ends in only/)).toBeVisible();
  expect(await inventory()).toMatchObject({
    keys: [{ models: ["blue"], last_four: "only" }],
  });
  expect(warnings).toEqual([]);
});
