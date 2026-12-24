import { expect, test, type Locator, type Page } from "@playwright/test";

import { pressConfirm } from "../e2e/utils/pressable-target";

const PASSWORD = "local-test-password-123456";
const PEOPLE = "/workspace/chats/new?settings=people";

const button = (scope: Page | Locator, name: string) =>
  scope.getByRole("button", { name, exact: true });

test("an administrator adds, turns off and on, and deletes a person through the Gateway", async ({
  page,
  context,
  browser,
  baseURL,
}) => {
  // A retry shares the same isolated Gateway and finds the administrator.
  const email = "people-owner@example.com";
  const first = await context.request.post("/api/v1/auth/initialize", {
    data: { email, password: PASSWORD },
  });
  if (first.status() !== 201) {
    const signedIn = await context.request.post("/api/v1/auth/login/local", {
      form: { username: email, password: PASSWORD },
    });
    expect(signedIn.status(), await signedIn.text()).toBe(200);
  }
  const name = `Casey ${Date.now()}`;
  const casey = `${name.replace(" ", "-").toLowerCase()}@example.com`;

  await page.goto(PEOPLE);
  await button(page, "Add a person").click();
  await page.getByLabel("Their email address").fill(casey);
  await page.keyboard.press("Tab");
  await page.keyboard.type(name);
  await page.keyboard.press("Enter");
  const message = page.getByText("Hi Casey,");
  await expect(message).toContainText("/start#");
  const path = /\/start#\S+/.exec((await message.textContent()) ?? "")![0];
  await button(page, "Done").click();
  await expect(button(page, `New link for ${name}`)).toBeVisible();

  const theirs = await browser.newContext({ baseURL });
  const start = await theirs.newPage();
  await start.goto(path);
  await start.getByLabel("Choose a password").first().fill(PASSWORD);
  await button(start, "Save and sign in").click();
  await expect(start.getByPlaceholder("Type your message")).toBeVisible();
  const me = async () => (await theirs.request.get("/api/v1/auth/me")).status();
  expect(await me()).toBe(200);

  await page.goto(PEOPLE);
  await button(page, `Details: ${name}`).click();
  await button(page, "Make administrator").click();
  await page.getByLabel("Your own password").fill(PASSWORD);
  await pressConfirm(
    page,
    page
      .getByRole("dialog", { name: `Make ${name} an administrator?` })
      .getByRole("button", { name: "Make administrator" }),
  );
  await expect(page.getByText(/^Administrator, made by you, /)).toBeVisible();
  await start.goto(PEOPLE);
  await expect(button(start, "Add a person")).toBeVisible();
  await button(page, "No longer an administrator").click();
  await page.getByLabel("Your own password").fill(PASSWORD);
  await pressConfirm(
    page,
    page
      .getByRole("dialog", { name: `${name}: no longer an administrator?` })
      .getByRole("button", { name: "No longer an administrator" }),
  );
  await expect(button(page, "Make administrator")).toBeVisible();
  await start.goto(PEOPLE);
  await expect(start.getByRole("dialog")).toBeVisible();
  await expect(button(start, "Add a person")).toHaveCount(0);
  expect(await me()).toBe(200);

  await button(page, "Turn off account").click();
  await pressConfirm(page, button(page, "Turn off"));
  await expect(page.getByText("Turned off by you")).toBeVisible();
  expect(await me()).toBe(401);

  await button(page, "Turn on again").click();
  await expect(button(page, "Turn off account")).toBeVisible();
  const again = await theirs.request.post("/api/v1/auth/login/local", {
    form: { username: casey, password: PASSWORD },
  });
  expect(again.status()).toBe(200);
  const nothing = await theirs.request.get("/api/v1/auth/returned-work");
  expect(await nothing.json()).toEqual({ returned: null });

  await button(page, "Turn off account").click();
  await pressConfirm(page, button(page, "Turn off"));
  await expect(page.getByText("Turned off by you")).toBeVisible();
  await button(page, "Delete account").click();
  await pressConfirm(page, button(page, "Delete account and files"));
  await expect(
    page.getByText(`The account and files of ${name} are deleted.`),
  ).toBeVisible();
  await page.reload();
  await expect(button(page, "Add a person")).toBeVisible();
  await expect(button(page, `Details: ${name}`)).toHaveCount(0);
  expect(await me()).toBe(401);
  await theirs.close();
});
