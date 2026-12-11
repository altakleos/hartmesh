import { writeFile } from "node:fs/promises";
import { join } from "node:path";

import { expect, test } from "@playwright/test";

import { dismissSavedOffer, savedOffer } from "../e2e/utils/connection-offer";
import { mockLangGraphAPI, type MockThread } from "../e2e/utils/mock-api";

import { browserProfiles, fixtureURL, routeApproval } from "./provider";

test("Saved chat dismisses one service offer and returns to the other after sign-in", async ({
  page,
  request,
  baseURL,
}) => {
  const fixture = await browserProfiles(request);
  const profile = fixture.profiles[fixture.suggestion]!;
  async function createSavedChat() {
    const created = await request.post(fixtureURL + "/fixture/chats");
    expect(created.status()).toBe(201);
    const { thread_id } = (await created.json()) as { thread_id: string };
    const saved = await request.get(fixtureURL + "/fixture/chats/" + thread_id);
    expect(saved.status()).toBe(200);
    return (await saved.json()) as MockThread;
  }

  const dismissed = await createSavedChat();
  const accepted = await createSavedChat();
  mockLangGraphAPI(page, { threads: [dismissed, accepted] });
  await routeApproval(page, request, baseURL!);
  await page.goto("/workspace/chats/" + dismissed.thread_id);
  await dismissSavedOffer(page, profile.name);

  const path = "/workspace/chats/" + accepted.thread_id;
  const probe =
    fixtureURL + "/fixture/chats/" + accepted.thread_id + "/eligible";
  await page.goto(path);
  await expect(savedOffer(page, profile.name)).toBeVisible();
  expect(await (await request.post(probe)).json()).toEqual({ eligible: true });
  const start = page.waitForRequest(`**/api/connections/${profile.id}/sign-in`);
  const finished = page.waitForResponse("**/api/connections?returned=1");
  await savedOffer(page, profile.name)
    .getByRole("button", { name: "Connect", exact: true })
    .click();
  expect((await start).postDataJSON()).toEqual({
    scope: "personal",
    return_to: path,
  });
  const received = (await (await finished).json()) as { returned: unknown };
  expect(received.returned).toMatchObject({
    service_id: profile.id,
    scope: "personal",
    outcome: "connected",
  });
  const connected = page.getByText(
    `${profile.name} is connected. Ask again to use it.`,
    {
      exact: true,
    },
  );
  await expect(connected).toBeVisible();
  await expect(page).toHaveURL(baseURL + path);
  await page.reload();
  await expect(connected).toBeVisible();
  await expect(savedOffer(page, profile.name)).toHaveCount(0);
  expect(await (await request.post(probe)).json()).toEqual({ eligible: false });
  expect(
    (
      await request.delete(
        fixtureURL + `/api/connections/${profile.id}?scope=personal`,
      )
    ).status(),
  ).toBe(200);

  const directory = process.env.CONNECTION_CANDIDATE_EVIDENCE;
  if (directory) {
    await writeFile(
      join(directory, "suggestion.json"),
      JSON.stringify({
        service: profile.id,
        scope: "personal",
        dismissed: true,
        returned_to_chat: true,
        eligible_after_connect: false,
      }),
    );
  }
});
