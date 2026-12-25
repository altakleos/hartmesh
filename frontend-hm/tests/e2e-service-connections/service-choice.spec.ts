import { expect, test, type Page } from "@playwright/test";

import { agent, setupAgents } from "../e2e-real-backend/utils/compose-agents";

const fixtureURL = `http://127.0.0.1:${process.env.SERVICE_CHOICE_FIXTURE_PORT ?? "3916"}`;

interface Saved {
  id?: string;
  granted?: boolean;
  given?: boolean;
  choice: string | null;
}

/** The page is made up, and its requests for the synth's connections go to the product's routes as they are. */
async function open(
  page: Page,
  section: "connections" | "my-connections",
  heading: string,
) {
  const { synth, service } = (await (
    await page.request.get(fixtureURL + "/health")
  ).json()) as { synth: string; service: string };
  const state = await setupAgents(page, { instance: agent({ id: synth }) });
  state.feature.agent_instances!.connections = true;
  const signedIn = {
    cookie: "access_token=fixture; csrf_token=fixture",
    "x-csrf-token": "fixture",
  };
  for (const path of ["connections", "my-connections"])
    await page.route(
      new RegExp(`/api/agent-instances/${synth}/${path}(/|$)`),
      async (route) => {
        const request = route.request();
        const response = await route.fetch({
          url: fixtureURL + new URL(request.url()).pathname,
          headers: { ...(await request.allHeaders()), ...signedIn },
        });
        await route.fulfill({ response });
      },
    );
  const url = `${fixtureURL}/api/agent-instances/${synth}/${section}`;
  const saved = async () => {
    const read = await page.request.get(url, { headers: signedIn });
    return ((await read.json()) as { connections: Saved[] }).connections[0]!;
  };
  const off = await page.request.delete(
    `${url}/${(await saved()).id ?? service}`,
    { headers: signedIn },
  );
  expect(off.status()).toBe(204);
  await page.goto(
    `/workspace/instances?instance=${synth}&tab=settings&section=${section}`,
  );
  const list = page.getByRole("region", { name: heading });
  return { row: list.getByRole("listitem").first(), saved };
}

test("what a synth may do with a person's account is saved, and read back", async ({
  page,
}) => {
  const { row, saved } = await open(page, "my-connections", "Your connections");
  await expect(row.getByRole("switch")).not.toBeChecked();
  await row.getByRole("switch").press("Space");
  await expect(row).toContainText("Limited · ");
  expect(await saved()).toMatchObject({ granted: true, choice: "without" });
  await change(page, row, saved, [
    ["Everything", "with"],
    ["Limited", "without"],
  ]);
});

test("what a synth may do with the company's account is saved with its switch, and changed", async ({
  page,
}) => {
  const { row, saved } = await open(page, "connections", "Company connections");
  await expect(row.getByRole("switch")).not.toBeChecked();
  await row.getByRole("switch").press("Space");
  const question = page.getByRole("dialog");
  await expect(question.getByRole("radio", { name: "Limited" })).toBeChecked();
  await question.getByRole("radio", { name: "Everything" }).check();
  await question.getByRole("button", { name: "Switch on" }).click();
  await expect(row.getByRole("switch")).toBeChecked();
  await expect(row).toContainText("Everything");
  expect(await saved()).toMatchObject({ given: true, choice: "with" });
  await change(page, row, saved, [
    ["Limited", "without"],
    ["Everything", "with"],
  ]);
});

async function change(
  page: Page,
  row: Awaited<ReturnType<typeof open>>["row"],
  saved: () => Promise<Saved>,
  choices: [name: string, choice: string][],
) {
  const link = row.getByRole("button", { name: /^Change what it may do/ });
  const window = page.getByRole("dialog");
  for (const [name, choice] of choices) {
    await link.click();
    await window.getByRole("radio", { name }).check();
    await window.getByRole("button", { name: "Save" }).click();
    await expect(window).toHaveCount(0);
    await expect(row).toContainText(name);
    expect(await saved()).toMatchObject({ choice });
  }
}
