import { expect, type Page } from "@playwright/test";

import {
  agent,
  COLLEAGUE,
  NOW,
  refreshAccount,
  setupAgents,
} from "../../e2e-real-backend/utils/compose-agents";

export const firstSynth = "Calendar helper";
export const privateSynth = "Inventory notes";
export const lastSynth = "Stock digest";
export const longSynthName = "Quarterly".padEnd(79, "q");
export const longPersonAddress = "p".repeat(59) + "@example.test";
export const unfinishedName = "Invoice reviewer";

type Example =
  | "ready"
  | "empty"
  | "large"
  | "limit"
  | "handover"
  | "deleted"
  | "unfinished"
  | "loading"
  | "failure"
  | "partial"
  | "unavailable"
  | "unoffered"
  | "held";

export async function settleSynthListAccount(page: Page) {
  await expect(page.locator("[data-sidebar=trigger]:visible")).toBeVisible();
  await refreshAccount(page);
  // The mocked account replaces the initial signed-in fixture and remounts the workspace.
  await page.evaluate(async () => {
    for (let frame = 0; frame < 15; frame += 1) {
      await new Promise(requestAnimationFrame);
    }
  });
}

export async function setupSynthList(
  page: Page,
  mode: Example = "ready",
  role: "admin" | "user" = "user",
) {
  const main = agent({
    name: mode === "large" ? longSynthName : firstSynth,
    sharing: "shared",
    shared_count: 3,
  });
  const own = [
    main,
    agent({ id: "b".repeat(32), name: privateSynth, sharing: "private" }),
    agent({
      id: "c".repeat(32),
      name: lastSynth,
      status: "suspended",
      sharing: "shared",
      shared_count: 1,
    }),
  ];
  if (mode === "limit") {
    own.push(
      agent({ id: "d".repeat(32), name: "Billing queue", sharing: "shared" }),
      agent({ id: "e".repeat(32), name: "Order checker", sharing: "private" }),
    );
  }
  if (mode === "handover") {
    own.push(
      agent({
        id: "7".repeat(32),
        name: "Material review",
        sharing: "shared",
        shared_count: 2,
        owner_set_how: "hand-over",
        owner_set_by: COLLEAGUE.id,
        owner_since: NOW,
        is_new: true,
      }),
    );
  }
  if (mode === "deleted") own.pop();
  const shared = [
    agent({
      id: "f".repeat(32),
      name: "Archive reader",
      access: "shared",
      owner_id: null,
      working: true,
    }),
    agent({
      id: "1".repeat(32),
      name: "Delivery summary",
      access: "shared",
      owner_id: COLLEAGUE.id,
      shared_by: COLLEAGUE.id,
      shared_at: NOW,
      is_new: true,
    }),
    agent({
      id: "2".repeat(32),
      name: "Returns desk",
      status: "suspended",
      access: "shared",
      owner_id: "other",
    }),
  ];
  const state = await setupAgents(page, {
    role,
    instance: own[0],
    extraSynths: mode === "empty" ? [] : [...own.slice(1), ...shared],
    empty: mode === "empty",
  });
  Object.assign(state.feature.agent_instances!.synths!, {
    mine: mode === "empty" ? 0 : own.length + Number(mode === "unfinished"),
    in_use:
      mode === "empty"
        ? 0
        : own.length + shared.length + Number(mode === "unfinished"),
    per_user: 5,
    allowed: 16,
  });
  const features = state.feature.agent_instances!;
  if (mode === "unavailable") features.enabled = false;
  if (mode === "unoffered" || mode === "held") {
    features.execution = "unavailable";
    features.reason = mode === "held" ? "operator-hold" : "agents-none";
  }
  if (mode === "unfinished") {
    state.unfinished = [
      { id: "3".repeat(32), name: unfinishedName, created_at: NOW },
    ];
    await page.addInitScript(
      ({ name }) =>
        localStorage.setItem(
          "deerflow.agent-instances.unfinished.default",
          JSON.stringify({
            creation_id: "4".repeat(32),
            name,
            sharing: "private",
            brief: "",
          }),
        ),
      { name: unfinishedName },
    );
  }

  await page.route("**/api/v1/auth/users?*", (route) =>
    route.fulfill({
      json: {
        users: [
          COLLEAGUE,
          {
            id: "other",
            name: mode === "large" ? null : "Jordan Park",
            email: mode === "large" ? longPersonAddress : "jordan@example.test",
            active: true,
          },
        ],
      },
    }),
  );

  await page.route("**/api/plugins", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/scheduled-tasks/notices", (route) =>
    route.fulfill({ json: [] }),
  );

  let failing = mode === "failure" || mode === "partial";
  let release!: () => void;
  const loaded = new Promise<void>((resolve) => {
    release = resolve;
  });
  if (failing || mode === "loading") {
    await page.route(
      (url) =>
        url.pathname === "/api/agent-instances" &&
        url.searchParams.has("filter"),
      async (route) => {
        if (mode === "loading") await loaded;
        if (
          failing &&
          (mode === "failure" ||
            new URL(route.request().url()).searchParams.get("filter") ===
              "mine")
        ) {
          await route.fulfill({
            status: 500,
            json: { detail: "Synthetic failure" },
          });
        } else await route.fallback();
      },
    );
  }

  return {
    id: main.id,
    release,
    recover: () => {
      failing = false;
    },
  };
}
