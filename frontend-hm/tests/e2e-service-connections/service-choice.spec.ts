import { expect, test, type Page } from "@playwright/test";

import { agent, setupAgents } from "../e2e-real-backend/utils/compose-agents";

const fixtureURL = `http://127.0.0.1:${process.env.SERVICE_CHOICE_FIXTURE_PORT ?? "3916"}`;

interface Rows {
  connections: { granted: boolean; choice: string | null }[];
}

/** The page is made up, and its requests for the person's own connections go to the product's routes as they are. */
async function open(page: Page) {
  const { synth, service } = (await (
    await page.request.get(fixtureURL + "/health")
  ).json()) as { synth: string; service: string };
  const state = await setupAgents(page, { instance: agent({ id: synth }) });
  state.feature.agent_instances!.connections = true;
  await page.route(`**/api/agent-instances/${synth}/connections`, (route) =>
    route.fulfill({ json: { connections: [] } }),
  );
  const path = `/api/agent-instances/${synth}/my-connections`;
  const signedIn = {
    cookie: "access_token=fixture; csrf_token=fixture",
    "x-csrf-token": "fixture",
  };
  await page.route(`**${path}**`, async (route) => {
    const request = route.request();
    const response = await route.fetch({
      url: fixtureURL + new URL(request.url()).pathname,
      headers: { ...(await request.allHeaders()), ...signedIn },
    });
    await route.fulfill({ response });
  });
  const off = await page.request.delete(`${fixtureURL}${path}/${service}`, {
    headers: signedIn,
  });
  expect(off.status()).toBe(204);
  await page.goto(
    `/workspace/instances?instance=${synth}&tab=settings&section=my-connections`,
  );
  return async () => {
    const read = await page.request.get(fixtureURL + path, {
      headers: signedIn,
    });
    return ((await read.json()) as Rows).connections[0]!;
  };
}

test("what a synth may do with a person's account is saved, and read back", async ({
  page,
}) => {
  const saved = await open(page);
  const section = page.getByRole("region", { name: "Your connections" });
  const control = section.getByRole("switch");
  await expect(control).not.toBeChecked();
  await control.press("Space");
  await expect(section.getByRole("listitem")).toContainText("Limited · ");
  expect(await saved()).toMatchObject({ granted: true, choice: "without" });

  const link = section.getByRole("button", { name: /^Change what it may do/ });
  const window = page.getByRole("dialog");
  for (const [name, choice] of [
    ["Everything", "with"],
    ["Limited", "without"],
  ] as const) {
    await link.click();
    await window.getByRole("radio", { name }).check();
    await window.getByRole("button", { name: "Save" }).click();
    await expect(window).toHaveCount(0);
    await expect(section.getByRole("listitem")).toContainText(name + " · ");
    expect(await saved()).toMatchObject({ granted: true, choice });
  }
});
