import type { Page } from "@playwright/test";

import type { CompanyKeyFixture, read } from "../../fixtures/ai-models";
import { RELAY, whereAnswer } from "../../fixtures/model-companies";
import { builtIn } from "../../fixtures/web-search";

export type AIModelsGateway = {
  read: ReturnType<typeof read>;
  keys: CompanyKeyFixture[];
  /** The next act answers with this refusal instead. */
  refuse: { status: number; code: string } | null;
  /** The reads answer this status instead, while set. */
  failRead: number | null;
  /**
   * Where each model's text goes; null as from a server that can't tell now.
   * Left out, every row's goes to one invented company.
   */
  where?: ReturnType<typeof whereAnswer> | null;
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
  const ordinary = () =>
    whereAnswer(
      Object.fromEntries(rows().map(({ name }) => [name, { ways: [[RELAY]] }])),
    );
  await page.route("**/api/ai-models/where-text-goes?*", (route) =>
    gateway.where === null
      ? route.fulfill({
          status: 503,
          json: { detail: { code: "unavailable" } },
        })
      : route.fulfill({ json: gateway.where ?? ordinary() }),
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
    page.route(new RegExp(`/api/ai-models/${name}(\\?|$)`), (route) => {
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
      const { companies = [], models = [] } = gateway.where ?? {};
      const drops = models.find((one) => one.name === body.name)?.drops ?? [];
      const gone = companies.filter((one) => drops.includes(one.ref));
      apply(body);
      sync();
      return route.fulfill({
        json: { added: [], gone: body.on === false ? gone : [] },
      });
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
  await page.route("**/api/ai-models/web-search", (route) =>
    route.fulfill({ json: builtIn() }),
  );
  return gateway;
}
