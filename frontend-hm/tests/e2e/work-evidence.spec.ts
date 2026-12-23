import { expect, test } from "@playwright/test";

import {
  agent,
  AGENT_ID,
  assignment,
  HOME_ID,
  refreshAccount,
  setupAgents,
  SHARED,
  WORK_ID,
} from "../e2e-real-backend/utils/compose-agents";
import { inputRequest } from "../fixtures/attention";

for (const surface of ["Work", "Attention"] as const) {
  test(`${surface} opens the selected evidence file under the reader's current access`, async ({
    page,
  }) => {
    const state = await setupAgents(page, {
      instance: agent(SHARED),
      role: "user",
    });
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({ json: { ...state.user, permissions: ["agents:read"] } }),
    );
    state.feature.ui = { technical_screens: false };
    // A source in the assignment's own folder, and one in Shared.
    const inHome = surface === "Work";
    const space = inHome ? HOME_ID : "f".repeat(32);
    const names = [
      "review/round 1/first #1.txt",
      "review/round 1/second & final.txt",
    ];
    const paths = names.map((name) =>
      inHome ? `assignments/${WORK_ID}/${name}` : name,
    );
    const sources = paths.map((path) => ({
      kind: "space_file" as const,
      space_id: space,
      path,
    }));
    const projected = [...sources, { kind: "unavailable" as const }];
    state.work = [assignment({ sources: projected })];
    const request = inputRequest({
      id: "e".repeat(32),
      instance_id: AGENT_ID,
      can_answer: false,
      can_decide: false,
      sources: projected,
    });
    state.humanInputs = [request];
    let readable = true;
    await page.route(
      inHome
        ? `**/api/agent-instances/${AGENT_ID}/work/${WORK_ID}/files/content?**`
        : `**/api/spaces/${space}/content?**`,
      (route) => {
        const params = new URL(route.request().url()).searchParams;
        const index = names.indexOf(params.get("path") ?? "");
        if (index < 0 || params.has("download") || !readable)
          return route.fulfill({
            status: 404,
            contentType: "text/plain",
            body: "File unavailable",
          });
        return route.fulfill({
          contentType: "text/plain",
          body: `Review document ${index + 1}`,
        });
      },
    );
    const entry = inHome
      ? `/workspace/instances?instance=${AGENT_ID}&tab=work&work=${WORK_ID}`
      : `/workspace/attention?request=${request.id}`;
    for (const [index, path] of [...paths, paths[0]!].entries()) {
      await page.goto(entry);
      const name = path.split("/").at(-1)!;
      const link = page.getByRole("link", { name, exact: true });
      await expect(link).toBeVisible();
      await refreshAccount(page);
      await expect(link).toBeVisible();
      if (!inHome) {
        const href = new URL((await link.getAttribute("href"))!, page.url());
        expect(href.pathname).toBe(`/api/spaces/${space}/content`);
        expect(href.searchParams.get("path")).toBe(path);
      }
      // Keep the displayed reference while withdrawing access on the third open.
      readable = index < paths.length;
      await link.click();
      await expect(page.locator("body")).toHaveText(
        readable ? `Review document ${index + 1}` : "File unavailable",
      );
    }
  });
}
