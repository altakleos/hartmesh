import type { Page, Route } from "@playwright/test";

import type {
  Connections,
  ServiceView,
} from "../../../src/core/connections/types";
import { answer } from "../../fixtures/connection-rows";

import { mockLangGraphAPI } from "./mock-api";

export const CONNECTIONS = "/workspace/chats/new?settings=connections";

/** The open page of one of the company's lists, inside Settings. */
export const listPage = (page: Page) => page.locator("[data-connections-page]");

/** One installation whose administrator works in the lists of Connections. */
export async function connections(
  page: Page,
  services: ServiceView[],
  options: { zh?: boolean; firstPage?: boolean } & Partial<Connections> = {},
) {
  const { zh = false, firstPage, ...changes } = options;
  const state = {
    view: answer(services, changes),
    calls: [] as { path: string; method: string; body?: unknown }[],
    /** Answers, holds or refuses the next change. */
    onChange: async (_route: Route): Promise<boolean> => false,
  };
  mockLangGraphAPI(page, { threads: [], features: { firstPage } });
  await page.addInitScript(
    (value) => {
      document.cookie = `locale=${value}; path=/`;
    },
    zh ? "zh-CN" : "en-US",
  );
  await page.route("**/api/mcp/**", (route) =>
    route.fulfill({ json: { mcp_servers: {} } }),
  );
  await page.route(/\/api\/connections(?:\/|\?|$)/, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const method = request.method();
    if (url.pathname === "/api/connections") {
      const returned = url.searchParams.has("returned")
        ? state.view.returned
        : null;
      // The outcome is told once.
      if (returned) state.view.returned = null;
      await route.fulfill({ json: { ...state.view, returned } });
      return;
    }
    if (url.pathname.endsWith("/picture")) {
      await route.fulfill({ status: 404 });
      return;
    }
    const body = request.postDataJSON() as { enabled?: boolean } | null;
    state.calls.push({ path: url.pathname, method, body });
    if (await state.onChange(route)) return;
    const id = url.pathname.split("/").at(-1);
    const row = state.view.services.find((item) => item.service_id === id);
    if (row && url.pathname.includes("/services/"))
      row.status = body?.enabled ? "on" : "off";
    await route.fulfill({ json: {} });
  });
  return state;
}
