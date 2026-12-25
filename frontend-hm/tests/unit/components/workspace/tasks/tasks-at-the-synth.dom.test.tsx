import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";

const nav = rs.hoisted(() => ({ fetch: rs.fn(), open: true }));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn(), replace: rs.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/workspace/instances",
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: nav.fetch }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "toni", permissions: ["agents:read", "agents:write"] },
  }),
}));
rs.mock("@/components/workspace/instances/brief-settings", () => ({
  BriefSettings: () => null,
  useDefinition: () => ({ data: undefined, isError: false }),
}));

import { LifecycleActionsProvider } from "@/components/workspace/instances/lifecycle-actions";
import { SettingsTab } from "@/components/workspace/instances/settings-tab";
import { WhatItMeans } from "@/components/workspace/tasks/what-it-means";
import type { SynthTask } from "@/core/synth-tasks/api";

import { synthDetail } from "../../../../fixtures/synth";
import { synthTask } from "../../../../fixtures/synth-tasks";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";
import { json, NOVA, serve, server } from "../../../helpers/task-server";

const withdrawn = { by: "toni", at: "2026-12-14T08:00:00Z" };
const off = { reason: "hand-over", at: withdrawn.at, previous_owner: "bo" };
/** Two that run, two that stand still already and two that are over. */
const some: SynthTask[] = [
  synthTask({ id: "a" }),
  synthTask({ id: "b" }),
  synthTask({ id: "c", status: "paused" }),
  synthTask({ id: "d", off }),
  synthTask({ id: "e", withdrawn }),
  synthTask({ id: "f", schedule_type: "once", status: "completed" }),
];

beforeEach(() => {
  nav.fetch.mockReset();
  serve(nav.fetch);
  const answer = nav.fetch.getMockImplementation()!;
  nav.fetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const response = (await answer(url, init)) as Response;
    return url.endsWith("/api/features") && !nav.open
      ? json({
          ...((await response.json()) as object),
          synth_tasks: false,
        })
      : response;
  });
  nav.open = true;
});
afterEach(cleanSynth);

const says = async (
  tasks: SynthTask[],
  to?: string,
  locale?: "zh-CN",
): Promise<string> => {
  server.tasks = tasks;
  nav.fetch.mockClear();
  await act(
    async () => void renderSynth(<WhatItMeans synth={NOVA} to={to} />, locale),
  );
  await waitFor(() =>
    expect(
      nav.fetch.mock.calls.some(([url]) =>
        String(url).includes(`/${NOVA}/tasks`),
      ),
    ).toBe(true),
  );
  await act(async () => new Promise((done) => setTimeout(done, 20)));
  const said = document.body.textContent ?? "";
  cleanSynth();
  return said;
};

test("pausing a synth counts the scheduled tasks that this stops, and no other", async () => {
  expect(await says(some)).toBe("Its 2 scheduled tasks do not run either.");
  expect(await says(some.slice(0, 1))).toBe(
    "Its scheduled task does not run either.",
  );
  expect(await says(some.slice(2))).toBe("");
  expect(await says(some, undefined, "zh-CN")).toBe(
    "它的 2 个定时任务也不会执行。",
  );
  expect(await says(some.slice(0, 1), undefined, "zh-CN")).toBe(
    "它的定时任务也不会执行。",
  );
});

test("handing it over says who has to resume them, also those that stand still", async () => {
  expect(await says(some, "Casey Hall")).toBe(
    "Its 4 scheduled tasks are off until Casey resumes them. Casey can then read them, with all results.",
  );
  expect(await says(some.slice(0, 1), "casey@example.com")).toBe(
    "Its scheduled task is off until casey@example.com resumes it. casey@example.com can then read it, with all results.",
  );
  expect(await says(some, "Casey Hall", "zh-CN")).toBe(
    "它的 4 个定时任务将关闭，直到 Casey 恢复。此后，Casey 可以阅读它们及其全部结果。",
  );
  expect(await says(some.slice(0, 1), "Casey Hall", "zh-CN")).toBe(
    "它的定时任务将关闭，直到 Casey 恢复。此后，Casey 可以阅读它及其全部结果。",
  );
});

async function settings() {
  server.tasks = some;
  const synth = synthDetail({ id: NOVA, name: "Nova", owner_id: "toni" });
  await act(
    async () =>
      void renderSynth(
        <LifecycleActionsProvider
          instance={synth}
          operations={[]}
          refresh={() => undefined}
        >
          <SettingsTab />
        </LifecycleActionsProvider>,
      ),
  );
}
const NOTHING = /Nothing starts Nova on a schedule/;

test("the settings say when a synth works, and what its pause does", async () => {
  await settings();
  expect(
    await screen.findByText(
      "Nova works when someone sends a message or gives it a task, and at the times of its scheduled tasks.",
    ),
  ).toBeTruthy();
  expect(screen.queryByText(NOTHING)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /^Pause…/ }));
  expect(
    await screen.findByText("Its 2 scheduled tasks do not run either."),
  ).toBeTruthy();
});

test("without scheduled tasks for synths they say what they said", async () => {
  nav.open = false;
  await settings();
  expect(await screen.findByText(NOTHING)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /^Pause…/ }));
  await screen.findByRole("dialog");
  await act(async () => new Promise((done) => setTimeout(done, 20)));
  expect(screen.queryByText(/scheduled task/)).toBeNull();
  expect(
    nav.fetch.mock.calls.some(([url]) =>
      String(url).includes(`/${NOVA}/tasks`),
    ),
  ).toBe(false);
});
