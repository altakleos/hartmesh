import { expect, test, type Page, type Locator } from "@playwright/test";

import { refreshAccount } from "../e2e-real-backend/utils/compose-agents";
import { synthDetail } from "../fixtures/synth";

import { prepareAttention } from "./utils/attention";

const put = "**/home/operations/content?*";
const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });
const add = (page: Page) => button(page, "Add a file");
const device = (page: Page) =>
  page.getByRole("button", { name: /^From this (phone|computer)/ });
const save = (page: Page) => button(page, "Save only");
async function enter(page: Page, control: Locator, key = "Enter") {
  await control.evaluate((e: HTMLElement) => e.focus({ preventScroll: true }));
  await expect(control).toBeFocused();
  await page.keyboard.press(key);
}
async function tabTo(page: Page, control: Locator) {
  await page.keyboard.press(process.platform === "darwin" ? "Alt+Tab" : "Tab");
  await expect(control).toBeFocused();
}
async function choose(page: Page, name = "manifest.jpg") {
  await enter(page, add(page));
  const chooser = page.waitForEvent("filechooser");
  await enter(page, device(page));
  await (
    await chooser
  ).setFiles({ name, mimeType: "image/jpeg", buffer: Buffer.from("cargo") });
  await expect(add(page)).toBeFocused();
}
function barrier() {
  let release!: () => void;
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { wait, release };
}
async function question(
  page: Page,
  options: {
    paused?: boolean;
    hold?: boolean;
    private?: boolean;
    name?: string;
    member?: boolean;
  } = {},
) {
  const data = await prepareAttention(page, 1);
  data.paused = !!options.hold;
  const row = data.rows[0]!;
  if (options.member)
    await page.route("**/api/v1/auth/me", (r) =>
      r.fulfill({
        json: {
          id: "default",
          email: "member@example.org",
          system_role: "user",
          permissions: ["agents:read", "agents:write", "runs:create"],
        },
      }),
    );
  await page.route("**/api/agent-instances/" + row.instance_id, (r) =>
    r.fulfill({
      json: synthDetail({
        id: row.instance_id,
        name: options.name ?? row.instance_name,
        status: options.paused ? "suspended" : "active",
        sharing: options.private ? "private" : "shared",
        home_id: "3".repeat(32),
        owner_id: "default",
      }),
    }),
  );
  await page.route("**/api/file-browser/v1/agents/*/folder?*", (r) =>
    r.fulfill({
      json: {
        files: [
          {
            kind: "file",
            name: "list.txt",
            path: "list.txt",
            accessible: true,
          },
        ],
        truncated: false,
      },
    }),
  );
  const uploads: string[] = [];
  await page.route(put, (r) => {
    expect(r.request().method()).toBe("PUT");
    const path = new URL(r.request().url()).searchParams.get("path")!;
    uploads.push(path);
    return r.fulfill({
      json: { path, size: 5, sha256: "8".repeat(64), deduplicated: false },
    });
  });
  await page.goto("/workspace/attention?request=" + row.id);
  await expect(add(page)).toBeVisible();
  if (options.member) {
    await refreshAccount(page);
    await expect(
      page.getByText("Synths are paused.", { exact: true }).first(),
    ).toBeAttached();
  }
  return { ...data, uploads };
}

test("file origins wrap, return to the trigger and open a single unrestricted chooser @phone", async ({
  page,
}) => {
  for (const privateSynth of [false, true]) {
    const name = "A".repeat(79);
    await question(page, { private: privateSynth, name });
    for (const width of [320, 360, 375, 640, 768, 1280]) {
      await page.setViewportSize({ width, height: width === 640 ? 400 : 640 });
      await expect(add(page)).toHaveAttribute(
        "data-slot",
        width < 768 ? "sheet-trigger" : "dialog-trigger",
      );
      await enter(page, add(page));
      const sheet = page.getByRole("dialog", { name: "Add a file" });
      await expect(sheet).toBeVisible();
      if (width >= 768) {
        await expect
          .poll(() =>
            sheet.evaluate((element) => {
              const box = element.getBoundingClientRect();
              return Math.max(
                Math.abs(box.left + box.width / 2 - window.innerWidth / 2),
                Math.abs(box.top + box.height / 2 - window.innerHeight / 2),
              );
            }),
          )
          .toBeLessThan(2);
      }
      await expect(device(page)).toHaveAccessibleName(
        "From this " +
          (width < 768 ? "phone" : "computer") +
          " It is saved in this synth’s files" +
          (privateSynth
            ? ""
            : ", where everyone it is shared with can open it"),
      );
      const library = button(page, "From " + name + "’s files");
      await expect(library).toBeVisible();
      await expect(sheet.locator("input[type=file]")).toHaveCount(1);
      const input = sheet.locator("input");
      for (const attr of ["multiple", "accept", "capture"])
        expect(await input.getAttribute(attr)).toBeNull();
      for (const el of [device(page), library]) {
        expect(
          await el.evaluate(
            (e) =>
              e.scrollWidth <= e.clientWidth &&
              e.getBoundingClientRect().height >= 44,
          ),
        ).toBe(true);
      }
      await page.keyboard.press("Escape");
      await expect(add(page)).toBeFocused();
    }
  }
  await enter(page, add(page));
  const chooser = page.waitForEvent("filechooser");
  await enter(page, device(page), "Space");
  const input = (await chooser).element();
  await input.dispatchEvent("cancel");
  await expect(add(page)).toBeFocused();
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("a pending save sends exactly the returned name once after upload @phone", async ({
  page,
}) => {
  const data = await question(page);
  const gate = barrier();
  const calls: string[] = [];
  await page.route(put, async (r) => {
    calls.push(new URL(r.request().url()).searchParams.get("path")!);
    await gate.wait;
    await r.fulfill({ json: { path: "manifest (2).jpg" } });
  });
  await choose(page);
  await expect(page.getByText(/Uploading… \d+%/)).toBeVisible();
  await enter(page, save(page));
  await expect(page.locator('button[aria-busy="true"]')).toBeDisabled();
  expect(data.replies).toHaveLength(0);
  gate.release();
  await expect.poll(() => data.replies.length).toBe(1);
  expect(data.replies[0]!.sources).toEqual([
    {
      kind: "space_file",
      space_id: "3".repeat(32),
      path: "library/manifest (2).jpg",
    },
  ]);
  expect(calls).toEqual(["manifest.jpg"]);
  await expect(page.getByText("Type an answer or add a file.")).toHaveCount(0);
});

test("a failed upload stops a queued answer and retry gives one removable chip @phone", async ({
  page,
}) => {
  const data = await question(page);
  const gate = barrier();
  await page.route(
    put,
    async (r) => {
      await gate.wait;
      await r.fulfill({ status: 503, json: { reason: "file-write-failed" } });
    },
    { times: 1 },
  );
  await choose(page);
  await enter(page, save(page));
  gate.release();
  const error = page.getByText("manifest.jpg could not be saved. Try again.");
  await expect(error).toBeVisible();
  const failed = page.locator("[data-upload-error]");
  await expect(failed).toBeFocused();
  await enter(page, save(page));
  await expect(failed).toBeFocused();
  expect(data.replies).toHaveLength(0);
  await tabTo(page, button(page, "Try again"));
  await tabTo(page, button(page, "Remove manifest.jpg"));
  await enter(page, button(page, "Try again"));
  await expect(error).toHaveCount(0);
  await expect(
    page.getByRole("status").filter({ hasText: "Saved in" }),
  ).toBeAttached();
  await enter(page, button(page, "Remove manifest.jpg"));
  await expect(add(page)).toBeFocused();
  expect(data.uploads).toEqual(["manifest.jpg"]);
});

test("a file that is too large never leaves the device @phone", async ({
  page,
}) => {
  const data = await question(page);
  await enter(page, add(page));
  await page
    .locator('input[type="file"]')
    .evaluate((input: HTMLInputElement) => {
      const transfer = new DataTransfer();
      const file = new File(["a"], "bulk.dat");
      Object.defineProperty(file, "size", { value: 64 * 1024 * 1024 + 1 });
      transfer.items.add(file);
      input.files = transfer.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });
  await expect(
    page.getByText("bulk.dat is larger than 64 MiB, the most one file can be."),
  ).toBeVisible();
  await expect(button(page, "Try again")).toHaveCount(0);
  expect(data.uploads).toHaveLength(0);
});

test("an unknown result is checked without repeating the upload @phone", async ({
  page,
}) => {
  await question(page);
  const gate = barrier();
  let puts = 0;
  await page.route("**/home/operations/*", async (r) => {
    if (r.request().method() === "PUT") {
      puts++;
      return r.abort();
    }
    await gate.wait;
    return r.fulfill({
      json: { status: "complete", file: { path: "manifest (2).jpg" } },
    });
  });
  await choose(page);
  await expect(
    page.getByText(/did not answer.*manifest.jpg.*Checking again/),
  ).toBeVisible();
  const check = button(page, "Check again");
  await check.evaluate((e: HTMLElement) => e.focus({ preventScroll: true }));
  await expect(check).toBeFocused();
  await tabTo(page, button(page, "Remove manifest.jpg"));
  await enter(page, check);
  gate.release();
  await expect(
    page.getByRole("status").filter({ hasText: "Saved as manifest (2).jpg" }),
  ).toHaveCount(1);
  await expect(button(page, "Remove manifest (2).jpg")).toBeVisible();
  expect(puts).toBe(1);
});

for (const mode of ["suspended", "admin", "member"] as const)
  test(
    "library files stay usable during a pause for " + mode + " @phone",
    async ({ page }) => {
      const data = await question(page, {
        paused: mode === "suspended",
        hold: mode !== "suspended",
        member: mode === "member",
      });
      const library = button(page, "From Freight clerk’s files");
      await enter(page, add(page));
      const deviceRow = device(page);
      await expect(deviceRow).toHaveAttribute("aria-disabled", "true");
      await expect(deviceRow).toHaveAccessibleName(
        /From this (computer|phone) (Synths are paused|Freight clerk is paused)/,
      );
      await expect(deviceRow).toContainText(
        mode === "suspended"
          ? "Freight clerk is paused, so nobody can change its files. Resume it on the Settings tab."
          : mode === "member"
            ? "Synths are paused."
            : "Synths are paused by your service provider.",
      );
      let opened = false;
      page.on("filechooser", () => {
        opened = true;
      });
      await enter(page, deviceRow);
      await tabTo(page, library);
      expect(opened).toBe(false);
      await page.keyboard.press("Enter");
      await enter(page, button(page, "Back"));
      await expect(library).toBeFocused();
      await page.keyboard.press("Space");
      await enter(page, button(page, "list.txt"));
      await expect(add(page)).toBeFocused();
      await enter(page, button(page, "Save answer"));
      await expect.poll(() => data.replies.length).toBe(1);
      expect(data.replies[0]!.sources).toEqual([
        {
          kind: "space_file",
          space_id: "3".repeat(32),
          path: "library/list.txt",
        },
      ]);
      expect(data.uploads).toEqual([]);
    },
  );

test("removing an upload aborts it and a removed chip sends no source @phone", async ({
  page,
}) => {
  const data = await question(page);
  const gate = barrier();
  await page.route(
    put,
    async (r) => {
      await gate.wait;
      await r.fulfill({ json: { path: "discard.txt" } });
    },
    { times: 1 },
  );
  const stopped = page.waitForEvent(
    "requestfailed",
    (r) => r.method() === "PUT",
  );
  await choose(page, "discard.txt");
  await enter(page, button(page, "Remove discard.txt"));
  await expect(add(page)).toBeFocused();
  gate.release();
  await stopped;
  await choose(page, "other.txt");
  await expect(
    page.getByRole("status").filter({ hasText: "Saved in" }),
  ).toHaveCount(1);
  await enter(page, button(page, "Remove other.txt"));
  await expect(add(page)).toBeFocused();
  await page
    .getByRole("textbox", { name: "Your answer" })
    .fill("Send this alone");
  await enter(page, save(page));
  await expect.poll(() => data.replies.length).toBe(1);
  expect(data.replies[0]!.sources).toEqual([]);
  expect(data.uploads).toEqual(["other.txt"]);
});

test("a retry of the answer uses its captured receipt and never uploads again @phone", async ({
  page,
}) => {
  const data = await question(page);
  const bodies: unknown[] = [];
  await page.route("**/responses", (r) => {
    if (r.request().method() !== "POST") return r.fallback();
    bodies.push(r.request().postDataJSON());
    if (bodies.length === 1) return r.abort();
    return r.fallback();
  });
  await choose(page);
  await enter(page, save(page));
  await expect(
    page.getByText(/It is not confirmed that your answer/),
  ).toBeVisible();
  await expect(button(page, "Remove manifest.jpg")).toBeDisabled();
  await enter(page, button(page, "Try again"));
  await expect.poll(() => data.replies.length).toBe(1);
  expect(bodies).toHaveLength(2);
  expect(bodies[1]).toEqual(bodies[0]);
  expect(data.uploads).toEqual(["manifest.jpg"]);
});

test("full storage and a refused answer keep their files visible @phone", async ({
  page,
}) => {
  await question(page);
  await page.route(
    put,
    (r) => r.fulfill({ status: 409, json: { reason: "files-full" } }),
    { times: 1 },
  );
  await choose(page);
  await expect(
    page.getByText(
      "Freight clerk's files are full, so nothing new can start. To make room, delete files on Freight clerk's Files tab, or delete a conversation only you are in.",
    ),
  ).toBeVisible();
  await expect(button(page, "Try again")).toHaveCount(0);
  await enter(page, button(page, "Remove manifest.jpg"));
  await choose(page);
  await page.route("**/responses", (r) =>
    r.request().method() === "POST"
      ? r.fulfill({ status: 409, json: { reason: "source-not-shared" } })
      : r.fallback(),
  );
  await enter(page, save(page));
  await expect(page.locator("[data-save-notice]")).toBeVisible();
  await expect(button(page, "Remove manifest.jpg")).toBeEnabled();
});

test("long names fit while uploading, failed and saved @phone", async ({
  page,
}) => {
  await question(page);
  const name = "x".repeat(106) + ".txt";
  const gate = barrier();
  await page.route(
    put,
    async (r) => {
      await gate.wait;
      await r.fulfill({ status: 503, json: { reason: "file-write-failed" } });
    },
    { times: 1 },
  );
  await choose(page, name);
  for (const status of ["pending", "failed", "saved"]) {
    if (status === "failed") {
      gate.release();
      await expect(button(page, "Try again")).toBeVisible();
    }
    if (status === "saved") {
      await enter(page, button(page, "Try again"));
      await expect(
        page.getByRole("status").filter({ hasText: "Saved in" }),
      ).toHaveCount(1);
    }
    for (const width of [320, 360, 1280]) {
      await page.setViewportSize({ width, height: 640 });
      const remove = button(page, "Remove " + name);
      await expect(remove).toBeVisible();
      const chip = page
        .getByRole("list", { name: "Files added" })
        .getByRole("listitem");
      expect(
        await chip.evaluate(
          (e) =>
            e.getBoundingClientRect().right <= innerWidth &&
            e.scrollWidth <= e.clientWidth &&
            document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      for (const control of status === "failed"
        ? [remove, button(page, "Try again")]
        : [remove]) {
        expect(
          await control.evaluate((e) =>
            Math.min(
              e.getBoundingClientRect().width,
              e.getBoundingClientRect().height,
            ),
          ),
        ).toBeGreaterThanOrEqual(
          await page.evaluate(() => (navigator.maxTouchPoints ? 44 : 36)),
        );
      }
    }
  }
});
