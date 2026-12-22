import { afterEach, expect, it, rs } from "@rstest/core";
import { cleanup, screen, waitFor } from "@testing-library/react";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "alice",
      system_role: "user",
      permissions: ["agents:read"],
    },
  }),
}));
const i18n = rs.hoisted(() => ({ t: {} as unknown }));
rs.mock("@/core/i18n/hooks", () => ({
  useI18n: () => ({ t: i18n.t, locale: "en-US" }),
}));

import { useAttention } from "@/components/workspace/use-attention";
import { fetch } from "@/core/api/fetcher";
import { createEnUS } from "@/core/i18n/locales/en-US";

import {
  bot,
  clearClients,
  instance,
  INSTANCE_FEATURE,
  json,
  listOf,
  renderWithClient,
  server,
} from "./telegram/support";

i18n.t = createEnUS("HartMesh");

function Count() {
  const { bots } = useAttention();
  return <output>{bots}</output>;
}

afterEach(() => {
  cleanup();
  clearClients();
  rs.mocked(fetch).mockReset();
});

// Its row then says that the synth cannot work, and asks for nothing.
it.each([
  ["this synth cannot work", "unavailable", "ready", "0"],
  ["no synth can run", "ready", "unavailable", "0"],
  ["the synth can work", "ready", "ready", "1"],
])(
  "counts a bot with a failed delivery only where its row asks: %s",
  async (_name, own, all, count) => {
    const synth = instance({
      execution:
        own === "ready"
          ? { execution: "ready", reason: null }
          : { execution: "unavailable", reason: "operator-hold" },
    });
    const { calls, handle } = server({
      "GET /api/features": () =>
        json({
          telegram: { enabled: true, bots: "ready", reason: null },
          agent_instances: {
            ...INSTANCE_FEATURE,
            execution: all,
            reason: all === "ready" ? null : "operator-hold",
          },
        }),
      "GET /api/telegram-bots": () =>
        json(
          listOf([
            bot({
              agent_kind: "instance",
              agent_ref: synth.id,
              delivery_failed: 1,
            }),
          ]),
        ),
      [`GET /api/agent-instances/${synth.id}`]: () => json(synth),
    });
    rs.mocked(fetch).mockImplementation(handle);
    renderWithClient(<Count />);
    await waitFor(() =>
      expect(calls.some(({ url }) => url.endsWith(synth.id))).toBe(true),
    );
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(screen.getByRole("status").textContent).toBe(count);
  },
);
