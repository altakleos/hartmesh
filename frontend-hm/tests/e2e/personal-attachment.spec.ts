import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

import { mockLangGraphAPI } from "./utils/mock-api";

async function press(target: Locator) {
  const page = target.page();
  const touch = test.info().project.use.hasTouch;
  await expect(target).toBeVisible();
  const location = await target.evaluate(async (element) => {
    let prior = "";
    let stable = 0;
    let x = 0;
    let y = 0;
    for (let frame = 0; frame < 90 && stable < 15; frame += 1) {
      await new Promise(requestAnimationFrame);
      const { left, top, width, height } = element.getBoundingClientRect();
      const next = [left, top, width, height].join(",");
      stable = next === prior ? stable + 1 : 0;
      prior = next;
      x = left + width / 2;
      y = top + height / 2;
    }
    return {
      x,
      y,
      hit: stable >= 15 && element.contains(document.elementFromPoint(x, y)),
    };
  });
  expect(location.hit).toBe(true);
  if (touch) await page.touchscreen.tap(location.x, location.y);
  else await page.mouse.click(location.x, location.y);
  return location;
}

async function chat(page: Page, enabled = true) {
  const path = "Orders/Summer/Estimate.pdf";
  const files = [
    {
      path,
      name: "Estimate.pdf",
      size: 3584,
      modified: 1730000000,
      virtual_path: "/mnt/user-data/files/" + path,
      url: "/api/files/" + path,
    },
  ];
  mockLangGraphAPI(page, { threads: [], files });
  await page.route("**/api/features", (r) =>
    r.fulfill({
      json: {
        file_browser: {
          versions: [1],
          storage_mode: "ordinary",
          operations: {
            personal: enabled ? ["select"] : [],
            shared: [],
            agent: [],
          },
        },
        agent_instances: { enabled: false },
        storage_spaces: {
          enabled: false,
          state: "off",
          reason: null,
          own: "ready",
          user_spaces: false,
        },
      },
    }),
  );
  await page.route("**/api/files", (r) =>
    r.fulfill({ json: { files, count: 1, truncated: false } }),
  );
  await page.goto("/workspace/chats/new");
  const attach = page.getByTestId("add-attachments-button");
  await press(attach);
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await expect(button("From a conversation")).toBeVisible();
  return { button, attach, path };
}

test("the attachment picker follows personal file availability @phone", async ({
  page,
}) => {
  const { button } = await chat(page, false);
  await expect(button("From My files")).toHaveCount(0);
});

test("Back leaves one folder and closing returns to Attach @phone", async ({
  page,
}) => {
  const { button, attach } = await chat(page);
  await expect(button("From My files")).toBeVisible();
  await press(button("From My files"));
  await press(button("Orders"));
  await press(button("Summer"));
  await expect(page.getByRole("heading", { name: "Summer" })).toBeVisible();
  await expect(page.getByText("My files › Orders › Summer")).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("heading", { name: "Orders" })).toBeVisible();
  await page.goBack();
  await expect(
    page.getByRole("heading", { name: "From My files" }),
  ).toBeVisible();
  await press(button("Orders"));
  await press(button("Summer"));
  await press(
    page
      .getByRole("dialog")
      .getByRole("button", { name: "Close", exact: true }),
  );
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(attach).toBeFocused();
});

for (const send of [true, false]) {
  test(`a copy from personal files can be ${send ? "sent" : "removed"} @phone`, async ({
    page,
  }) => {
    const { button, path } = await chat(page);
    const copies: unknown[] = [];
    await page.route("**/api/threads/*/uploads/from-conversation", (r) => {
      copies.push(r.request().postDataJSON());
      return r.fulfill({
        json: {
          filename: "Estimate.pdf",
          virtual_path: "/mnt/user-data/uploads/Estimate.pdf",
          sha256: "b".repeat(64),
          size: 3584,
        },
      });
    });
    const messages: unknown[] = [];
    await page.route("**/api/langgraph/threads/*/runs/stream", (r) => {
      messages.push(r.request().postDataJSON());
      return r.fulfill({ status: 422, json: { detail: "Unavailable" } });
    });
    await press(button("From My files"));
    await press(button("Orders"));
    await press(button("Summer"));
    await press(button("Estimate.pdf"));
    await expect(page.getByRole("dialog")).toHaveCount(0);
    const field = page.locator('textarea[name="message"]');
    await expect(field).toBeFocused();
    expect(copies).toEqual([
      { source: { kind: "my_file", path }, create_destination: true },
    ]);
    const remove = button("Remove Estimate.pdf");
    await expect(remove).toBeVisible();
    if (!send) {
      await press(remove);
      await expect(remove).toHaveCount(0);
      expect(messages).toHaveLength(0);
      return;
    }
    await field.fill("Review this estimate");
    await page.keyboard.press("Enter");
    await expect.poll(() => messages.length).toBe(1);
    expect(JSON.stringify(messages[0])).toContain(
      "/mnt/user-data/uploads/Estimate.pdf",
    );
    expect(JSON.stringify(messages[0])).not.toContain(path);
  });
}

test("giving a personal file to a synth asks first and cancel copies nothing @phone", async ({
  page,
}) => {
  await setupAgents(page);
  const path = "Costs.txt";
  await page.route("**/api/files", (r) =>
    r.fulfill({
      json: {
        files: [
          {
            path,
            name: path,
            modified: 1730000000,
            size: 88,
            url: "/api/files/" + path,
            virtual_path: "/mnt/user-data/files/" + path,
          },
        ],
        count: 1,
        truncated: false,
      },
    }),
  );
  const writes: unknown[] = [];
  await page.route("**/files/from-conversation?**", (r) => {
    writes.push(r.request().postDataJSON());
    return r.fulfill({ status: 403, json: {} });
  });
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  await press(page.getByTestId("add-attachments-button"));
  await press(page.getByRole("button", { name: "From My files", exact: true }));
  await press(page.getByRole("button", { name: path, exact: true }));
  await expect(
    page.getByRole("heading", { name: "Give this file to Researcher?" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Give the file" }),
  ).toBeVisible();
  await press(page.getByRole("button", { name: "Cancel" }));
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(writes).toEqual([]);
  await expect(
    page.getByRole("button", { name: "Remove Costs.txt" }),
  ).toHaveCount(0);
});
