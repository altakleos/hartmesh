import type { Page } from "@playwright/test";

import type { CompanyKeyFixture, read } from "../../fixtures/ai-models";

export type AIModelsGateway = {
  read: ReturnType<typeof read>;
  keys: CompanyKeyFixture[];
  search: { provider: string; kind: "models" | "tools"; source: string }[];
  /** The next act answers with this refusal instead. */
  refuse: { status: number; code: string } | null;
  /** The reads answer this status instead, while set. */
  failRead: number | null;
  sent: { route: string; body: Record<string, unknown> }[];
};

/**
 * A mock of the administrators' AI models routes. Acts change the state the
 * next read returns, as the Gateway would.
 */
export async function mockAIModels(
  page: Page,
  initial: Partial<AIModelsGateway> & { read: AIModelsGateway["read"] },
): Promise<AIModelsGateway> {
  const gateway: AIModelsGateway = {
    keys: [],
    search: [],
    refuse: null,
    failRead: null,
    sent: [],
    ...initial,
  };
  const rows = () => gateway.read.rows;
  const sync = () => {
    gateway.read.switched_on = rows().filter((row) => row.on).length;
  };
  await page.route("**/api/ai-models", (route) =>
    gateway.failRead
      ? route.fulfill({
          status: gateway.failRead,
          json: { detail: { code: "unavailable" } },
        })
      : route.fulfill({ json: gateway.read }),
  );
  await page.route("**/api/ai-models/summary", (route) =>
    route.fulfill({
      json: {
        switched_on: gateway.read.switched_on,
        asks_for_administrator: false,
        notices: [],
      },
    }),
  );
  const act = (name: string, apply: (body: Record<string, unknown>) => void) =>
    page.route(`**/api/ai-models/${name}`, (route) => {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      gateway.sent.push({ route: name, body });
      const refusal = gateway.refuse;
      if (refusal) {
        gateway.refuse = null;
        return route.fulfill({
          status: refusal.status,
          json: { detail: { code: refusal.code, message: "Refused." } },
        });
      }
      apply(body);
      sync();
      return route.fulfill({ json: {} });
    });
  await act("switch", (body) => {
    const row = rows().find((item) => item.name === body.name);
    if (!row) return;
    row.on = body.on === true;
    row.answering = row.on;
    row.switched_off = row.on
      ? null
      : { by: "Robin Vale", at: "2026-12-03T10:00:00Z" };
  });
  await act("default", (body) => {
    for (const row of rows()) row.default = row.name === body.name;
    gateway.read.default = {
      ...(gateway.read.default ?? {}),
      name: body.name,
      answering: true,
      answered_by: body.name,
    } as typeof gateway.read.default;
  });
  await page.route("**/api/company-model-keys", (route) =>
    route.fulfill({
      json: { keys: gateway.keys, provider_managed: false, problem: null },
    }),
  );
  await page.route("**/api/provider-keys", (route) =>
    route.fulfill({
      json: {
        available: true,
        refusal: null,
        providers: gateway.search.map((item) => ({
          ...item,
          variable: `${item.provider.toUpperCase()}_API_KEY`,
          product_key: item.source === "product" ? "set" : "absent",
          changed_at: null,
          changed_by: null,
        })),
      },
    }),
  );
  await page.route("**/api/provider-keys/events?*", (route) =>
    route.fulfill({ json: { events: [] } }),
  );
  return gateway;
}
